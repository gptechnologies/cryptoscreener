import asyncio
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database, TRENDING_24H
from app.dexscreener import MarketQuote
from app.main import create_app
from app.pool_signals import MINUTE, WINDOW, quote_window
from app.scanner import Scanner
from app.watchlist_analytics import rolling_vwap


NOW = 1_800_000_000_000
POOL = 'A' * 32
CREATED = NOW - 30 * MINUTE


def quote(price=2, volume=110000):
    return dict(chainId='solana', pairAddress=POOL, pairCreatedAt=CREATED,
                dexId='pumpswap', priceUsd=str(price), liquidity={'usd': 35000},
                volume=dict(m5=15000, h1=volume, h24=volume), priceChange={'m5': 10},
                baseToken={'address': 'B'*32, 'symbol': 'TEST'}, quoteToken={'address': 'C'*32})


def test_window_weights_new_turnover_and_excludes_current_high():
    samples = [(NOW - WINDOW + i*MINUTE, price, volume) for i, (price, volume) in enumerate(
        [(1, 10000), (1, 10100), (1, 10100), (3, 10300), (3, 10300), (5, 10700)])]
    metrics = quote_window(samples, CREATED)
    assert metrics['prior_high_5m'] == 3
    assert metrics['vwap_5m'] == pytest.approx(700 / (100/1 + 200/2 + 400/4))
    assert metrics['vwap_end'] == NOW
    assert not quote_window(samples[1:], CREATED)
    assert not quote_window(samples[:2] + samples[3:], CREATED)
    assert 'vwap_5m' not in quote_window(samples[:-1] + [(NOW, 5, 10000)], CREATED)
    assert 'vwap_5m' not in quote_window(samples, NOW - 24*60*MINUTE)
    assert 'vwap_5m' not in quote_window([(t, p, 100) for t, p, _ in samples], CREATED)


def test_new_pool_requires_observations_near_launch_and_five_minutes_for_highs():
    samples = [(NOW - MINUTE, 1, 100), (NOW, 3, 200)]
    result = quote_window(samples, NOW - MINUTE)
    assert result['vwap_5m'] == 2 and result['vwap_span_ms'] == MINUTE
    assert 'prior_high_5m' not in result
    assert not quote_window(samples, NOW - 2 * MINUTE)


def test_candle_fallback_uses_five_consecutive_minutes():
    bars = [(NOW - i*MINUTE, 100, 'test', i+1, i+1, i+1) for i in range(1, 8)]
    price, count = rolling_vwap(bars, CREATED, 5)
    assert count == 5 and price == pytest.approx(500 / sum(100/i for i in range(2, 7)))
    assert rolling_vwap(bars[:2]+bars[3:], CREATED, 5) == (None, 0)


def test_live_trending_schedule_respects_cache_age_and_rejects_replay(monkeypatch):
    clock = [NOW]
    monkeypatch.setattr('app.db.now_ms', lambda: clock[0])
    monkeypatch.setattr('app.scanner.now_ms', lambda: clock[0])
    monkeypatch.setattr('app.dexscreener.now_ms', lambda: clock[0])

    async def scenario():
        db = Database()
        scanner = Scanner(Settings(scanner_source='jupiter', api_rate=7), db)
        await scanner.api.client.aclose()
        def respond(request):
            return httpx.Response(200, json={'pairs': [quote(3, 112000)]},
                                  headers={'cache-control': 'max-age=30', 'age': '12'})
        scanner.api.client = httpx.AsyncClient(base_url='https://api.dexscreener.com',
                                              transport=httpx.MockTransport(respond))
        try:
            assert scanner.api.usage()['total_limit'] == 300
            assert scanner.api.limiter.spacing == .2
            db.observe(TRENDING_24H, 'solana/'+POOL, 'TEST', 100)
            pid = db.resolve_trending(db.due_observations(trending=True)[0], POOL, CREATED, quote(), 0)
            clock[0] += 30_000
            groups, refresh = scanner.qualified_market_groups()
            assert len(groups) == 1 and groups[0][0]['trending_monitor']
            await scanner.refresh_market_group(groups[0], 'qualified', refresh)
            assert scanner.qualified_market_groups()[0] == []
            assert db.get_pair(pid)['next_market_refresh_at'] == clock[0] + 18_000
            stamp = clock[0] - 12_000
            assert db.trending_screener()[0]['market_updated_at'] == stamp
            for stale in [stamp, stamp-1000]:
                db.set_market(pid, MarketQuote(quote(99), stale), 1)
            assert db.trending_screener()[0]['price_usd'] == 3
            assert db.conn.execute('SELECT count(*) FROM pool_samples').fetchone()[0] == 2
            with pytest.raises(ValueError, match='at most 30'):
                await scanner.api.pairs('solana', [POOL]*31)
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_snapshot_persists_window_for_both_sources_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    config = replace(Settings(), database_path=tmp_path / 'samples.db')
    db = Database(config.database_path)
    db.observe('combined', 'solana/'+POOL, 'TEST', 100)
    pid = db.resolve_observation(db.due_observations()[0], MarketQuote(quote(), NOW - WINDOW))
    db.observe(TRENDING_24H, 'solana/'+POOL, 'TEST', 100)
    db.resolve_trending(db.due_observations(trending=True)[0], POOL, CREATED)
    for i in range(1, 6):
        db.set_market(pid, MarketQuote(quote(2+i, 110000+100*i), NOW-WINDOW+i*MINUTE), 0)
    assert db.trending_market_rows() == []
    db.close()
    with TestClient(create_app(config)) as client:
        result = client.get('/api/snapshot').json()
        for source in ['qualified', 'trending']:
            row, = result[source]
            assert row['prior_high_5m'] == 6
            assert 2 < row['vwap_5m'] < row['price_usd'] == 7
            assert row['vwap_end'] == NOW
