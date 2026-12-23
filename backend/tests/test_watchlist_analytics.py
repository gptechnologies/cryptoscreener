import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json

import httpx
import pytest

from app.candles import Candle
from app.config import Settings
from app.db import Database
from app.scanner import Scanner
from app.watchlist_analytics import MINUTE, volume_metrics

NOW = 1_800_000_000_000
POOL = 'A' * 32
CREATED = NOW - 60 * MINUTE


def seed(db, address=POOL, *, watchlist=True, reason='manual', created=CREATED):
    db.add_discovered('solana', address, 'TEST', 'SCREENING')
    pair_id = db.get_pair_by_address('solana', address)['id']
    db.set_metadata(pair_id, {'chainId': 'solana', 'pairAddress': address, 'pairCreatedAt': created,
                              'dexId': 'raydium', 'baseToken': {'address': 'B' * 32, 'symbol': 'TEST'},
                              'quoteToken': {'address': 'C' * 32}})
    if watchlist:
        with db.transaction():
            db._add_watchlist(pair_id, reason)
    return pair_id


def candle(timestamp, volume):
    return Candle(timestamp, 1, 1, 1, 1, volume)


def provider_payload(candles):
    return {'data': {'attributes': {'ohlcv_list': [
        [bar.timestamp_ms // 1000, bar.open_usd, bar.high_usd,
         bar.low_usd, bar.close_usd, bar.volume_usd] for bar in candles]}}}


def test_metrics_use_contiguous_completed_windows_and_preserve_confirmed_zero():
    rows = [(NOW - i * MINUTE, i * 1000) for i in range(1, 31)]
    metrics = volume_metrics(rows)
    assert metrics == pytest.approx({
        'volume_1m': 1000, 'average_5m': 3000, 'average_10m': 5500,
        'average_30m': 15500, 'median_10m': 5500, 'minimum_10m': 1000, 'maximum_10m': 10000,
        'rvol_1m': .5, 'rvol_5m': .25, 'rvol_10m': 1 / 6.5, 'trend_5m': 3 / 8,
        'participation_10m': 1, 'participation_30m': 1, 'variability_10m': 2872.281323269014 / 5500,
    })
    missing = volume_metrics([rows[0], *rows[2:]])
    assert missing['volume_1m'] == 1000
    assert missing['rvol_1m'] is None and missing['average_5m'] is None
    zero = volume_metrics([(stamp, 0) for stamp, _ in rows])
    assert zero['volume_1m'] == zero['average_10m'] == zero['participation_30m'] == 0
    assert zero['rvol_10m'] is None and zero['variability_10m'] is None


def test_saved_bars_upsert_and_exclude_open_candles_and_nonmembers(monkeypatch):
    async def scenario():
        monkeypatch.setattr('app.watchlist_analytics.now_ms', lambda: NOW)
        monkeypatch.setattr('app.db.now_ms', lambda: NOW)
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            seed(db, watchlist=False)
            assert not await scanner.watchlist_analytics.collect_one()
            seed(db, reason='exceptional_volume')
            worker = scanner.watchlist_analytics
            pair, = worker.due_rows(NOW)
            assert worker.save(pair, [candle(CREATED - MINUTE, 0), candle(NOW - MINUTE, 100),
                                      candle(NOW, 9_000)], 'GeckoTerminal', NOW, NOW + 1000)
            assert worker.save(pair, [candle(NOW - MINUTE, 125)], 'CoinGecko Demo', NOW, NOW + 2000)
            assert db.conn.execute('SELECT COUNT(*) FROM watchlist_candles').fetchone()[0] == 1
            row, = db.watchlist_rows()
            assert row['volume_analytics']['metrics']['volume_1m'] == 125
            assert row['volume_analytics']['sources'] == ['CoinGecko Demo']
            assert row['volume_analytics']['refreshed_at'] == NOW + 2000
            assert db.remove_watchlist(row['id'])
            assert not await worker.collect_one()
            assert not worker.save(pair, [candle(NOW, 300)], 'GeckoTerminal', NOW + MINUTE, NOW + MINUTE)
            assert db.conn.execute('SELECT volume_usd FROM watchlist_candles').fetchone()[0] == 125
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_qualification_gets_gecko_priority_and_demo_uses_its_own_paced_credits(monkeypatch):
    async def scenario():
        current = NOW + 30_000
        monkeypatch.setattr('app.watchlist_analytics.now_ms', lambda: current)
        monkeypatch.setattr('app.providers.candles.time.time', lambda: current / 1000)
        db = Database()
        scanner = Scanner(replace(Settings(), coingecko_demo_api_key='demo-fixture',
                                  coingecko_demo_monthly_requests=2), db)
        worker = scanner.watchlist_analytics
        worker.demo.budget.clock = lambda: current / 1000
        calls = []

        async def provider(request):
            calls.append(request)
            return httpx.Response(200, json=provider_payload([candle(NOW - MINUTE, 1400)]))

        await worker.demo.client.aclose()
        worker.demo.client = httpx.AsyncClient(base_url='https://api.coingecko.com/api/v3/onchain',
            headers={'x-cg-demo-api-key': 'demo-fixture'}, transport=httpx.MockTransport(provider))
        try:
            seed(db)
            seed(db, address='D' * 32)
            scanner.inflight.add(999)
            assert await worker.collect_one()
            request, = calls
            assert request.url.path == f'/api/v3/onchain/networks/solana/pools/{POOL}/ohlcv/minute'
            assert dict(request.url.params) == dict(aggregate='1', limit='60', currency='usd',
                                                   include_empty_intervals='true', token='B' * 32)
            assert request.headers['x-cg-demo-api-key'] == 'demo-fixture'
            assert worker.demo.watchlist_delay() > 60
            assert not await worker.collect_one()
            worker.demo.budget.charge('coingecko_demo')
            assert not await worker.collect_one()
            assert worker.health()['coingecko_demo_requests_this_month'] == 2
            assert len(calls) == 1
            next_month = datetime.fromtimestamp(worker.demo.month_end(current / 1000), timezone.utc)
            assert next_month.day == 1 and next_month.hour == 0
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_recent_qualification_response_can_supply_full_young_pool_history(monkeypatch):
    async def scenario():
        timestamp = NOW + 30_000
        monkeypatch.setattr('app.watchlist_analytics.now_ms', lambda: timestamp)
        monkeypatch.setattr('app.db.now_ms', lambda: timestamp)
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            seed(db, created=NOW - 2 * MINUTE)
            params = {'aggregate': 1, 'limit': 12, 'currency': 'usd', 'include_empty_intervals': 'true',
                      'token': 'B' * 32, 'before_timestamp': NOW // 1000}
            key = f'gecko:/networks/solana/pools/{POOL}/ohlcv/minute?' + json.dumps(params, sort_keys=True)
            payload = provider_payload([candle(NOW - 2 * MINUTE, 1200), candle(NOW - MINUTE, 0)])
            with db.transaction():
                db.conn.execute('INSERT INTO candle_cache VALUES (?,?,?)',
                                (key, json.dumps(payload), timestamp / 1000 + 30))
            assert await scanner.watchlist_analytics.collect_one()
            row, = db.watchlist_rows()
            assert row['volume_analytics']['metrics']['volume_1m'] == 0
            assert row['volume_analytics']['metrics']['rvol_1m'] == 0
            assert not await scanner.watchlist_analytics.collect_one()
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_trending_vwap_and_manual_watch_are_independent(monkeypatch):
    async def scenario():
        monkeypatch.setattr('app.db.now_ms', lambda: NOW)
        db = Database()
        scanner = Scanner(Settings(), db)
        worker = scanner.watchlist_analytics
        try:
            created = NOW - 2 * MINUTE
            pair_id = seed(db, watchlist=False, created=created)
            db.conn.execute("INSERT INTO trending_pools VALUES ('solana',?,?,?,?)", (POOL, created, NOW, NOW))
            db.set_market(pair_id, {'priceUsd': '1.9', 'volume': {'m5': 5000, 'h1': 9000, 'h24': 110000},
                                    'liquidity': {'usd': 12000}}, 60)
            pair, = worker.due_rows(NOW)
            assert pair['trending'] and not db.watchlist_rows()
            bars = [candle(created, 100), Candle(NOW - MINUTE, 2, 3, 1, 2, 200), candle(NOW, 1000)]
            assert worker.save(pair, bars, 'test', NOW, NOW)
            row, = db.trending_screener()
            assert row['vwap'] == pytest.approx(1.5)
            assert row['vwap_minutes'] == 2 and row['vwap_at'] == NOW - MINUTE
            assert row['volume_m5'] == 5000 and row['volume_h1'] == 9000
            assert db.add_to_watchlist(pair_id)
            entry, = db.watchlist_rows()
            assert entry['watchlist_reason'] == 'manual' and entry['source_pair_id'] == pair_id
            assert len(worker.due_rows(NOW + MINUTE)) == 1
            assert db.remove_watchlist(entry['id'])
            assert len(worker.due_rows(NOW + MINUTE)) == 1
            assert db.trending_screener()[0]['id'] == pair_id
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_vwap_requires_contiguous_minutes_and_positive_turnover():
    from app.watchlist_analytics import rolling_vwap
    rows = [(NOW - i * MINUTE, 10, 'test', 3, 1, 2) for i in range(1, 61)]
    assert rolling_vwap(rows, CREATED) == (2, 60)
    assert rolling_vwap(rows[:10] + rows[11:], CREATED) == (None, 0)
    assert rolling_vwap([(NOW - MINUTE, 0, 'test', 1, 1, 1)], NOW - MINUTE) == (None, 0)


def test_manual_add_promotes_an_already_tracked_pool(monkeypatch):
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    db = Database()
    try:
        pair_id = seed(db, reason='exceptional_volume')
        original, = db.watchlist_rows()
        assert db.add_to_watchlist(pair_id)
        manual, = db.watchlist_rows()
        assert manual['id'] == original['id']
        assert manual['watchlist_reason'] == 'manual'
    finally:
        db.close()
