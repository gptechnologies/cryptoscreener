import asyncio
from dataclasses import replace

import httpx
from fastapi.testclient import TestClient

from app.candles import Candle
from app.config import Settings
from app.db import Database
from app.main import create_app
from app.mini_chart import STEP, MINUTE, archive_bars, mini_chart
from app.providers.candles import CandleProvider
from app.scanner import Scanner

START = 1800000000000
POOL = 'A' * 32
PAIR = dict(chain='solana', pair_address=POOL, pair_created_at=START, token_address='B'*32)


def test_provider_keeps_closed_candles_without_extra_requests(tmp_path, monkeypatch):
    path = tmp_path / 'db.sqlite'
    db = Database(path)
    calls = []
    stamp = START + STEP + 1000
    monkeypatch.setattr('app.providers.candles.now_ms', lambda: stamp)

    async def run():
        nonlocal stamp
        provider = CandleProvider(Settings(), db)
        await provider.client.aclose()

        def respond(request):
            calls.append(request)
            rows = [[t//1000, 2, 4, 1, 3, 100] for t in (START-STEP, START, START+STEP)]
            return httpx.Response(200, json={'data': {'attributes': {'ohlcv_list': rows}}})

        provider.client = httpx.AsyncClient(base_url='https://example.org', transport=httpx.MockTransport(respond))
        try:
            await provider.candles(PAIR, 5, 'candidate')
            stamp += STEP
            await provider.candles(PAIR, 5, 'candidate')
        finally:
            await provider.close()
    asyncio.run(run())
    db.close()
    assert len(calls) == 1
    assert mini_chart(path, 'solana', POOL)['bars'] == [[START, 2, 4, 1, 3, 100, False]]
    assert mini_chart(path, 'base', POOL)['bars'] == []


def test_rollup_requires_all_minutes_and_preserves_sampled_fallback(tmp_path, monkeypatch):
    path = tmp_path / 'db.sqlite'
    db = Database(path)
    db.add_discovered('solana', POOL, 'TEST')
    pid = db.get_pair_by_address('solana', POOL)['id']
    stamp = START
    monkeypatch.setattr('app.db.now_ms', lambda: stamp)
    for offset, price in [(0, 99), (STEP, 3), (STEP+40000, 8), (STEP+60000, 1),
                          (STEP+99000, 6), (20*STEP, 10)]:
        stamp = START + offset
        db.set_market(pid, {'priceUsd': str(price)}, 1)
    bars = [Candle(START+i*MINUTE, 2, 4+i, 1, 3, 25) for i in (0, 1, 2, 3, 5, 6, 8, 9)]
    archive_bars(db, PAIR, 1, bars, 'test', stamp)
    with db.transaction():
        db.conn.execute('INSERT INTO watchlist_candles VALUES (?,?,?,?,?,?,?,?,?,?)',
                        ('solana', POOL, START+4*MINUTE, 2, 12, .5, 7, 100, 'test', stamp))
    db.close()
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    with TestClient(create_app(replace(Settings(), database_path=path))) as client:
        result = client.get('/api/mini-chart', params={'chain': 'solana', 'pool': POOL}).json()
        assert result['asof'] == stamp
        assert result['bars'] == [[START, 2, 12, .5, 7, 200, False],
                                  [START+STEP, 3, 8, 1, 6, None, True],
                                  [stamp, 10, 10, 10, 10, None, True]]
        assert client.get('/api/mini-chart', params={'chain': 'solana', 'pool': POOL.lower()}).json()['bars'] == []


def test_sample_expiry_and_display_window(tmp_path, monkeypatch):
    path = tmp_path / 'db.sqlite'
    db = Database(path)
    db.add_discovered('solana', POOL, 'TEST')
    pid = db.get_pair_by_address('solana', POOL)['id']
    monkeypatch.setattr('app.db.now_ms', lambda: stamp)
    for i in range(40):
        stamp = START + STEP*i
        db.set_market(pid, {'priceUsd': str(i+1)}, 1)
    assert db.conn.execute('SELECT min(sampled_at) FROM pool_samples').fetchone()[0] == stamp-36*STEP
    db.close()
    bars = mini_chart(path, 'solana', POOL)['bars']
    assert len(bars) == 24 and bars[0][1] == 17 and bars[-1][4] == 40
