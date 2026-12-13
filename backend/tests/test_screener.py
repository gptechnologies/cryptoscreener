import asyncio
from dataclasses import replace
import sqlite3

from fastapi.testclient import TestClient

from app.config import Settings
from app.candles import Candle
from app.db import Database, now_ms
from app.main import create_app
from app.scanner import Scanner

PAIR = '6YX9meWTvAYRtCyTbxibAw6RgoXoyyeaCo8R7LMpump'
SECOND = '4qD3tDKcTSDze4BBBw24qHbi8LXaLMMzZiBkb4xx7tWT'


def seed(db):
    db.add_discovered('solana', PAIR, 'TEST')
    pair_id = db.get_pair_by_address('solana', PAIR)['id']
    db.qualify(pair_id, '5m', 15000)
    db.record_candle(pair_id, '5m', 300000, 15000, True)
    db.conn.execute('UPDATE pairs SET name=?,dex_id=? WHERE id=?', ('Test Token', 'meteora', pair_id))
    db.conn.commit()
    return pair_id


def test_additive_pin_migration_preserves_evidence(tmp_path):
    path = tmp_path / 'old.db'
    db = Database(path)
    pair_id = seed(db)
    before = dict(db.get_pair(pair_id))
    before.pop('pinned_at')
    candles = [tuple(row) for row in db.conn.execute('SELECT * FROM candidate_candles')]
    db.close()
    # Rebuild the pairs table without the new column, as in the prior release.
    with sqlite3.connect(path) as conn:
        columns = [row[1] for row in conn.execute('PRAGMA table_info(pairs)') if row[1] != 'pinned_at']
        schema = conn.execute("SELECT sql FROM sqlite_master WHERE name='pairs'").fetchone()[0]
        schema = schema.replace(', pinned_at INTEGER', '')
        conn.execute('ALTER TABLE pairs RENAME TO previous_pairs')
        conn.execute(schema)
        fields = ','.join(columns)
        conn.execute(f'INSERT INTO pairs ({fields}) SELECT {fields} FROM previous_pairs')
        conn.execute('DROP TABLE previous_pairs')
    db = Database(path)
    after = dict(db.get_pair(pair_id))
    assert after.pop('pinned_at') is None
    assert after == before
    assert [tuple(row) for row in db.conn.execute('SELECT * FROM candidate_candles')] == candles
    compact = db.qualified(compact=True)[0]
    assert compact['name'] == 'Test Token'
    assert compact['dex_id'] == 'meteora'
    assert compact['qualification_volume'] == 15000
    pinned = db.set_pinned(pair_id, True)
    assert pinned['pinned_at']
    assert db.set_pinned(pair_id, True) == pinned
    db.close()
    db = Database(path)
    assert db.qualified(compact=True)[0]['pinned_at'] == pinned['pinned_at']
    assert db.set_pinned(pair_id, False) == {'id': pair_id, 'pinned_at': None}
    db.set_pinned(pair_id, True)
    assert db.delete_qualified(pair_id)
    assert db.set_pinned(pair_id, True) is None
    assert not db.add_discovered('solana', PAIR, 'TEST')
    db.close()


def test_pin_api_validation_events_and_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'api.db', streaming_enabled=False)
    app = create_app(config)
    with TestClient(app) as client:
        async def prepare():
            pair_id = seed(app.state.db)
            app.state.db.add_discovered('solana', SECOND, 'CANDIDATE')
            candidate_id = app.state.db.get_pair_by_address('solana', SECOND)['id']
            return pair_id, candidate_id
        pair_id, candidate_id = client.portal.call(prepare)
        events = []
        monkeypatch.setattr(app.state.scanner.events, 'publish', events.append)
        before = client.get('/api/qualified').json()['pairs'][0]
        assert client.get('/api/snapshot').json()['qualified'][0]['dex_id'] == 'meteora'
        endpoint = f'/api/qualified/{pair_id}'
        for body in ({}, {'pinned': 1}, {'pinned': 'false'}, {'pinned': None}, {'pinned': True, 'status': 'NEW'}):
            assert client.patch(endpoint, json=body).status_code == 422
        assert client.patch(f'/api/qualified/{candidate_id}', json={'pinned': True}).status_code == 404
        assert client.patch('/api/qualified/99999', json={'pinned': True}).status_code == 404
        assert events == []
        result = client.patch(endpoint, json={'pinned': True}).json()
        assert result['pinned_at']
        assert client.patch(endpoint, json={'pinned': True}).json() == result
        after = client.get('/api/qualified').json()['pairs'][0]
        assert {k: v for k, v in before.items() if k != 'pinned_at'} == {k: v for k, v in after.items() if k != 'pinned_at'}
        assert events == ['qualified_updated', 'qualified_updated']
        options = client.options(endpoint, headers={'Origin': 'http://localhost:5173', 'Access-Control-Request-Method': 'PATCH', 'Access-Control-Request-Headers': 'content-type'})
        assert options.status_code == 200
    with TestClient(create_app(config)) as client:
        assert client.get('/api/snapshot').json()['qualified'][0]['pinned_at'] == result['pinned_at']
        assert client.patch(endpoint, json={'pinned': False}).json()['pinned_at'] is None
        client.patch(endpoint, json={'pinned': True})
        assert client.delete('/api/qualified').json()['deleted'] == 1
        assert client.get('/api/snapshot').json()['qualified'] == []
        assert client.get('/api/candidates').json()['total'] == 1


def test_health_exposes_the_same_quote_staleness_threshold():
    async def scenario():
        db = Database()
        scanner = Scanner(replace(Settings(), qualified_refresh=80), db)
        try:
            pair_id = seed(db)
            db.set_market(pair_id, {'priceUsd': '1'}, 80)
            with db.transaction():
                db.conn.execute('UPDATE qualified_market_snapshot SET updated_at=?', (now_ms() - 200000,))
            health = scanner.health()
            assert health['market_stale_after_seconds'] == 240
            assert 'market_stale' not in health['errors']
            with db.transaction():
                db.conn.execute('UPDATE qualified_market_snapshot SET updated_at=?', (now_ms() - 241000,))
            assert 'market_stale' in scanner.health()['errors']
            assert db.delete_qualified(pair_id)
            assert 'market_stale' not in scanner.health()['errors']
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_compact_snapshot_omits_retired_rvol_but_full_history_survives(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'timestamps.db', streaming_enabled=False)
    with TestClient(create_app(config)) as client:
        def prepare():
            db = client.app.state.db
            pair_id = seed(db)
            timestamps = {'1m': 3_600_000, '5m': 3_300_000, '1h': 0}
            for timeframe, timestamp in timestamps.items():
                with db.transaction():
                    db.conn.execute('INSERT INTO qualified_rvol (pair_id,timeframe) VALUES (?,?)', (pair_id,timeframe))
                db.set_rvol(pair_id, timeframe, 2, 100, Candle(timestamp, 1, 1, 1, 1, 200), 60)
            return timestamps
        timestamps = client.portal.call(prepare)
        compact = client.get('/api/snapshot').json()['qualified'][0]
        full = client.get('/api/qualified').json()['pairs'][0]
        for timeframe, timestamp in timestamps.items():
            key = f'rvol_{timeframe}'
            assert not any('rvol' in key for key in compact)
            assert full[key] == 2
            assert full[f'{key}_candle_timestamp'] == timestamp
            assert full[f'{key}_updated_at'] > 0
        assert 'chart' not in compact


def test_scoped_clear_uses_current_pins_and_preserves_other_panel(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'scopes.db', streaming_enabled=False)
    with TestClient(create_app(config)) as client:
        def prepare():
            db = client.app.state.db
            first = seed(db)
            db.add_discovered('solana', SECOND, 'SECOND')
            second = db.get_pair_by_address('solana', SECOND)['id']
            db.qualify(second, '1m', 5000)
            return first, second
        first, second = client.portal.call(prepare)
        assert client.delete('/api/qualified?scope=invalid').status_code == 422
        assert len(client.get('/api/snapshot').json()['qualified']) == 2
        # Another client changes membership after this client's last snapshot.
        client.patch(f'/api/qualified/{first}', json={'pinned': True})
        assert client.delete('/api/qualified?scope=unpinned').json()['deleted'] == 1
        assert [p['id'] for p in client.get('/api/snapshot').json()['qualified']] == [first]
        assert client.delete('/api/qualified?scope=unpinned').json()['deleted'] == 0
        assert client.delete('/api/qualified?scope=pinned').json()['deleted'] == 1
        assert client.get('/api/snapshot').json()['qualified'] == []
        assert client.patch(f'/api/qualified/{second}', json={'pinned': True}).status_code == 404


def test_scoped_clear_rolls_back_all_deletions_on_failure(monkeypatch):
    db = Database()
    first = seed(db)
    db.add_discovered('solana', SECOND, 'SECOND')
    second = db.get_pair_by_address('solana', SECOND)['id']
    db.qualify(second, '1m', 5000)
    remove = db._remove_pair
    calls = []
    def fail_second(*args):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError('simulated failure')
        return remove(*args)
    monkeypatch.setattr(db, '_remove_pair', fail_second)
    import pytest
    with pytest.raises(RuntimeError):
        db.clear_qualified('unpinned')
    assert {p['id'] for p in db.qualified()} == {first, second}
    assert not db.ignored_pairs
    db.close()


def test_clear_pinned_preserves_unpinned_and_candidates():
    db = Database()
    first = seed(db)
    db.add_discovered('solana', SECOND, 'SECOND')
    second = db.get_pair_by_address('solana', SECOND)['id']
    db.qualify(second, '1m', 5000)
    db.set_pinned(first, True)
    assert db.clear_qualified('pinned') == [PAIR]
    assert [p['id'] for p in db.qualified()] == [second]
    assert db.set_pinned(second, True)['pinned_at']
    assert db.clear_qualified('unpinned') == []
    assert db.clear_qualified('all') == [SECOND]
    db.close()
