import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.db import Database, now_ms
from app.dexscreener import FirstCandleUnavailable, PublicApi
from app.providers.budget import Budget, Deferred
from app.providers.programs import PROGRAMS, RAW_LAYOUTS, ALPHABET, pool_address
from app.providers.solana import SolanaSource
from app.scanner import Scanner

POOL = 'EcKdvcWLohREiU2GvrwyhbzWFnhcmDapWeKDnm5X1PXQ'
MINT = 'CcNoA5qWwz2739WiwMzuJKprt1BLm1Mz3j2TK7bPpump'
PUMP = 'pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA'


def config(**kw):
    return Settings(scanner_source='helius', streaming_enabled=False, **kw)


def encode58(raw):
    n = int.from_bytes(raw, 'big')
    result = ''
    while n:
        n, r = divmod(n, 58)
        result = ALPHABET[r] + result
    return result


def message(address=POOL):
    return {'method': 'parsedTransactionNotification', 'params': {'result': {'value': {
        'transaction': {'signature': 'signature', 'status': 'ok', 'error': None},
        'instructions': [{'programId': PUMP, 'instructionName': 'create_pool',
                          'decoded': {'accounts': [{'name': 'pool', 'pubkey': address}]}}]}}}}


def test_budget_survives_restart_and_utc_rollover(tmp_path):
    clock = [datetime(2026, 10, 31, 23, 59, tzinfo=timezone.utc).timestamp()]
    db = Database(tmp_path / 'budget.db')
    budget = Budget(db, lambda: clock[0])
    budget.charge('helius', 100)
    assert budget.remaining('helius', 101, 1000) == 1
    budget.admit_request('gecko', 24, 'rvol', 4)
    db.close()
    db = Database(tmp_path / 'budget.db')
    budget = Budget(db, lambda: clock[0])
    assert budget.remaining('helius', 101, 1000) == 1
    with pytest.raises(Deferred):
        budget.admit_request('gecko', 24)
    clock[0] += 61
    assert budget.remaining('helius', 101, 1000) == 101
    db.close()


def test_shared_request_spacing_and_reserved_lane():
    clock = [100.0]
    db = Database()
    budget = Budget(db, lambda: clock[0])
    budget.admit_request('gecko', 24, 'rvol', 4)
    clock[0] += 3
    with pytest.raises(Deferred):
        budget.admit_request('gecko', 24, 'rvol', 4)
    budget.admit_request('gecko', 24, 'candidate', 18)
    with pytest.raises(Deferred):
        budget.admit_request('gecko', 24, 'backfill', 2)
    db.close()


@pytest.mark.parametrize('program', list(RAW_LAYOUTS))
def test_official_raw_layout_and_discriminator(program):
    for name, layout in RAW_LAYOUTS[program]['instructions'].items():
        accounts = [MINT] * layout['account_count']
        accounts[layout['pool_index']] = POOL
        ix = {'programId': program, 'instructionName': name, 'decoded': None,
              'rawAccounts': accounts, 'rawData': encode58(bytes(layout['discriminator']) + b'\0' * 32)}
        assert pool_address(ix) == POOL
        ix['rawData'] = encode58(b'\xff' * 40)
        assert pool_address(ix) is None
        ix['programId'] = 'unknown'
        assert pool_address(ix) is None


def test_receipts_deduplicate_but_duplicates_still_cost_credits(tmp_path):
    async def run():
        db = Database(tmp_path / 'scanner.db')
        source = SolanaSource(config(), db)
        source.consume(message())
        source.consume(message())
        assert db.counts()['screening_candidates'] == 1
        assert db.counts()['active_candidates'] == 0
        assert source.health()['helius_credits_today'] == 2
        await source.close()
        db.close()
        db = Database(tmp_path / 'scanner.db')
        source = SolanaSource(config(), db)
        source.consume(message())
        assert db.counts()['screening_candidates'] == 1
        assert db.counts()['active_candidates'] == 0
        assert source.health()['helius_credits_today'] == 3
        await source.close()
        db.close()
    asyncio.run(run())


def test_failed_transaction_does_not_create_candidate():
    async def run():
        db = Database()
        source = SolanaSource(config(), db)
        event = message()
        event['params']['result']['value']['transaction']['status'] = 'error'
        source.consume(event)
        assert db.counts()['active_candidates'] == 0
        assert source.health()['helius_credits_today'] == 1
        await source.close()
        db.close()
    asyncio.run(run())


def test_cap_closes_subscription_before_reserve(monkeypatch):
    async def run():
        db = Database()
        source = SolanaSource(config(helius_api_key='test', helius_daily_credits=12,
                                     helius_monthly_credits=12, helius_credit_reserve=10), db)
        class Socket:
            received = 0
            closed = False
            async def __aenter__(self): return self
            async def __aexit__(self, *args): self.closed = True
            async def send(self, text):
                payload = json.loads(text)
                assert payload['method'] == 'parsedTransactionSubscribe'
                assert 'swap' not in payload['params'][0]['instructionNames']
            async def recv(self):
                self.received += 1
                return json.dumps({'id': 1, 'result': 1}) if self.received == 1 else json.dumps(message())
        socket = Socket()
        monkeypatch.setattr('app.providers.solana.websockets.connect', lambda *a, **kw: socket)
        await source.start()
        for _ in range(30):
            await asyncio.sleep(.001)
            if socket.closed:
                break
        assert socket.closed
        assert socket.received == 3
        assert source.health()['helius_credits_today'] == 2
        assert not source.health()['live']
        await source.close()
        db.close()
    asyncio.run(run())


def test_429_backoff_is_global_and_persisted(tmp_path):
    async def run():
        db = Database(tmp_path / 'test.db')
        source = SolanaSource(config(), db)
        await source.client.aclose()
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(429, headers={'Retry-After': '120'})
        source.client = httpx.AsyncClient(transport=httpx.MockTransport(respond), base_url='https://example.com')
        with pytest.raises(Deferred) as error:
            await source.get('/candles', {}, 'candidate')
        assert error.value.seconds == 120
        with pytest.raises(Deferred):
            await source.get('/pools', {}, 'backfill')
        assert len(calls) == 1
        await source.close()
        other = SolanaSource(config(), db)
        with pytest.raises(Deferred):
            await other.get('/candles', {}, 'candidate')
        await other.close()
        db.close()
    asyncio.run(run())


def test_exact_historical_bucket_and_missing_not_zero():
    async def run():
        db = Database()
        source = SolanaSource(config(), db)
        start = (now_ms() - 600000) // 60000 * 60000
        pair = {'pair_created_at': start + 41000, 'pair_address': POOL, 'token_address': MINT}
        async def get(path, params, lane, cache_seconds):
            assert params['before_timestamp'] == (start + 60000) // 1000
            assert params['token'] == MINT
            return {'data': {'attributes': {'ohlcv_list': [[start // 1000, 1, 2, 1, 2, 6000]]}}}
        source.get = get
        bar = await source.first_candle(pair, 1)
        assert bar.timestamp_ms == start and bar.volume_usd == 6000
        async def missing(*args, **kw):
            return {'data': {'attributes': {'ohlcv_list': [[start // 1000 + 60, 1, 2, 1, 2, 99999]]}}}
        source.get = missing
        with pytest.raises(FirstCandleUnavailable):
            await source.first_candle(pair, 1)
        await source.close()
        db.close()
    asyncio.run(run())


@pytest.mark.parametrize('row', [[1,1,2,1,2,float('nan')], [1,1,2,1,2,-1], [1,2,1,2,3,5], [1,1]])
def test_reject_corrupt_candles(row):
    with pytest.raises(ValueError):
        SolanaSource.decode({'data': {'attributes': {'ohlcv_list': [row]}}})


def test_native_qualification_and_expiry_without_false_failure():
    async def run():
        db = Database()
        scanner = Scanner(config(), db)
        db.add_discovered('solana', POOL, 'TEST')
        pair = db.get_pair_by_address('solana', POOL)
        start = (now_ms() - 120000) // 60000 * 60000
        db.set_metadata(pair['id'], {'pairAddress': POOL, 'dexId': 'pumpswap', 'baseToken': {'address': MINT}, 'quoteToken': {'address': POOL}, 'pairCreatedAt': start + 2000})
        async def candles(*args, **kw):
            from app.candles import Candle
            return Candle(start, 1, 1, 1, 1, 6000)
        scanner.browser.first_candle = candles
        await scanner._evaluate(pair['id'])
        assert db.get_pair(pair['id'])['status'] == 'QUALIFIED'
        assert db.get_pair(pair['id'])['qualification_trigger'] == '1m'
        db.add_discovered('solana', MINT, 'EXPIRE')
        other = db.get_pair_by_address('solana', MINT)
        with db.conn:
            db.conn.execute('UPDATE pairs SET first_seen_at=? WHERE id=?', (now_ms() - 7*3600000, other['id']))
        await scanner._evaluate(other['id'])
        assert db.get_pair(other['id'])['status'] == 'UNVERIFIED'
        await scanner.stop()
        db.close()
    asyncio.run(run())


def test_native_metadata_batches_unresolved_and_prioritizes_qualified():
    db = Database()
    db.add_discovered('solana', POOL, 'TEST')
    pair = db.get_pair_by_address('solana', POOL)
    assert not db.due_market()
    assert db.due_market(include_unresolved=True)[0]['id'] == pair['id']
    db.close()


def test_legacy_firehose_disabled_in_native_mode():
    with pytest.raises(ValueError, match='bypasses'):
        Settings(scanner_source='helius', streaming_enabled=True)


def test_rvol_resampling_requires_contiguous_minutes():
    from app.candles import Candle, current_rvol
    start = now_ms() // 3600000 * 3600000
    bars = [Candle(start + n * 60000, 1, 3, 1, 2, 10) for n in range(5)]
    result = SolanaSource.aggregate(bars, 5, start + 300000)
    assert len(result) == 1 and result[0].volume_usd == 50
    assert SolanaSource.aggregate(bars[:2] + bars[3:], 5, start + 300000) == []
    assert SolanaSource.aggregate(bars[1:], 5, start + 300000) == []
    partial = SolanaSource.aggregate(bars[:2], 5, start + 65000)
    assert partial[0].volume_usd == 20


def test_capacity_overflow_is_reported_and_not_silently_deduplicated():
    async def run():
        db = Database()
        source = SolanaSource(config(max_candidates=1, max_screening_candidates=1), db)
        assert source.accept(POOL, 'helius')
        assert not source.accept(MINT, 'helius')
        assert 'capacity' in source.health()['warnings']
        assert not db.conn.execute('SELECT 1 FROM discovery_receipts WHERE address=?', (MINT,)).fetchone()
        db.unverified(db.get_pair_by_address('solana', POOL)['id'])
        assert source.accept(MINT, 'helius')
        await source.close()
        db.close()
    asyncio.run(run())


def test_configure_upgrade_preserves_key_filters_and_budget(tmp_path, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location('configure', Path(__file__).resolve().parents[2] / 'deploy/configure.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path / '.env'
    key = 'test-private-key-1234567890'
    path.write_text(f'HELIUS_API_KEY={key}\nHELIUS_DAILY_CREDITS=15000\nONE_MIN_VOLUME_THRESHOLD=9999\nSCANNER_SOURCE=browser\nSTREAMING_ENABLED=true\n')
    module.configure(path, source='helius')
    result = path.read_text()
    assert 'HELIUS_DAILY_CREDITS=15000' in result
    assert 'ONE_MIN_VOLUME_THRESHOLD=9999' in result
    assert 'SCANNER_SOURCE=helius' in result
    assert 'STREAMING_ENABLED=false' in result
    assert key in result and key not in capsys.readouterr().out
    assert path.stat().st_mode & 0o777 == 0o600
