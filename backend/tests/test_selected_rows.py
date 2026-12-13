from dataclasses import replace
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.scanner import Scanner


def add(db, address, *, qualified=False, pinned=False, chain='solana'):
    db.add_discovered(chain, address, 'SAME SYMBOL')
    pair_id = db.get_pair_by_address(chain, address)['id']
    if qualified:
        db.qualify(pair_id, '1m', 6000)
    if pinned:
        db.set_pinned(pair_id, True)
    return pair_id


def test_selected_deletion_is_scoped_idempotent_and_persistent(tmp_path):
    path = tmp_path / 'selection.db'
    db = Database(path)
    selected = add(db, 'A' * 32, qualified=True)
    untouched = add(db, 'B' * 32, qualified=True)
    pinned = add(db, 'C' * 32, qualified=True, pinned=True)
    candidate = add(db, 'D' * 32)
    db.record_candle(selected, '1m', 60000, 6000, True)
    removed = db.delete_selected('unpinned', [selected, selected, pinned, candidate, 99999])
    assert [row['id'] for row in removed] == [selected]
    assert db.delete_selected('unpinned', [selected]) == []
    assert db.get_pair(untouched) and db.get_pair(pinned) and db.get_pair(candidate)
    for table in ('candidate_candles', 'qualified_market_snapshot', 'qualified_rvol', 'liquidity_audits'):
        assert not db.conn.execute(f'SELECT 1 FROM {table} WHERE pair_id=?', (selected,)).fetchone()
    db.close()
    db = Database(path)
    assert db.is_ignored('solana', 'A' * 32)
    assert not db.add_discovered('solana', 'A' * 32, 'REPEATED')
    assert db.get_pair(untouched)
    db.close()


def test_discovery_deletes_only_selected_candidates_and_excludes_rediscovery():
    db = Database()
    selected = add(db, 'A' * 32)
    untouched = add(db, 'B' * 32)
    moved = add(db, 'C' * 32, qualified=True)
    assert [row['id'] for row in db.delete_selected('discovery', [selected, moved])] == [selected]
    assert db.get_pair(untouched) and db.get_pair(moved)
    assert not db.add_discovered('solana', 'A' * 32, 'REPEATED')
    db.close()


def test_streaming_removes_underlying_pinned_and_unpinned_solana_pools_only():
    db = Database()
    db.set_watched_chains(['solana', 'ethereum'])
    unpinned = add(db, 'A' * 32, qualified=True)
    pinned = add(db, 'B' * 32, qualified=True, pinned=True)
    other_chain = add(db, 'A' * 32, qualified=True, chain='ethereum')
    untouched = add(db, 'C' * 32, qualified=True)
    removed = db.delete_selected('streaming', [unpinned, pinned, other_chain])
    assert {row['id'] for row in removed} == {unpinned, pinned}
    assert db.get_pair(other_chain) and db.get_pair(untouched)
    db.close()


def test_selection_respects_current_chain_filter_and_pin_membership():
    db = Database()
    db.set_watched_chains(['solana', 'ethereum'])
    moved = add(db, 'A' * 32, qualified=True)
    hidden_chain = add(db, 'B' * 32, qualified=True, chain='ethereum')
    untouched = add(db, 'C' * 32, qualified=True)
    # Controls may have changed in another client after these IDs were selected.
    db.set_pinned(moved, True)
    db.set_watched_chains(['solana'])
    assert db.delete_selected('unpinned', [moved, hidden_chain]) == []
    assert all(db.get_pair(pair_id) for pair_id in (moved, hidden_chain, untouched))
    assert not db.ignored_pairs
    db.close()


def test_watchlist_selection_is_independent_and_keeps_exclusions():
    db = Database()
    first = add(db, 'A' * 32, qualified=True)
    second = add(db, 'B' * 32, qualified=True)
    with db.transaction():
        db._add_watchlist(first, 'trending')
        db._add_watchlist(second, 'trending')
    entries = db.watchlist_rows()
    selected = entries[0]['id']
    assert [row['id'] for row in db.delete_selected('watchlist', [selected])] == [selected]
    assert len(db.watchlist_rows()) == 1
    assert db.get_pair(first) and db.get_pair(second)
    with db.transaction():
        db._add_watchlist(second, 'trending')
    assert len(db.watchlist_rows()) == 1
    db.close()


def test_selected_deletion_rolls_back_data_and_memory_on_failure(monkeypatch):
    db = Database()
    ids = [add(db, address * 32, qualified=True) for address in ('A', 'B')]
    original = db._remove_pair
    count = 0

    def failing(pair_id):
        nonlocal count
        original(pair_id)
        count += 1
        if count == 2:
            raise sqlite3.OperationalError('write failed')

    monkeypatch.setattr(db, '_remove_pair', failing)
    with pytest.raises(sqlite3.OperationalError):
        db.delete_selected('unpinned', ids)
    assert all(db.get_pair(pair_id) for pair_id in ids)
    assert not db.ignored_pairs
    assert not db.conn.execute('SELECT 1 FROM ignored_pairs').fetchone()
    db.close()


def test_batch_api_validates_ids_and_unregisters_only_deleted_pools(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    app = create_app(replace(Settings(), database_path=tmp_path / 'api.db', streaming_enabled=False, helius_api_key=''))
    with TestClient(app) as client:
        def seed():
            return [add(app.state.db, address * 32, qualified=True) for address in ('A', 'B')]
        first, second = client.portal.call(seed)
        events, unregistered = [], []
        monkeypatch.setattr(app.state.scanner.events, 'publish', events.append)
        monkeypatch.setattr(app.state.streaming, 'unregister_pair', unregistered.append)
        for body in ({}, {'scope': 'all', 'ids': [first]}, {'scope': 'unpinned', 'ids': []},
                     {'scope': 'unpinned', 'ids': ['1']}, {'scope': 'unpinned', 'ids': [True]},
                     {'scope': 'unpinned', 'ids': [0]}, {'scope': 'unpinned', 'ids': [first], 'all': True}):
            assert client.request('DELETE', '/api/rows', json=body).status_code == 422
        assert not events and not unregistered
        response = client.request('DELETE', '/api/rows', json={'scope': 'streaming', 'ids': [first, first, 99999]})
        assert response.json() == {'deleted_ids': [first], 'skipped_ids': [99999]}
        assert unregistered == ['A' * 32]
        assert events == ['qualified_removed', 'candidates_updated']
        assert client.get('/api/qualified').json()['pairs'][0]['id'] == second
        assert client.request('DELETE', '/api/rows', json={'scope': 'streaming', 'ids': [first]}).json() == {'deleted_ids': [], 'skipped_ids': [first]}
