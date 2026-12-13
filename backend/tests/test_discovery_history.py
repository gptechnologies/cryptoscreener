import asyncio
import csv
from dataclasses import replace
from datetime import datetime, timezone
import io

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database, now_ms
from app.discovery_history import csv_chunks
from app.main import create_app
from app.scanner import Scanner


POOL = '4qD3tDKcTSDze4BBBw24qHbi8LXaLMMzZiBkb4xx7tWT'


def quote(address=POOL, *, volume=999_999, liquidity=25_000, created=None):
    return {'chainId': 'solana', 'pairAddress': address, 'pairCreatedAt': created or now_ms() - 120_000,
            'baseToken': {'address': 'mint', 'symbol': 'TST', 'name': 'Test Token'},
            'quoteToken': {'address': 'quote'}, 'dexId': 'pumpswap', 'marketCap': 0,
            'liquidity': {'usd': liquidity}, 'volume': {'h24': volume}}


def admit(db, market):
    db.observe('5m', 'solana/' + market['pairAddress'], 'TST', 100)
    return db.resolve_observation(db.due_observations()[0], market)


def test_history_merges_resolved_aliases_and_survives_deletion(tmp_path):
    path = tmp_path / 'scanner.db'
    db = Database(path)
    created = now_ms() - 120_000
    timestamp = created + 60_000
    db.observe('5m', 'solana/' + POOL.lower(), 'TST', 5, seen_at=timestamp)
    db.observe('1h', 'solana/' + POOL, 'TST', 5, seen_at=timestamp + 1)
    market = quote(created=created)
    pair_id = db.resolve_observation(db.due_observations()[0], market)
    db.resolve_observation(db.due_observations()[0], market)
    db.record_candle(pair_id, '1m', created, 0, True)
    db.record_candle(pair_id, '5m', created, 10_001, True)
    db.qualify(pair_id, '5m', 10_001)
    assert db.delete_qualified(pair_id)
    db.observe('5m', 'solana/' + POOL.lower(), 'TST', 5)
    db.close()

    db = Database(path)
    row, = db.conn.execute('SELECT * FROM discovery_history')
    assert row['pool_address'] == POOL and row['identity_verified']
    assert row['discovered_at'] == timestamp and row['first_source'] == '5m'
    assert row['initial_market_cap_usd'] == 0 and row['initial_liquidity_usd'] == 25_000
    assert row['first_1m_volume_usd'] == 0 and row['first_1h_volume_usd'] is None
    assert row['qualification_reason'] == '5m' and row['admitted_at'] <= row['qualified_at']
    assert {r[0] for r in db.conn.execute('SELECT source FROM discovery_history_sources')} == {'5m', '1h'}
    db.close()


def test_split_intake_deduplicates_requests_and_retains_rejected_and_overflow_sightings():
    async def scenario():
        db = Database()
        scanner = Scanner(Settings(), db)
        timestamp = now_ms() - 5_000
        calls = []

        async def pairs(chain, addresses):
            calls.append((chain, addresses))
            return [quote(created=timestamp - 600_000)]

        try:
            scanner.api.pairs = pairs
            db.observe('5m', 'solana/' + POOL, 'TST', 2, seen_at=timestamp)
            db.observe('1h', 'solana/' + POOL, 'TST', 2, seen_at=timestamp + 1)
            assert not db.observe('5m', 'solana/' + 'a' * 32, 'OVERFLOW', 2)
            assert await scanner.resolve_observations()
            assert calls == [('solana', [POOL])]
            assert len(db.qualified()) == 1
            pool, overflow = list(db.conn.execute('SELECT * FROM discovery_history ORDER BY discovered_at'))
            assert pool['first_source'] == '5m' and pool['admitted_at'] is not None
            assert overflow['symbol'] == 'OVERFLOW' and overflow['admitted_at'] is None
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_csv_uses_inclusive_utc_dates_and_preserves_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'scanner.db')
    db = Database(config.database_path)
    midnight = int(datetime(2026, 10, 24, tzinfo=timezone.utc).timestamp() * 1000)
    with db.transaction():
        db.history.see('solana', POOL, midnight + 86_399_999, '5m', '=TST')
        db.history.fill('solana', POOL, initial_liquidity_usd=0)
        db.history.see('base', 'other', midnight + 86_400_000, '1h')
    db.close()
    with TestClient(create_app(config)) as client:
        response = client.get('/api/discovery-history.csv?from=2026-10-24&to=2026-10-24')
        assert response.status_code == 200 and response.headers['content-disposition'].startswith('attachment;')
        reader = csv.DictReader(io.StringIO(response.text))
        assert reader.fieldnames[:2] == ['discovered_date_ny', 'discovered_time_ny']
        entry, = reader
        assert entry['discovered_date_ny'] == '2026-10-24'
        assert entry['discovered_time_ny'] == '19:59:59.999'
        assert entry['discovered_at'] == '2026-10-24T23:59:59.999Z'
        assert entry['symbol'] == "'=TST" and entry['initial_liquidity_usd'] == '0.0'
        assert entry['first_1m_volume_usd'] == '' and entry['volume_screener_admitted'] == 'No'
        assert len(list(csv.DictReader(io.StringIO(client.get('/api/discovery-history.csv').text)))) == 2
        assert client.get('/api/discovery-history.csv?from=2026-10-25&to=2026-10-24').status_code == 422


def test_csv_discovery_date_uses_new_york_midnight_in_winter():
    db = Database()
    try:
        timestamp = int(datetime(2026, 12, 8, 3, 19, tzinfo=timezone.utc).timestamp() * 1000)
        with db.transaction():
            db.history.see('solana', POOL, timestamp, '5m')
        entry, = csv.DictReader(io.StringIO(''.join(csv_chunks(db.conn, None, None))))
        assert entry['discovered_date_ny'] == '2026-12-07'
        assert entry['discovered_time_ny'] == '22:19:00.000'
        assert entry['discovered_at'] == '2026-12-08T03:19:00.000Z'
    finally:
        db.close()


def test_backfill_recovers_qualification_but_not_a_missing_initial_quote(tmp_path):
    path = tmp_path / 'scanner.db'
    db = Database(path)
    pair_id = admit(db, quote())
    db.record_candle(pair_id, '5m', now_ms() - 120_000, 15_000, True)
    db.qualify(pair_id, '5m', 15_000)
    with db.transaction():
        db.conn.execute("DELETE FROM scanner_state WHERE key='discovery_history_backfilled'")
        db.conn.execute('DELETE FROM discovery_history')
        db.conn.execute('DELETE FROM discovery_history_sources')
    db.close()
    db = Database(path)
    db.set_metadata(pair_id, quote())
    row, = db.conn.execute('SELECT * FROM discovery_history')
    assert row['first_source'] == '5m' and row['qualification_reason'] == '5m'
    assert row['first_5m_volume_usd'] == 15_000 and row['initial_quote_at'] is None
    db.close()


def test_browse_archive_after_removal_and_search_sort_before_paging(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'scanner.db')
    db = Database(config.database_path)
    market = {**quote(volume=0), 'priceChange': {'m5': -3.5, 'h1': 0}}
    pair_id = admit(db, market)
    db.set_metadata(pair_id, quote(volume=90_000))
    assert db.delete_qualified(pair_id)
    with db.transaction():
        db.history.see('base', 'PoolOther', 2, '1h', 'test_2')
        db.history.see('solana', 'PoolMissing', None, symbol='test%')
        db.history.fill('base', 'PoolOther', initial_volume_h24=500)
    db.close()
    with TestClient(create_app(config)) as client:
        def browse(**params):
            response = client.get('/api/discovery-history', params=params)
            assert response.status_code == 200
            return response.json()

        assert browse(limit=1)['pairs'][0]['pair_address'] == POOL
        assert browse(page=2, limit=1)['pairs'][0]['chain'] == 'base'
        assert browse(limit=1, page=99)['page'] == 3
        assert browse(q='tEsT')['total'] == 3
        for term in ('mint', POOL[-8:], 'Test Token', 'PUMPSWAP'):
            row, = browse(q=term)['pairs']
            assert row['volume_h24'] == row['price_change_1h'] == 0
            assert row['price_change_5m'] == -3.5 and row['pair_age'] >= 0
        assert browse(q='%')['pairs'][0]['pair_address'] == 'PoolMissing'
        assert browse(q='test_2')['total'] == browse(q='base')['total'] == 1
        assert browse(q='nonexistent')['pairs'] == []
        for direction, expected in [('asc', [POOL, 'PoolOther']), ('desc', ['PoolOther', POOL])]:
            rows = browse(sort='volume_h24', direction=direction)['pairs']
            assert [row['pair_address'] for row in rows] == expected + ['PoolMissing']
        for key in ('symbol', 'pair_age', 'market_cap', 'liquidity_usd', 'price_change_5m', 'price_change_1h'):
            assert browse(sort=key)['total'] == 3
        assert client.get('/api/discovery-history?sort=unknown').status_code == 422
