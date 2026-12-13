"""Capacity, coverage and startup regressions without upstream network traffic."""
import asyncio
from dataclasses import replace
import json

from fastapi.testclient import TestClient
import httpx
import pytest

from app.config import Settings
from app.db import Database, now_ms
from app.main import create_app
from app.providers.budget import Deferred
from app.providers.programs import PROGRAMS
from app.providers.solana import SolanaSource
from app.scanner import Scanner

POOL = 'EcKdvcWLohREiU2GvrwyhbzWFnhcmDapWeKDnm5X1PXQ'
MINT = 'CcNoA5qWwz2739WiwMzuJKprt1BLm1Mz3j2TK7bPpump'
SOL = 'So11111111111111111111111111111111111111112'
PUMP = 'pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA'


def config(**kw):
    return Settings(scanner_source='helius', streaming_enabled=False, **kw)


def seed(db, address, volume=None, liquidity=25_000, txns=3):
    db.add_discovered('solana', address, 'TEST', status='SCREENING')
    pair = db.get_pair_by_address('solana', address)
    if volume is not None:
        db.set_metadata(pair['id'], {'pairAddress': address, 'dexId': 'pumpswap',
                                    'baseToken': {'address': MINT}, 'quoteToken': {'address': SOL},
                                    'pairCreatedAt': now_ms() - 120000})
        db.set_market(pair['id'], {'volume': {'h24': volume, 'm5': volume},
                                  'liquidity': {'usd': liquidity},
                                  'txns': {'m5': {'buys': txns}}}, 60)
    return pair['id']


def test_only_indexed_active_pools_enter_bounded_candle_queue():
    db = Database()
    missing = seed(db, 'missing')
    low = seed(db, 'low', 3999)
    active = seed(db, 'active', 6000)
    stronger = seed(db, 'stronger', 10000)
    settings = config(max_candidates=1)
    db.screen_candidates(settings)
    assert [p['id'] for p in db.due_candidates()] == [stronger]
    assert all(db.get_pair(pid)['status'] == 'SCREENING' for pid in (missing, low, active))
    assert db.counts()['screening_candidates'] == 3
    db.qualify(stronger, '1m', 5500)
    db.screen_candidates(settings)
    assert [p['id'] for p in db.due_candidates()] == [active]
    # Snapshot activity never qualifies a pool by itself.
    assert len(db.qualified()) == 1
    db.close()


def test_optional_liquidity_transactions_quote_and_freshness_screening():
    db = Database()
    pid = seed(db, POOL, 6000, liquidity=4999, txns=2)
    settings = config(admission_min_liquidity=5000, admission_min_transactions=3)
    db.screen_candidates(settings)
    assert not db.due_candidates()
    db.set_market(pid, {'volume': {'h24': 6000}, 'liquidity': {'usd': 25_000},
                        'txns': {'m5': {'buys': 3}}}, 60)
    db.screen_candidates(settings)
    assert db.due_candidates()[0]['id'] == pid
    with db.conn:
        db.conn.execute('UPDATE qualified_market_snapshot SET updated_at=?', (now_ms() - 180001,))
    db.screen_candidates(settings)
    assert not db.due_candidates()
    db.set_market(pid, {'volume': {'h24': 6000}, 'liquidity': {'usd': 25_000},
                        'txns': {'m5': {'buys': 3}}}, 60)
    with db.conn:
        db.conn.execute('UPDATE pairs SET quote_address=? WHERE id=?', ('unsupported', pid))
    db.screen_candidates(settings)
    assert not db.due_candidates()
    db.close()


def test_restart_and_readmission_preserve_original_first_candle_and_stage(tmp_path):
    path = tmp_path / 'scanner.db'
    db = Database(path)
    pid = seed(db, POOL, 6000)
    db.set_candidate_state(pid, 'WATCHING_5M', '5m', 0)
    timestamp = db.get_pair(pid)['pair_created_at'] // 300000 * 300000
    db.record_candle(pid, '1m', timestamp, 100, True)
    db.screen_candidates(config())
    assert db.get_pair(pid)['status'] == 'SCREENING'
    db.close()
    db = Database(path)
    db.set_market(pid, {'volume': {'h24': 9000}, 'liquidity': {'usd': 25_000}}, 60)
    db.screen_candidates(config())
    pair = db.get_pair(pid)
    assert pair['status'] == 'WATCHING_5M' and pair['stage'] == '5m'
    assert pair['pair_created_at'] // 300000 * 300000 == timestamp
    assert db.candidates()[0]['volume_1m'] == 100
    with db.conn:
        db.conn.execute('UPDATE pairs SET first_seen_at=? WHERE id=?', (now_ms() - 7*3600000, pid))
    db.screen_candidates(config())
    assert db.get_pair(pid)['status'] == 'UNVERIFIED'
    assert not db.due_candidates()
    db.close()


def test_existing_backlog_is_parked_without_touching_qualified_or_inflight():
    db = Database()
    parked = seed(db, 'parked', 100)
    inflight = seed(db, 'busy', 6000)
    saved = seed(db, 'saved', 6000)
    db.qualify(saved, '1m', 5500)
    db.set_candidate_state(parked, 'WATCHING_1M', '1m', 0)
    db.set_candidate_state(inflight, 'WATCHING_1M', '1m', 0)
    db.screen_candidates(config(max_candidates=1), {inflight})
    assert db.get_pair(parked)['status'] == 'SCREENING'
    assert db.get_pair(inflight)['status'] == 'WATCHING_1M'
    assert db.get_pair(saved)['status'] == 'QUALIFIED'
    db.close()


def test_stream_closes_on_capacity_without_receiving_discarded_events(monkeypatch):
    async def run():
        db = Database()
        source = SolanaSource(config(helius_api_key='test', max_screening_candidates=1), db)
        event = {'method': 'parsedTransactionNotification', 'params': {'result': {'value': {
            'transaction': {'status': 'ok'}, 'instructions': [{'programId': PUMP,
            'instructionName': 'create_pool', 'decoded': {'accounts': [{'name': 'pool', 'pubkey': POOL}]}}]}}}}
        class Socket:
            received = 0
            closed = False
            async def __aenter__(self): return self
            async def __aexit__(self, *args): self.closed = True
            async def send(self, payload):
                filter_ = json.loads(payload)['params'][0]
                assert PROGRAMS[PUMP][0] == 'PumpSwap' and PUMP in filter_['programs']
                assert not any(PROGRAMS[key][0] == 'Pump.fun' for key in filter_['programs'])
                assert SOL in filter_['accounts']['include']
            async def recv(self):
                self.received += 1
                return json.dumps({'result': 1}) if self.received == 1 else json.dumps(event)
        socket = Socket()
        monkeypatch.setattr('app.providers.solana.websockets.connect', lambda *a, **kw: socket)
        await source.start()
        for _ in range(100):
            await asyncio.sleep(.001)
            if socket.closed: break
        assert socket.closed and socket.received == 2
        assert source.health()['helius_credits_today'] == 1
        assert source.capacity_paused
        assert not db.due_candidates()
        await source.close()
        db.close()
    asyncio.run(run())


def test_pumpfun_opt_in_and_explicit_program_allowlist():
    async def run():
        db = Database()
        source = SolanaSource(config(discovery_include_pumpfun=True), db)
        assert any(PROGRAMS[p][0] == 'Pump.fun' for p in source.subscription_filter()['programs'])
        assert 'accounts' not in source.subscription_filter()  # Mint creation has no quote account.
        await source.close()
        source = SolanaSource(config(discovery_program_ids=(PUMP,)), db)
        assert source.subscription_filter()['programs'] == [PUMP]
        await source.close()
        db.close()
    asyncio.run(run())


def test_paid_candles_use_authenticated_onchain_api_and_separate_budget():
    async def run():
        db = Database()
        source = SolanaSource(config(candle_provider='coingecko', coingecko_api_key='secret',
                                     coingecko_requests_per_minute=120, candle_daily_requests=1), db)
        await source.client.aclose()
        requests = []
        def respond(request):
            requests.append(request)
            assert request.headers['x-cg-pro-api-key'] == 'secret'
            assert request.url.path == '/api/v3/onchain/networks/solana/pools/' + POOL + '/ohlcv/minute'
            assert 'secret' not in str(request.url)
            return httpx.Response(200, json={'data': {'attributes': {'ohlcv_list': [[60,1,1,1,1,6000]]}}})
        source.client = httpx.AsyncClient(base_url='https://pro-api.coingecko.com/api/v3/onchain',
            headers={'x-cg-pro-api-key': 'secret'}, transport=httpx.MockTransport(respond))
        await source.candles({'pair_address': POOL, 'token_address': MINT}, 1, 'candidate')
        assert source.health()['candle_requests_today'] == 1
        assert source.budget.used('gecko', source.budget.periods()[0]) == 0
        with pytest.raises(Deferred, match='budget reached'):
            await source.get('/another-pool', {}, 'rvol')
        assert len(requests) == 1
        await source.close()
        db.close()
    asyncio.run(run())


def test_qualification_receives_released_capacity_without_bypassing_global_pacing():
    async def run():
        db = Database()
        pid = seed(db, POOL, 6000)
        db.qualify(pid, '1m', 5500)
        source = SolanaSource(config(), db)
        clock = [100.0]
        source.budget.clock = lambda: clock[0]
        await source.client.aclose()
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={})
        source.client = httpx.AsyncClient(base_url='https://example.com', transport=httpx.MockTransport(respond))
        await source.get('/candidate', {}, 'candidate')
        # Global pacing still forbids immediate calls.
        with pytest.raises(Deferred):
            await source.get('/candidate', {}, 'candidate')
        clock[0] += 6
        await source.get('/candidate', {}, 'candidate')  # No 30-second idle lane wait.
        db.add_discovered('solana', 'active', 'TEST')
        clock[0] += 6
        await source.get('/candidate', {}, 'candidate')
        clock[0] += 6
        await source.get('/candidate', {}, 'candidate')  # Full qualification share remains available.
        assert len(calls) == 4
        assert source.lane_rates() == {'candidate': 11, 'backfill': 1}
        await source.close()
        db.close()
    asyncio.run(run())


def test_full_screening_queue_does_not_spend_backfill_requests():
    async def run():
        db = Database()
        source = SolanaSource(config(max_screening_candidates=1), db)
        source.accept(POOL, 'helius')
        async def unexpected(*a, **kw):
            raise AssertionError('Backfill cannot spend requests when no records can be retained')
        source.get = unexpected
        assert await source.discover() == []
        await source.close()
        db.close()
    asyncio.run(run())


def test_legacy_capacity_setting_does_not_restore_5000_candle_workers():
    assert config(max_candidates=5000).active_candidate_limit == 200


def test_startup_snapshot_is_bounded_and_pagination_survives_new_discoveries(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    app = create_app(replace(config(), database_path=tmp_path / 'api.db'))
    with TestClient(app) as client:
        def seed_api():
            db = app.state.db
            for i in range(151): seed(db, 'pool' + str(i))
            saved = seed(db, 'qualified', 6000)
            db.qualify(saved, '1m', 5500)
            with db.conn:
                db.conn.execute("UPDATE qualified_rvol SET chart_json=? WHERE pair_id=?", (json.dumps([{'large': 'x'*10000}]), saved))
        client.portal.call(seed_api)
        snapshot = client.get('/api/snapshot').json()
        assert snapshot['candidates'] == [] and len(snapshot['qualified']) == 1
        assert 'chart_json' not in snapshot['qualified'][0]
        assert not any('rvol' in key for key in snapshot['qualified'][0])
        page = client.get('/api/candidates').json()
        assert len(page['pairs']) == 50 and page['total'] == 151
        first_ids = {p['id'] for p in page['pairs']}
        client.portal.call(lambda: seed(app.state.db, 'new-arrival'))
        next_page = client.get('/api/candidates', params={'before': page['next_cursor']}).json()
        assert not first_ids.intersection(p['id'] for p in next_page['pairs'])
        assert len(next_page['pairs']) == 50 and next_page['total'] == 152
        assert client.get('/api/candidates?limit=10000').status_code == 422
        assert len(client.get('/api/snapshot?include_candidates=true').json()['candidates']) == 50
