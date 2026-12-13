import asyncio
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database, now_ms
from app.main import create_app
from app.scanner import Scanner


def seed_chains(db):
    ids = {}
    for chain in ('solana', 'ethereum', 'base'):
        for status in ('NEW', 'QUALIFIED'):
            address = f'{chain}-{status}'
            db.add_discovered(chain, address, chain.upper())
            pair_id = db.get_pair_by_address(chain, address)['id']
            if status == 'QUALIFIED':
                db.qualify(pair_id, '1m', 5000)
            ids[chain, status] = pair_id
    return ids


def test_default_selection_hides_other_chains_and_preserves_saved_rows():
    async def scenario():
        db = Database()
        ids = seed_chains(db)
        scanner = Scanner(Settings(), db)
        try:
            assert scanner.chain_settings()['watched_chains'] == ['solana']
            assert parse_qs(urlsplit(scanner.chain_settings()['discovery_url']).query)['chainIds'] == ['solana']
            assert {row['chain'] for row in db.candidates()} == {'solana'}
            assert {row['chain'] for row in db.qualified()} == {'solana'}
            assert {row['chain'] for row in db.due_candidates()} == {'solana'}
            assert {row['chain'] for row in db.due_market(include_unresolved=True)} == {'solana'}
            assert db.counts()['QUALIFIED'] == 1
            scanner.set_watched_chains(['base', 'solana'])
            assert parse_qs(urlsplit(scanner.health()['discovery_url']).query)['chainIds'] == ['base,solana']
            assert {row['chain'] for row in db.qualified()} == {'base', 'solana'}
            scanner.set_watched_chains([])
            assert not db.candidates() and not db.qualified() and not db.due_candidates()
            assert not db.due_market(include_unresolved=True)
            assert db.counts() == {'active_candidates': 0, 'screening_candidates': 0}
            assert db.clear_qualified('all') == []
            assert all(db.get_pair(pair_id) for pair_id in ids.values())
            scanner.set_watched_chains(['ethereum'])
            assert db.qualified()[0]['id'] == ids['ethereum', 'QUALIFIED']
            assert len(db.clear_qualified('all')) == 1
            assert db.get_pair(ids['solana', 'QUALIFIED'])
            assert db.get_pair(ids['base', 'QUALIFIED'])
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_selection_filters_before_pagination_and_intake_capacity():
    db = Database()
    ids = seed_chains(db)
    db.observe('combined', 'ethereum/off', 'OFF', 10)
    db.set_watched_chains(['solana'])
    assert db.candidates(limit=1)[0]['id'] == ids['solana', 'NEW']
    assert db.observe('combined', 'solana/on', 'ON', 1)
    assert not db.observe('combined', 'base/off', 'OFF', 10)
    assert not db.add_discovered('base', 'new-off', 'OFF')
    assert [row['identifier'] for row in db.due_observations(limit=1)] == ['solana/on']
    db.set_watched_chains(['ethereum'])
    assert [row['identifier'] for row in db.due_observations()] == ['ethereum/off']
    db.close()


def test_screening_does_not_expire_paused_chains():
    db = Database()
    ids = seed_chains(db)
    with db.transaction():
        db.conn.execute('UPDATE pairs SET first_seen_at=?', (now_ms() - 7 * 3600000,))
    db.set_watched_chains(['solana'])
    db.screen_candidates(Settings())
    assert db.get_pair(ids['solana', 'NEW'])['status'] == 'UNVERIFIED'
    assert db.get_pair(ids['ethereum', 'NEW'])['status'] == 'NEW'
    db.close()


def test_chain_api_persists_validates_and_broadcasts(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'chains.db', streaming_enabled=False)
    app = create_app(config)
    with TestClient(app) as client:
        assert client.get('/api/chains').json()['watched_chains'] == ['solana']
        events = []
        monkeypatch.setattr(app.state.scanner.events, 'publish', events.append)
        for body in ({}, {'watched_chains': None}, {'watched_chains': 'solana'},
                     {'watched_chains': [1]}, {'watched_chains': ['../base']},
                     {'watched_chains': ['solana'], 'extra': True}):
            assert client.patch('/api/chains', json=body).status_code == 422
        assert not events
        result = client.patch('/api/chains', json={'watched_chains': ['solana', 'base', 'base']})
        assert result.status_code == 200
        assert result.json()['watched_chains'] == ['base', 'solana']
        assert parse_qs(urlsplit(result.json()['discovery_url']).query)['chainIds'] == ['base,solana']
        assert 'chains_updated' in events
        assert client.get('/api/snapshot').json()['health']['watched_chains'] == ['base', 'solana']
        assert client.get('/api/snapshot').json()['health']['discovery_interval_seconds'] == 5
    with TestClient(create_app(config)) as client:
        assert client.get('/api/chains').json()['watched_chains'] == ['base', 'solana']
        assert parse_qs(urlsplit(client.get('/health').json()['discovery_url']).query)['chainIds'] == ['base,solana']
        assert client.patch('/api/chains', json={'watched_chains': []}).status_code == 200
    with TestClient(create_app(config)) as client:
        assert client.get('/api/chains').json()['watched_chains'] == []
        assert client.get('/health').json()['discovery_views']['5m']['state'] == 'paused'


def test_native_source_only_offers_solana_and_can_pause(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), scanner_source='helius', helius_api_key='test',
                     database_path=tmp_path / 'native.db', streaming_enabled=False)
    with TestClient(create_app(config)) as client:
        options = client.get('/api/chains').json()['available_chains']
        assert [option['id'] for option in options if option['available']] == ['solana']
        assert client.patch('/api/chains', json={'watched_chains': ['base']}).status_code == 422
        assert client.patch('/api/chains', json={'watched_chains': []}).status_code == 200
