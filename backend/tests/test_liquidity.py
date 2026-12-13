"""Liquidity admission, refresh eviction, and durable exclusion regressions."""
import asyncio
from dataclasses import replace

import pytest

from app.config import Settings
from app.db import Database, now_ms
from app.scanner import Scanner

POOL = '4qD3tDKcTSDze4BBBw24qHbi8LXaLMMzZiBkb4xx7tWT'


def market(liquidity):
    return {'chainId': 'solana', 'pairAddress': POOL, 'dexId': 'pumpswap',
            'baseToken': {'address': 'B'*32},
            'quoteToken': {'address': 'So11111111111111111111111111111111111111112'},
            'pairCreatedAt': now_ms() - 120000, 'liquidity': {'usd': liquidity},
            'volume': {'h24': 200000}}


@pytest.mark.parametrize('liquidity,admitted', [(4999.99, False), (0, False),
    (None, False), (float('nan'), False), (5000, True), (5000.01, True)])
def test_discovery_requires_confirmed_liquidity(liquidity, admitted):
    async def run():
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            db.observe('combined', 'solana/' + POOL, 'TEST', 100)
            async def pairs(*args): return [market(liquidity)]
            scanner.api.pairs = pairs
            await scanner.resolve_observations()
            assert bool(db.get_pair_by_address('solana', POOL)) == admitted
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(run())


@pytest.mark.parametrize('pinned', [False, True])
def test_market_refresh_removes_illiquid_staging_pair_but_preserves_pinned_and_history(tmp_path, pinned):
    async def run():
        path = tmp_path / 'liquidity.db'
        db = Database(path)
        db.add_discovered('solana', POOL, 'TEST')
        pid = db.get_pair_by_address('solana', POOL)['id']
        db.set_metadata(pid, market(25_000))
        db.set_market(pid, market(25_000), 60)
        db.qualify(pid, '1m', 6000)
        db.set_pinned(pid, pinned)
        scanner = Scanner(Settings(), db)
        events = scanner.events.subscribe()
        called = asyncio.Event()
        async def pairs(*args):
            called.set()
            return [market(19_999.99)]
        scanner.api.pairs = pairs
        task = asyncio.create_task(scanner.market_loop())
        try:
            await asyncio.wait_for(called.wait(), 2)
            assert db.get_pair(pid) is not None
            assert bool(db.qualified()) == pinned
            assert bool(db.screener_market_rows()) == pinned
            history = db.conn.execute('SELECT * FROM discovery_history').fetchone()
            assert history['screener_removal_reason'] == (None if pinned else 'liquidity_below_20000')
            assert bool(history['screener_removed_at']) != pinned
            assert 'qualified_updated' in [events.get_nowait() for _ in range(events.qsize())]
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await scanner.stop()
            db.close()
        db = Database(path)
        assert not db.add_discovered('solana', POOL, 'TEST')
        db.close()
    asyncio.run(run())


@pytest.mark.parametrize('liquidity', [5000, 5001, None, -1, float('nan'), float('inf'), '0', False])
def test_refresh_does_not_remove_on_threshold_or_invalid_reading(liquidity):
    async def run():
        db = Database()
        db.add_discovered('solana', POOL, 'TEST')
        pair = db.get_pair_by_address('solana', POOL)
        scanner = Scanner(Settings(), db)
        try:
            assert not scanner.remove_illiquid_pair(pair, market(liquidity))
            assert db.get_pair(pair['id'])
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(run())


@pytest.mark.parametrize('source', ['browser', 'helius'])
@pytest.mark.parametrize('liquidity,admitted', [(None, False), (4999, False), (5000, True)])
def test_candle_queue_enforces_liquidity_for_both_sources(source, liquidity, admitted):
    db = Database()
    db.add_discovered('solana', POOL, 'TEST', 'SCREENING')
    pid = db.get_pair_by_address('solana', POOL)['id']
    db.set_metadata(pid, market(liquidity))
    db.set_market(pid, market(liquidity), 60)
    db.screen_candidates(replace(Settings(), scanner_source=source))
    assert bool(db.due_candidates()) == admitted
    db.close()


def test_saved_legacy_discovery_url_gets_liquidity_filter():
    settings = replace(Settings(), discovery_url=Settings().discovery_url.replace('&minLiq=5000', ''))
    assert settings.discovery_url.endswith('&minLiq=5000')


def test_inflight_candle_cannot_restore_removed_pool():
    from app.candles import Candle

    async def run():
        db = Database()
        db.add_discovered('solana', POOL, 'TEST')
        pid = db.get_pair_by_address('solana', POOL)['id']
        db.set_metadata(pid, market(5000))
        scanner = Scanner(Settings(), db)
        async def candle(pair, resolution):
            assert scanner.remove_illiquid_pair(pair, market(0))
            return Candle(now_ms() - 120000, 1, 1, 1, 1, 6000)
        scanner.candles.first_candle = candle
        try:
            await scanner._evaluate(pid)
            assert not db.get_pair(pid)
            assert not db.conn.execute('SELECT * FROM candidate_candles').fetchall()
            assert not db.qualified()
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(run())
