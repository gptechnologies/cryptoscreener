import asyncio
from dataclasses import replace
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.candles import Candle
from app.config import Settings
from app.db import Database, now_ms
from app.dexscreener import BrowserSource
from app.main import create_app, scanner_events
from app.scanner import Events, Scanner

PAIR = '6YX9meWTvAYRtCyTbxibAw6RgoXoyyeaCo8R7LMpump'
SECOND = '4qD3tDKcTSDze4BBBw24qHbi8LXaLMMzZiBkb4xx7tWT'


def test_dismissal_and_failed_pairs_survive_restart_and_ids_do_not_reuse(tmp_path):
    path = tmp_path / 'state.db'
    db = Database(path)
    db.add_discovered('solana', PAIR, 'ONE')
    old_id = db.get_pair_by_address('solana', PAIR)['id']
    db.qualify(old_id, '1m', 6000)
    db.clear_qualified()
    db.close()
    db = Database(path)
    assert not db.add_discovered('solana', PAIR, 'ONE')
    db.add_discovered('solana', SECOND, 'TWO')
    new_id = db.get_pair_by_address('solana', SECOND)['id']
    assert new_id > old_id
    db.set_market(old_id, {'priceUsd': '123'}, 5)
    assert db.conn.execute('SELECT COUNT(*) FROM qualified_market_snapshot').fetchone()[0] == 0
    db.fail(new_id)
    db.close()
    db = Database(path)
    assert not db.add_discovered('solana', SECOND, 'TWO')
    db.close()


def test_live_discovery_does_not_hide_candle_failure(tmp_path):
    async def scenario():
        db = Database(tmp_path / 'health.db')
        scanner = Scanner(Settings(), db)
        try:
            scanner.last_successful_scan = now_ms()
            scanner.browser.is_connected = lambda: True
            scanner.browser.pages = {view: SimpleNamespace(is_closed=lambda: False) for view in scanner.browser.views}
            for view in scanner.browser.views.values():
                view.update(state='healthy', last_successful_read=now_ms(), filters_verified=True)
            db.add_discovered('solana', PAIR, 'ONE')
            row = db.get_pair_by_address('solana', PAIR)
            db.candidate_error(row['id'], 'HTTP 403', 5)
            health = scanner.health()
            assert health['discovery_status'] == 'LIVE'
            assert health['status'] == 'degraded'
            assert 'candles' in health['errors']
            db.set_candidate_state(row['id'], 'WATCHING_1M', '1m', 5)
            assert scanner.health()['status'] == 'ok'
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_first_candle_refuses_truncated_recent_history():
    from app.providers.candles import CandleProvider
    async def scenario():
        db = Database()
        source = CandleProvider(Settings(), db)
        async def candles(pair, resolution, lane, before):
            return [Candle(120000, 1, 1, 1, 1, 50000)]
        source.candles = candles
        with pytest.raises(RuntimeError, match='Exact first candle is missing'):
            await source.first_candle({'pair_created_at': 60001}, 1)
        assert (await source.first_candle({'pair_created_at': 120001}, 1)).volume_usd == 50000
        await source.close()
        db.close()
    asyncio.run(scenario())


def test_push_reconnect_and_listener_cleanup():
    async def scenario():
        scanner = type('Stub', (), {'events': Events()})()
        stream = scanner_events(scanner)
        assert 'snapshot' in await stream.__anext__()
        scanner.events.publish('qualified_added')
        scanner.events.publish('candidate_updated')
        assert 'update' in await stream.__anext__()
        assert len(scanner.events.listeners) == 1
        await stream.aclose()
        assert not scanner.events.listeners
        stream = scanner_events(scanner)
        assert 'snapshot' in await stream.__anext__()
        await stream.aclose()
    asyncio.run(scenario())


def test_single_origin_app_snapshot_assets_deletion_and_restart(tmp_path, monkeypatch):
    # Run real API/database/lifespan; upstream tasks are isolated from the test.
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    dist = tmp_path / 'dist'
    dist.mkdir()
    (dist / 'index.html').write_text('<html>ChainIdeas</html>')
    config = replace(Settings(), database_path=tmp_path / 'api.db', frontend_path=dist,
                     streaming_enabled=False)
    app = create_app(config)
    with TestClient(app) as client:
        assert 'ChainIdeas' in client.get('/').text
        assert client.get('/healthz').json()['service'] == 'chainideas'
        assert client.get('/api/snapshot').json()['qualified'] == []
        db = app.state.db
        async def seed():
            db.add_discovered('solana', PAIR, 'TEST')
            pair_id = db.get_pair_by_address('solana', PAIR)['id']
            db.qualify(pair_id, '5m', 15000)
            return pair_id
        pair_id = client.portal.call(seed)
        assert client.get('/api/snapshot').json()['qualified'][0]['qualification_trigger'] == '5m'
        assert client.delete('/api/qualified').json() == {'deleted': 1}
        assert client.get('/api/snapshot').json()['qualified'] == []
        assert client.delete(f'/api/qualified/{pair_id}').status_code == 404
        assert client.get('/api/missing').status_code == 404
    with TestClient(create_app(config)) as client:
        assert client.get('/api/qualified').json() == {'pairs': []}
        async def rediscover():
            return client.app.state.db.add_discovered('solana', PAIR, 'TEST')
        assert not client.portal.call(rediscover)


def test_snapshot_does_not_silently_drop_pairs_after_old_display_limit():
    db = Database()
    for index in range(305):
        db.add_discovered('solana', f'pair{index}', 'TEST')
        db.qualify(db.get_pair_by_address('solana', f'pair{index}')['id'], '1m', 5000)
    assert len(db.qualified()) == 305
    db.close()


def test_missing_first_minute_can_still_qualify_on_first_five_minutes():
    from app.dexscreener import FirstCandleUnavailable

    async def scenario():
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            db.add_discovered('solana', PAIR, 'TEST')
            pair_id = db.get_pair_by_address('solana', PAIR)['id']
            db.set_metadata(pair_id, {'pairAddress': PAIR, 'dexId': 'pumpswap', 'pairCreatedAt': now_ms()-120000,
                                     'baseToken': {'address': 'B' * 32}, 'quoteToken': {'address': 'Q' * 32}})
            async def candle(pair, resolution):
                if resolution == 1:
                    raise FirstCandleUnavailable('truncated')
                return Candle(now_ms(), 1, 1, 1, 1, 12000)
            scanner.candles.first_candle = candle
            await scanner._evaluate(pair_id)
            assert db.get_pair(pair_id)['stage'] == '5m'
            await scanner._evaluate(pair_id)
            assert db.get_pair(pair_id)['status'] == 'QUALIFIED'
            assert db.get_pair(pair_id)['qualification_trigger'] == '5m'
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_missing_all_first_candles_retains_unverified_outcome():
    from app.dexscreener import FirstCandleUnavailable

    async def scenario():
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            db.add_discovered('solana', PAIR, 'TEST')
            pair_id = db.get_pair_by_address('solana', PAIR)['id']
            db.set_metadata(pair_id, {'pairAddress': PAIR, 'dexId': 'pumpswap', 'pairCreatedAt': now_ms()-120000,
                                     'baseToken': {'address': 'B' * 32}, 'quoteToken': {'address': 'Q' * 32}})
            async def candle(pair, resolution):
                raise FirstCandleUnavailable('truncated')
            scanner.candles.first_candle = candle
            for _ in range(3):
                await scanner._evaluate(pair_id)
            assert db.get_pair(pair_id)['status'] == 'UNVERIFIED'
            assert scanner.health()['unverified_count'] == 1
            assert not db.due_candidates()
            assert not db.qualified()
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_delisted_pair_is_labeled_and_recovers_when_api_returns():
    db = Database()
    db.add_discovered('solana', PAIR, 'TEST')
    pair_id = db.get_pair_by_address('solana', PAIR)['id']
    db.qualify(pair_id, '1m', 6000)
    db.market_missing(pair_id)
    assert db.qualified()[0]['market_unavailable_since']
    db.set_market(pair_id, {'priceUsd': '1'}, 5)
    assert db.qualified()[0]['market_unavailable_since'] is None
    assert db.qualified()[0]['price_usd'] == 1
    db.close()


def test_fresh_lifetime_volume_bound_saves_requests_without_changing_candle_data():
    async def scenario():
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            db.add_discovered('solana', PAIR, 'TEST')
            pair_id = db.get_pair_by_address('solana', PAIR)['id']
            db.set_metadata(pair_id, {'pairAddress': PAIR, 'dexId': 'pumpswap',
                                     'pairCreatedAt': now_ms() - 10000,
                                     'baseToken': {'address': 'B' * 32}, 'quoteToken': {'address': 'Q' * 32}})
            db.record_candle(pair_id, '1m', now_ms(), 300, False)
            db.set_market(pair_id, {'volume': {'h24': 400}}, 5)
            calls = []
            async def candle(pair, resolution):
                calls.append(resolution)
                return Candle(now_ms(), 1, 1, 1, 1, 5500)
            scanner.candles.first_candle = candle
            await scanner._evaluate(pair_id)
            assert calls == []
            assert db.candidates()[0]['volume_1m'] == 300
            assert not db.qualified()
            # The upper bound is used only to skip, never to qualify directly.
            db.set_market(pair_id, {'volume': {'h24': 6000}}, 5)
            await scanner._evaluate(pair_id)
            assert calls == [1]
            assert db.qualified()[0]['qualification_volume'] == 5500
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_volume_bound_never_skips_the_closed_candle_check():
    async def scenario():
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            db.add_discovered('solana', PAIR, 'TEST')
            pair_id = db.get_pair_by_address('solana', PAIR)['id']
            db.set_metadata(pair_id, {'pairAddress': PAIR, 'dexId': 'pumpswap',
                                     'pairCreatedAt': now_ms() - 120000,
                                     'baseToken': {'address': 'B' * 32}, 'quoteToken': {'address': 'Q' * 32}})
            db.record_candle(pair_id, '1m', now_ms() - 120000, 300, True)
            db.set_market(pair_id, {'volume': {'h24': 400}}, 5)
            calls = []
            async def candle(pair, resolution):
                calls.append(resolution)
                return Candle(now_ms() - 120000, 1, 1, 1, 1, 350)
            scanner.candles.first_candle = candle
            await scanner._evaluate(pair_id)
            assert calls == [1]
            assert db.get_pair(pair_id)['stage'] == '5m'
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())
