import asyncio
import base64
from dataclasses import replace
import hashlib

import pytest
from fastapi.testclient import TestClient

from app.audit_indicators import HOUR_MS, colored_indicators, summarize_audit
from app.audit_valuation import add_usd_valuation, dexscreener_quote
from app.config import Settings
from app.db import Database, now_ms
from app.liquidity_audit import AuditRpcError, LiquidityAudits, MAX_ATTEMPTS
from app.main import create_app
from app.pumpswap_audit import (
    GLOBAL_DISCRIMINATOR, POOL_DISCRIMINATOR, PUMP, PUMPSWAP, SYSTEM, TOKEN, TOKEN_2022,
    PumpSwapAudit, creator_withdrawal, encode58, on_curve, pda, pubkey,
)
from app.scanner import Events, Scanner

POOL = 'Ho1aSG6WGH1FfXdEHrK2f4Ggt1Hoxo9s5jcLMDqeyeBz'
OTHER = 'GseMAnNDvntR5uFePZ51yZBXzNSn7GdFPkfHwfr6d77J'


def add(db, address, chain='solana'):
    assert db.add_discovered(chain, address, 'TEST')
    return db.get_pair_by_address(chain, address)['id']


def test_initial_job_is_durable_and_removed_with_the_pool(tmp_path):
    path = tmp_path / 'audit.db'
    db = Database(path)
    old = add(db, POOL)
    with db.transaction():
        db.conn.execute("UPDATE pairs SET status='QUALIFIED' WHERE id=?", (old,))
        db.conn.execute('DROP TABLE liquidity_audits')
    db.close()

    db = Database(path)
    assert db.liquidity_audit(old)['status'] == 'no_snapshot'
    assert not db.qualify(old, '5m', 20_000)
    other_chain = add(db, OTHER, 'ethereum')
    assert db.qualify(other_chain, '5m', 20_000)
    candidate = add(db, OTHER)
    assert db.claim_liquidity_audit() is None
    assert db.qualify(candidate, '5m', 20_000)
    assert not db.qualify(candidate, '1h', 200_000)
    first = db.claim_liquidity_audit()
    assert first['pair_id'] == candidate and first['attempt_count'] == 1
    assert db.claim_liquidity_audit() is None
    db.close()

    db = Database(path)
    db.recover_liquidity_audits()
    resumed = db.claim_liquidity_audit()
    assert resumed['pair_id'] == candidate and resumed['revision'] > first['revision']
    assert not db.save_liquidity_audit(first, 'complete')
    db.set_pinned(candidate, True)
    assert db.clear_qualified('pinned') == [OTHER]
    assert db.liquidity_audit(candidate) is None
    assert not db.save_liquidity_audit(resumed, 'complete')
    assert db.claim_liquidity_audit() is None
    db.close()


def test_report_api_reads_the_snapshot_without_claiming_a_job(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'audit.db', helius_api_key='')
    with TestClient(create_app(config)) as client:
        def seed():
            db = client.app.state.db
            pool = add(db, POOL)
            db.qualify(pool, '5m', 20_000)
            return pool

        pair_id = client.portal.call(seed)
        endpoint = f'/api/qualified/{pair_id}/liquidity-audit'
        assert client.get(endpoint).json() == {'status': 'pending', 'reason': 'rpc_key_missing'}
        assert client.get('/api/snapshot').json()['qualified'][0]['liquidity_audit_revision'] == 1
        assert client.get('/health').json()['liquidity_audits']['queue_depth'] == 1
        assert client.post(endpoint).status_code in (404, 405)
        assert client.delete(f'/api/qualified/{pair_id}').json() == {'deleted': True}
        assert client.get(endpoint).status_code == 404


def test_transient_failures_retry_the_same_job_until_terminal():
    class Unavailable:
        async def call(self, method, params):
            raise AuditRpcError('rpc_rate_limit')

    async def scenario():
        db = Database()
        pool = add(db, POOL)
        db.qualify(pool, '5m', 20_000)
        events = Events()
        updates = events.subscribe()
        service = LiquidityAudits(replace(Settings(), helius_api_key=''), db, events)
        service.rpc = Unavailable()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            job = db.claim_liquidity_audit()
            assert job['pair_id'] == pool and job['attempt_count'] == attempt
            await service.audit(job)
            expected = 'pending' if attempt < MAX_ATTEMPTS else 'error'
            assert db.liquidity_audit(pool) == {'status': expected, 'reason': 'rpc_rate_limit'}
            assert updates.get_nowait() == 'qualified_audit_updated'
            assert db.claim_liquidity_audit() is None
            with db.transaction():
                db.conn.execute('UPDATE liquidity_audits SET next_attempt_at=0')
        assert db.claim_liquidity_audit() is None
        db.close()

    asyncio.run(scenario())


def key(label):
    return hashlib.sha256(label.encode()).digest()


def raw_account(data, program=PUMPSWAP):
    return {'owner': program, 'executable': False,
            'data': [base64.b64encode(data).decode(), 'base64']}


def token_account(program, kind, **info):
    return {'owner': program, 'executable': False, 'data': {'parsed': {'type': kind, 'info': info}}}


class PoolRpc:
    def __init__(self, supply, balance, *, legacy=False, paused=False, multisig=False, migrated=False):
        base, quote, base_vault, quote_vault = (key(label) for label in ('base', 'quote', 'bv', 'qv'))
        self.base, self.quote = encode58(base), encode58(quote)
        creator = next(key(str(i)) for i in range(100) if on_curve(key(str(i))))
        if migrated:
            creator = pubkey(pda(PUMP, b'pool-authority', base))
        index = bytes(2)
        self.pool = pda(PUMPSWAP, b'pool', index, creator, base, quote)
        lp = pubkey(pda(PUMPSWAP, b'pool_lp_mint', pubkey(self.pool)))
        prefix = POOL_DISCRIMINATOR + b'\0' + index + b''.join((creator, base, quote, lp, base_vault, quote_vault))
        fees = b'' if legacy else bytes(60) + (300).to_bytes(8, 'little') + (200).to_bytes(8, 'little')
        self.pool_account = raw_account(prefix + (1000).to_bytes(8, 'little') + fees)
        self.holder = encode58(key('holder'))
        self.holder_account = token_account(TOKEN_2022, 'account', mint=encode58(lp), owner=encode58(creator),
                                            tokenAmount={'amount': str(balance)}, state='initialized')
        self.accounts = [
            self.pool_account, raw_account(GLOBAL_DISCRIMINATOR + bytes(48) + bytes([4 if paused else 0])),
            token_account(TOKEN, 'mint', isInitialized=True, decimals=2),
            token_account(TOKEN, 'mint', isInitialized=True, decimals=3),
            token_account(TOKEN_2022, 'mint', isInitialized=True, mintAuthority=self.pool, supply=str(supply)),
            token_account(TOKEN, 'account', mint=encode58(base), owner=self.pool, state='initialized',
                          tokenAmount={'amount': '2000'}),
            token_account(TOKEN, 'account', mint=encode58(quote), owner=self.pool, state='initialized',
                          tokenAmount={'amount': '2500' if legacy else '3000'}),
            self.holder_account, {'owner': TOKEN_2022 if multisig else SYSTEM, 'executable': False},
        ]
        self.methods = []

    async def call(self, method, params):
        self.methods.append(method)
        if method == 'getAccountInfo':
            value = self.pool_account
        elif method == 'getProgramAccountsV2':
            value = {'accounts': [{'pubkey': self.holder, 'account': self.holder_account}], 'paginationKey': None}
        else:
            value = self.accounts[:len(params[0])]
        return {'context': {'slot': 100 + len(self.methods)}, 'value': value}


@pytest.mark.parametrize('legacy', [True, False])
def test_withdrawal_uses_protocol_supply_and_excludes_accrued_quote_fees(legacy):
    rpc = PoolRpc(125, 125, legacy=legacy)
    status, reason, report = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    assert (status, reason) == ('complete', 'outstanding_redeemable_lp')
    assert report['classification'] == 'partially_withdrawable'
    assert report['withdrawable_pct'] == report['creator_control_pct'] == 12.5
    assert report['withdrawable_base_raw'] == '250'
    assert report['withdrawable_quote_raw'] == '312'
    assert (report['first_slot'], report['last_slot']) == (101, 104)


@pytest.mark.parametrize('supply,balance,expected', [(200, 125, 'incomplete_lp_scan'), (125, 125, 'unverified_lp_control')])
def test_missing_balances_and_multisig_never_produce_a_green_verdict(supply, balance, expected):
    rpc = PoolRpc(supply, balance, multisig=(supply == balance))
    status, reason, report = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    assert (status, reason) == ('unknown', expected)
    assert report['withdrawable_pct'] is None
    assert report['withdrawable_lower_bound_pct'] == (12.5 if supply != balance else None)
    assert 'classification' not in report


def test_zero_supply_establishes_coverage_without_a_holder_scan():
    rpc = PoolRpc(0, 0, migrated=True)
    status, reason, report = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    assert (status, reason) == ('complete', 'zero_outstanding_lp')
    assert report['classification'] == 'protected_from_lp_withdrawal'
    assert report['withdrawable_pct'] == 0 and report['coverage_complete']
    assert report['creator_control_pct'] is None
    assert report['evidence']['canonical_migration_pool']
    assert rpc.methods == ['getAccountInfo', 'getMultipleAccounts']


def test_withdrawal_pause_and_other_programs_have_explicit_states():
    rpc = PoolRpc(125, 125, paused=True)
    status, reason, report = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    assert (status, reason) == ('unknown', 'withdrawals_paused')
    assert 'classification' not in report
    rpc = PoolRpc(0, 0)
    rpc.pool_account['owner'] = PUMP
    status, reason, report = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    assert (status, reason) == ('unsupported', 'unsupported_program')
    assert report['program'] == PUMP
    assert rpc.methods == ['getAccountInfo']


def test_worker_completes_once_without_the_report_being_opened():
    class WorkerRpc(PoolRpc):
        def remaining_credits(self):
            return 100

        async def close(self):
            pass

    async def scenario():
        rpc = WorkerRpc(0, 0, migrated=True)
        db = Database()
        events = Events()
        updates = events.subscribe()
        service = LiquidityAudits(replace(Settings(), helius_api_key=''), db, events)
        service.rpc = rpc
        pair_id = add(db, rpc.pool)
        db.qualify(pair_id, '5m', 20_000)
        service.start()
        try:
            for _ in range(2):
                assert await asyncio.wait_for(updates.get(), 2) == 'qualified_audit_updated'
            assert db.claim_liquidity_audit() is None
            assert service.report(pair_id)['status'] == 'complete'
            assert rpc.methods == ['getAccountInfo', 'getMultipleAccounts']
        finally:
            await service.stop()
            db.close()

    asyncio.run(scenario())


def test_indicator_summary_groups_wallets_and_recolors_saved_snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    path = tmp_path / 'indicators.db'
    result = {
        'coverage_complete': True, 'observed_at': 1000,
        'withdrawable_pct': 80, 'creator_control_pct': 70, 'withdrawable_quote_raw': '8000000000',
        'evidence': {
            'mint_lp_supply_raw': '80', 'protocol_lp_supply_raw': '100',
            'quote_mint': 'So11111111111111111111111111111111111111112',
            'quote_reserve_raw': '10000000000', 'pool_creator': 'creator',
            'holders': [
                {'owner': owner, 'balance_raw': balance, 'verified_redeemable': True}
                for owner, balance in [('creator', '60'), ('creator', '10'), ('other', '10')]
            ],
        },
    }
    db = Database(path)
    pair_id = add(db, POOL)
    db.qualify(pair_id, '5m', 20_000)
    job = db.claim_liquidity_audit()
    assert db.save_liquidity_audit(job, 'complete', result=result)
    with db.transaction():
        db.conn.execute('ALTER TABLE liquidity_audits DROP COLUMN indicators_json')
    db.close()

    config = replace(Settings(), database_path=path, helius_api_key='', audit_withdrawable_thresholds=(80, 90))
    with TestClient(create_app(config)) as client:
        row = client.get('/api/snapshot').json()['qualified'][0]
        indicators = row['liquidity_audit_indicators']
        assert row['liquidity_audit_revision'] == job['revision'] + 1
        assert indicators['withdrawable'] == {'pct': 80, 'sol_raw': '8000000000', 'color': 'green'}
        assert indicators['creator'] == {'pct': 70, 'sol_raw': '7000000000', 'color': 'red'}
        assert indicators['largest_owner'] == {'pct': 87.5, 'pool_pct': 70, 'color': 'red'}
        assert indicators['next_unlock'] == {'kind': 'none', 'color': 'green'}
        assert 'indicators_json' not in row
        assert client.get(f'/api/qualified/{pair_id}/liquidity-audit').json()['evidence'] == result['evidence']


@pytest.mark.parametrize('hours,color', [(23, 'red'), (24, 'yellow'), (168, 'yellow'), (169, 'green')])
def test_indicator_color_boundaries_and_incomplete_evidence(hours, color):
    result = {
        'coverage_complete': True, 'observed_at': 1000,
        'withdrawable_pct': 10, 'creator_control_pct': 20,
        'next_unlock': {'at': 1000 + hours * HOUR_MS, 'pct': 5, 'verified': True},
    }
    settings = Settings()
    indicators = colored_indicators(summarize_audit('complete', result), settings)
    assert indicators['withdrawable']['color'] == 'green'
    assert indicators['creator']['color'] == 'yellow'
    assert indicators['next_unlock']['color'] == color
    assert colored_indicators(summarize_audit('unknown', result), settings) is None
    assert summarize_audit('complete', {**result, 'coverage_complete': False}) is None
    unverified = summarize_audit('complete', {**result, 'next_unlock': {'verified': False}})
    assert 'next_unlock' not in unverified


@pytest.mark.parametrize('supply,lower_bound', [(125, False), (250, True)])
def test_creator_withdrawal_uses_protocol_supply_for_exact_and_partial_cases(supply, lower_bound):
    rpc = PoolRpc(supply, 125)
    _, reason, result = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    assert creator_withdrawal(result, reason) == {
        'status': 'yes', 'pct': 12.5, 'lower_bound': lower_bound,
        'base_raw': '250', 'quote_raw': '312', 'basis': 'direct_pool_creator',
    }


def test_creator_permission_distinguishes_direct_zero_and_unresolved_custody():
    for rpc, expected_status, basis in [
        (PoolRpc(0, 0, migrated=True), 'no', 'zero_outstanding_lp'),
        (PoolRpc(125, 125, paused=True), 'no', 'withdrawals_paused'),
        (PoolRpc(125, 125, multisig=True), 'unknown', None),
    ]:
        _, reason, result = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
        permission = creator_withdrawal(result, reason)
        assert permission['status'] == expected_status
        assert permission.get('basis') == basis
        assert permission.get('pct') == (0 if expected_status == 'no' else None)

    rpc = PoolRpc(125, 125)
    owner = next(encode58(key(f'other-{i}')) for i in range(100) if on_curve(key(f'other-{i}')))
    rpc.holder_account['data']['parsed']['info']['owner'] = owner
    _, reason, result = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    assert creator_withdrawal(result, reason)['basis'] == 'direct_pool_creator'
    assert creator_withdrawal(result, reason)['status'] == 'no'


def reversed_market(rpc):
    return {
        'chainId': 'solana', 'pairAddress': rpc.pool,
        'baseToken': {'address': rpc.quote}, 'quoteToken': {'address': rpc.base},
        'priceUsd': '10', 'priceNative': '4',
        'liquidity': {'usd': 99999},
    }


def test_audit_values_actual_reserves_using_closest_matching_quote():
    rpc = PoolRpc(250, 125)
    _, reason, result = asyncio.run(PumpSwapAudit(rpc).run(rpc.pool))
    result['creator_withdrawal'] = creator_withdrawal(result, reason)
    market = reversed_market(rpc)
    observed = result['observed_at']
    stale = dexscreener_quote(market, observed - 60_001)
    wrong_pool = dexscreener_quote({**market, 'pairAddress': OTHER}, observed)
    wrong_mint = dexscreener_quote({**market, 'quoteToken': {'address': OTHER}}, observed)
    assert not add_usd_valuation(result, [stale, wrong_pool, wrong_mint])
    assert 'withdrawable_usd' not in result
    older = dexscreener_quote({**market, 'priceUsd': '20'}, observed - 1000)
    closest = dexscreener_quote(market, observed + 100)
    assert add_usd_valuation(result, [older, closest])
    assert result['withdrawable_usd'] == result['creator_withdrawal']['usd'] == pytest.approx(9.37)
    assert result['valuation'] == {'source': 'DexScreener', 'quoted_at': observed + 100,
                                   'base_usd_per_token': '2.5', 'quote_usd_per_token': '10'}
    assert result['withdrawable_pct'] is None


@pytest.mark.parametrize('cached,quote_fails', [(True, False), (False, False), (False, True)])
def test_worker_saves_dexscreener_value_and_preserves_result_when_price_unavailable(cached, quote_fails):
    async def scenario():
        db = Database()
        rpc = PoolRpc(125, 125)
        pair_id = add(db, rpc.pool)
        db.qualify(pair_id, '5m', 20_000)
        market = reversed_market(rpc)
        if cached:
            db.set_market(pair_id, market, 60)
        requests = []

        async def lookup(address):
            requests.append(address)
            if quote_fails:
                raise RuntimeError('DexScreener cooldown')
            return dexscreener_quote(market, now_ms())

        audits = LiquidityAudits(replace(Settings(), helius_api_key=''), db, Events(), lookup)
        audits.rpc = rpc
        try:
            await audits.audit(db.claim_liquidity_audit())
            saved = audits.report(pair_id)
            assert saved['status'] == 'complete'
            assert saved['creator_withdrawal']['status'] == 'yes'
            assert requests == ([] if cached else [rpc.pool])
            if quote_fails:
                assert 'valuation' not in saved and 'withdrawable_usd' not in saved
            else:
                assert saved['withdrawable_usd'] == saved['creator_withdrawal']['usd'] == pytest.approx(9.37)
                indicators = summarize_audit('complete', saved)
                assert indicators['withdrawable']['usd'] == indicators['creator']['usd'] == pytest.approx(9.37)
        finally:
            db.close()

    asyncio.run(scenario())
