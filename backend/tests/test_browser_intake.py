"""Browser intake, durable identity, and independent downstream processing."""
import asyncio
from dataclasses import replace
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.config import Settings
from app.db import Database, now_ms
from app.dexscreener import FirstCandleUnavailable, PublicApi
from app.main import create_app
from app.providers.solana import SolanaSource
from app.scanner import Scanner

POOL = '4qD3tDKcTSDze4BBBw24qHbi8LXaLMMzZiBkb4xx7tWT'
SOL = 'So11111111111111111111111111111111111111112'
MINT = 'B'*32


def market(address=POOL, volume=1):
    return {'chainId':'solana', 'pairAddress':address, 'dexId':'pumpswap',
            'baseToken':{'address':MINT,'symbol':'TEST'}, 'quoteToken':{'address':SOL},
            'pairCreatedAt': now_ms()-120000, 'volume':{'m5':volume,'h1':volume,'h24':volume}, 'liquidity': {'usd': 25_000}}


def seed(db, address=POOL):
    db.add_discovered('solana',address,'TEST','SCREENING')
    pid=db.get_pair_by_address('solana',address)['id']
    db.set_metadata(pid,market(address))
    db.set_market(pid,market(address),60)
    return pid


def test_two_views_resolve_one_canonical_candidate_without_volume_gate(tmp_path):
    async def run():
        db=Database(tmp_path/'intake.db'); scanner=Scanner(replace(Settings(), qualified_refresh=10),db)
        try:
            assert db.observe('5m',POOL.lower(),'TEST',100)
            assert db.observe('1h',POOL.lower(),'TEST',100)
            first=db.due_observations()[0]['first_seen_at']
            sighting, = db.pending_screener_sightings(30_000)
            assert sighting['symbol'] == 'TEST' and sighting['first_seen_at'] == first
            assert sighting['intake_pending'] and not db.qualified()
            async def pairs(chain,addresses):
                assert chain=='solana' and addresses==[POOL.lower()]
                return [market()]
            scanner.api.pairs=pairs
            await scanner.resolve_observations()
            assert db.pending_screener_sightings(30_000) == []
            row=db.get_pair_by_address('solana',POOL)
            assert row['first_seen_at']==first and row['pair_address']==POOL
            assert db.qualified(compact=True)[0]['candle_verification'] == 'pending'
            assert db.qualified(compact=True)[0]['admitted_at'] == row['admitted_at']
            assert row['next_market_refresh_at'] - db.qualified()[0]['market_updated_at'] == 10000
            assert db.counts()['screening_candidates']==1
            assert db.discovery_diagnostics()['views']=={'5m':1,'1h':1}
            db.screen_candidates(scanner.settings)
            assert db.get_pair(row['id'])['status']=='WATCHING_1M'
            assert not db.due_observations()
            # Falling rolling volume cannot remove admitted candidates.
            db.set_market(row['id'],{'volume':{'h24':0},'liquidity':{'usd':25_000}},60)
            db.screen_candidates(scanner.settings)
            assert db.get_pair(row['id'])['status']=='WATCHING_1M'
        finally:
            await scanner.stop(); db.close()
    asyncio.run(run())


@pytest.mark.parametrize('result, expected, trigger', [
    ([0, 10000], 'verified', '5m'),
    ([None, 0, 100000], 'verified', '1h'),
    ([0, 0, 0], 'below_thresholds', None),
    ([0, None, 0], 'unavailable', None),
])
def test_admitted_pool_stays_pinned_and_visible_through_candle_outcomes(tmp_path, result, expected, trigger):
    async def run():
        path = tmp_path / 'verification.db'
        db = Database(path)
        scanner = Scanner(Settings(), db)
        db.observe('combined', 'solana/' + POOL, 'TEST', 100)

        async def pairs(*args):
            return [market()]

        scanner.api.pairs = pairs
        await scanner.resolve_observations()
        pending = db.qualified(compact=True)[0]
        assert pending['candle_verification'] == 'pending'
        pin = db.set_pinned(pending['id'], True)
        db.screen_candidates(scanner.settings)
        results = iter(result)

        async def candle(pair, resolution):
            volume = next(results)
            if volume is None:
                raise FirstCandleUnavailable('missing exact candle')
            return Candle(now_ms() - 7_200_000, 1, 1, 1, 1, volume)

        scanner.candles.first_candle = candle
        for _ in result:
            await scanner._evaluate(pending['id'])
        await scanner.stop()
        db.close()

        db = Database(path)
        saved = db.qualified(compact=True)[0]
        assert saved['pinned_at'] == pin['pinned_at']
        assert saved['admitted_at'] == pending['admitted_at']
        assert saved['candle_verification'] == expected
        assert saved['qualification_trigger'] == trigger
        assert db.delete_qualified(saved['id'])
        assert db.is_ignored('solana', POOL)
        db.close()

    asyncio.run(run())


def test_delete_pending_pool_during_candle_fetch():
    async def run():
        db = Database()
        scanner = Scanner(Settings(), db)
        db.observe('combined', 'solana/' + POOL, 'TEST', 100)
        pid = db.resolve_observation(db.due_observations()[0], market())
        db.screen_candidates(scanner.settings)

        async def candle(pair, resolution):
            assert db.delete_qualified(pid)
            return Candle(now_ms() - 120000, 1, 1, 1, 1, 6000)

        scanner.candles.first_candle = candle
        await scanner._evaluate(pid)
        assert db.qualified() == []
        assert db.is_ignored('solana', POOL)
        assert not db.conn.execute('SELECT 1 FROM candidate_candles').fetchall()
        await scanner.stop()
        db.close()

    asyncio.run(run())


def test_pending_admission_uses_normal_screener_api(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), database_path=tmp_path / 'pending-api.db')
    db = Database(config.database_path)
    db.observe('combined', 'solana/' + POOL, 'TEST', 100)
    db.resolve_observation(db.due_observations()[0], market())
    db.close()
    with TestClient(create_app(config)) as client:
        snapshot = client.get('/api/snapshot').json()
        pending, = snapshot['qualified']
        assert pending['candle_verification'] == 'pending'
        assert pending['liquidity_usd'] == 25_000
        assert snapshot['health']['screener_count'] == 1
        assert snapshot['health']['qualified_count'] == 0
        endpoint = f"/api/qualified/{pending['id']}"
        assert client.patch(endpoint, json={'pinned': True}).json()['pinned_at']
        assert client.delete(endpoint).json() == {'deleted': True}
        assert client.get('/api/snapshot').json()['qualified'] == []


def test_snapshot_exposes_filtered_sightings_before_first_quote(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    config = replace(Settings(), scanner_source='browser', database_path=tmp_path / 'sightings.db')
    db = Database(config.database_path)
    db.observe('5m', 'solana/' + POOL, 'FRESH', 100)
    db.observe('trending_24h', 'solana/' + 'A' * 32, 'TRENDING ONLY', 100)
    db.observe('1h', 'solana/' + 'C' * 32, 'OLD SIGHTING', 100, seen_at=now_ms() - 60_000)
    db.close()
    with TestClient(create_app(config)) as client:
        snapshot = client.get('/api/snapshot').json()
        assert snapshot['qualified'] == []
        sighting, = snapshot['pending_sightings']
        assert sighting['symbol'] == 'FRESH' and sighting['intake_pending']
        assert 'market_updated_at' not in sighting and 'token_address' not in sighting


def test_intake_transaction_retries_after_database_failure(monkeypatch):
    db=Database(); db.observe('5m',POOL.lower(),'TEST',100)
    observation=db.due_observations()[0]
    original=db.set_market
    def fail(*args): raise sqlite3.OperationalError('temporary write failure')
    monkeypatch.setattr(db,'set_market',fail)
    with pytest.raises(sqlite3.OperationalError): db.resolve_observation(observation,market())
    assert db.get_pair_by_address('solana',POOL) is None
    assert len(db.due_observations())==1
    monkeypatch.setattr(db,'set_market',original)
    pid=db.resolve_observation(observation,market())
    assert db.get_pair(pid)['first_seen_at']==observation['first_seen_at']
    assert db.counts()['screening_candidates']==1
    db.close()


def test_exact_identity_and_exact_deletions_do_not_merge_case_variants(tmp_path):
    db=Database(tmp_path/'case.db')
    first,second='A'*32,'a'*32
    seed(db,first); seed(db,second)
    pid=db.get_pair_by_address('solana',first)['id']
    db.qualify(pid,'1m',6000); db.delete_qualified(pid); db.close()
    db=Database(tmp_path/'case.db')
    assert not db.add_discovered('solana',first,'TEST')
    assert db.get_pair_by_address('solana',second)
    assert not db.is_ignored('solana',second)
    db.close()


def test_legacy_migration_preserves_evidence_and_ignored_aliases(tmp_path):
    path=tmp_path/'legacy.db'; db=Database(path)
    pid=seed(db); db.qualify(pid,'5m',12000); db.record_candle(pid,'5m',300000,12000,True)
    with db.conn:
        db.conn.execute('UPDATE pairs SET discovery_key=lower(pair_address)')
        db.conn.execute('INSERT INTO ignored_pairs VALUES (?,?,?,0)',('solana',('Z'*32).lower(),now_ms()))
        db.conn.execute('DROP INDEX idx_pairs_unresolved')
        db.conn.execute('ALTER TABLE pairs DROP COLUMN identity_verified')
        db.conn.execute('ALTER TABLE ignored_pairs DROP COLUMN legacy_casefold')
    db.close()
    db=Database(path)
    assert Path(str(path)+'.pre-browser.bak').exists()
    row=db.get_pair_by_address('solana',POOL)
    assert row['id']==pid and row['qualification_volume']==12000 and row['discovery_key']==POOL
    assert db.conn.execute('SELECT volume_usd FROM candidate_candles WHERE pair_id=?',(pid,)).fetchone()[0]==12000
    assert db.is_ignored('solana','Z'*32)
    assert db.is_ignored('solana','z'*32)
    assert db.discovery_diagnostics()['legacy_ignored_count']==1
    backup=sqlite3.connect(str(path)+'.pre-browser.bak')
    assert backup.execute('SELECT qualification_volume FROM pairs WHERE id=?',(pid,)).fetchone()[0]==12000
    backup.close(); db.close()


def test_metadata_refresh_preserves_creation_time_and_identity():
    db=Database(); pid=seed(db); created=db.get_pair(pid)['pair_created_at']
    db.set_metadata(pid,{**market(),'pairCreatedAt':created+60000})
    assert db.get_pair(pid)['pair_created_at']==created
    assert 'anchor retained' in db.get_pair(pid)['last_error']
    with pytest.raises(ValueError,match='identity'):
        db.set_metadata(pid,market('A'*32))
    db.close()


def test_browser_capacity_parks_candidates_without_a_hidden_quote_policy():
    db=Database(); first=seed(db); second=seed(db,'A'*32)
    settings=replace(Settings(),max_candidates=1)
    db.screen_candidates(settings)
    assert db.counts()['active_candidates']==1 and db.counts()['screening_candidates']==1
    assert db.get_pair(first) and db.get_pair(second)
    db.screen_candidates(replace(settings,discovery_quote_mints=('unsupported',)))
    assert db.counts()['screening_candidates']==1
    assert db.counts()['active_candidates']==1
    assert db.discovery_diagnostics()['quote_rejection_count']==0
    db.close()


def test_pending_metadata_backoff_restart_and_expiry_are_durable(tmp_path):
    path=tmp_path/'pending.db'; db=Database(path)
    db.observe('5m',POOL.lower(),'TEST',1)
    db.retry_observation('5m',POOL.lower(),'not indexed')
    assert not db.observe('5m',POOL.lower(),'TEST',1)
    assert not db.observe('5m','A'*32,'TEST',1)
    assert db.discovery_diagnostics()['overflow_count']==1
    db.close(); db=Database(path)
    assert not db.due_observations()
    with db.conn: db.conn.execute('UPDATE discovery_observations SET first_seen_at=?',(now_ms()-7*3600000,))
    assert not db.due_observations()
    assert db.discovery_diagnostics()['observations']['expired']==1
    db.close()


def test_ignored_candidate_cannot_reenter_via_another_view(tmp_path):
    path=tmp_path/'ignored.db'; db=Database(path)
    pid=seed(db); db.qualify(pid,'1m',6000); db.clear_qualified(); db.close()
    db=Database(path); db.observe('1h',POOL.lower(),'TEST',100)
    assert db.resolve_observation(db.due_observations()[0],market()) is None
    assert not db.get_pair_by_address('solana',POOL)
    assert db.discovery_diagnostics()['observations']['ignored']==1
    db.close()


def test_browser_shutdown_does_not_stop_qualification_or_market():
    async def run():
        db=Database(); scanner=Scanner(Settings(),db); pid=seed(db)
        assert not scanner.browser.is_connected()
        assert not isinstance(scanner.candles,SolanaSource)
        async def candle(pair,resolution): return Candle(now_ms()-180000,1,1,1,1,6000)
        scanner.candles.first_candle=candle
        task=asyncio.create_task(scanner.candidate_loop())
        scanner.tasks.append(task)
        try:
            for _ in range(30):
                if db.get_pair(pid)['status']=='QUALIFIED': break
                await asyncio.sleep(.01)
            assert db.get_pair(pid)['status']=='QUALIFIED'
            async def pairs(chain,addresses): return [{**market(),'priceUsd':'2'}]
            scanner.api.pairs=pairs
            scanner.tasks.append(asyncio.create_task(scanner.market_loop()))
            for _ in range(60):
                if scanner.last_market_success and scanner.last_chart_success: break
                await asyncio.sleep(.01)
            assert db.qualified()[0]['price_usd']==2
            assert db.due_rvol() == []
            assert scanner.last_market_success and scanner.last_chart_success
        finally:
            await scanner.stop(); db.close()
    asyncio.run(run())


@pytest.mark.parametrize('stage,volume',[('1m',5000),('5m',10000),('1h',100000)])
def test_each_exact_candle_can_qualify_after_page_disappears(stage,volume):
    async def run():
        db=Database(); scanner=Scanner(Settings(),db); pid=seed(db)
        db.set_candidate_state(pid,'WATCHING_'+stage.upper(),stage,0)
        async def candle(pair,resolution): return Candle(now_ms(),1,1,1,1,volume)
        scanner.candles.first_candle=candle
        try:
            await scanner._evaluate(pid)
            assert db.get_pair(pid)['qualification_trigger']==stage
            assert db.get_pair(pid)['qualification_volume']==volume
        finally: await scanner.stop(); db.close()
    asyncio.run(run())


@pytest.mark.parametrize('suffix', ['&minLiq=30000', '&chainIds=solana&chainIds=base', '&maxAge=2'])
def test_rejects_extra_or_duplicate_discovery_filters(suffix):
    with pytest.raises(ValueError):
        replace(Settings(), discovery_url=Settings().discovery_url + suffix)


def test_single_discovery_page_matches_requested_filters():
    settings = Settings()
    assert set(settings.discovery_views) == {'5m', '1h'}
    assert settings.validate_discovery_url('5m', settings.discovery_views['5m'])['minimum_volumes'] == {'5m': 10000}
    assert settings.validate_discovery_url('1h', settings.discovery_views['1h'])['minimum_volumes'] == {'1h': 100000}
    filters = settings.validate_discovery_url('combined', settings.discovery_url)
    assert filters['minimum_volumes'] == {'5m': 10000, '1h': 100000}
    assert filters['max_age_ms'] == 90*60000
    assert filters['minimum_liquidity'] == 5000
    assert 'minLiq=5000' in settings.discovery_url


def test_upstream_selection_replaces_saved_chains_and_preserves_other_filters():
    settings = Settings()
    original = settings.validate_discovery_url('combined', settings.discovery_url)
    url = settings.discovery_url_for(['solana', 'base', 'solana'])
    selected = settings.validate_discovery_url('combined', url)
    assert selected == {**original, 'chains': ['base', 'solana']}
    assert settings.discovery_url_for([]) is None
    legacy = settings.discovery_url.split('&chainIds=')[0]
    assert settings.validate_discovery_url('combined', legacy)['chains'] is None


@pytest.mark.parametrize('chains', ['', 'solana,', '../solana', 'solana/base', 'solana,Base'])
def test_rejects_unsafe_or_empty_upstream_chain_filter(chains):
    url = Settings().discovery_url.split('&chainIds=')[0] + '&chainIds=' + chains
    with pytest.raises(ValueError):
        replace(Settings(), discovery_url=url)


@pytest.mark.parametrize('volume', ['0', '-1', 'nan', 'inf', ''])
def test_rejects_invalid_combined_volume_filter(volume):
    url = Settings().discovery_url.replace('min5MVol=10000', 'min5MVol=' + volume)
    with pytest.raises(ValueError):
        replace(Settings(), discovery_url=url)
