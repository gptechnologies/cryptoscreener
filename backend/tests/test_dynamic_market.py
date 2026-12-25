import asyncio

import pytest

from app.config import Settings
from app.db import Database, STAGING_GRACE_MS, WATCHLIST_VOLUME_USD, STAGING_AGE_MS, TRENDING_MAX_AGE_MS
from app.dexscreener import remaining_cache_seconds
from app.market_scheduler import due_batches, refresh_intervals
from app.scanner import Scanner
from app.pair_timeline import pair_timeline

NOW = 1_800_000_000_000
ADDRESS = 'A' * 32


def market(created, liquidity=20_000, address=ADDRESS, volume=999_999):
    return {'chainId': 'solana', 'pairAddress': address, 'pairCreatedAt': created, 'dexId': 'pumpswap',
            'baseToken': {'address': 'B' * 32, 'symbol': 'TEST'}, 'quoteToken': {'address': 'C' * 32},
            'liquidity': {'usd': liquidity}, 'priceUsd': '1', 'priceNative': '0.01', 'fdv': 120_000,
            'volume': {'m5': 1_000_000, 'h1': 2_000_000, 'h6': 3_000_000, 'h24': volume},
            'txns': {'m5': {'buys': 6, 'sells': 4}, 'h24': {'buys': 60, 'sells': 40}}}


def admit(db, quote):
    db.observe('1h', 'solana/' + quote['pairAddress'], 'TEST', 100)
    return db.resolve_observation(db.due_observations()[0], quote)


def test_inactive_history_does_not_expand_market_or_staging_scans():
    db = Database()
    try:
        db.set_watched_chains(['solana'])
        pair_id = admit(db, market(1_000_000))
        with db.transaction():
            db.conn.executemany("""INSERT INTO pairs
                (id, chain, discovery_key, pair_address, dexscreener_url, first_seen_at,
                 next_check_at, created_at, updated_at, status)
                VALUES (?, 'solana', ?, ?, '', 1, 1, 1, 1, 'UNVERIFIED')""",
                ((i, str(i), str(i)) for i in range(10, 10010)))
        # Abort a full history scan regardless of the machine's clock speed.
        db.conn.set_progress_handler(lambda: 1, 10000)
        assert [row['id'] for row in db.screener_market_rows()] == [pair_id]
        assert db.due_market(include_unresolved=True, lane='candidate') == []
        assert [row['id'] for row in db.expired_staging_rows()] == [pair_id]
        assert [row['id'] for row in db.qualified(compact=True)] == [pair_id]
    finally:
        db.close()


@pytest.mark.parametrize('liquidity', [5_000, 19_999])
def test_24h_volume_promotes_at_liquidity_threshold(monkeypatch, liquidity):
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    db = Database()
    try:
        quote = market(NOW - 120_000)
        pair_id = admit(db, quote)
        assert db.screener_market_rows() and not db.watchlist_rows()
        assert db.qualified()[0]['market'] == quote
        db.record_candle(pair_id, '1m', NOW - 120_000, 50_000, True)
        assert not db.evaluate_staging_quote(pair_id)
        assert db.set_market(pair_id, market(NOW - 120_000, liquidity, volume=WATCHLIST_VOLUME_USD), 0)
        entry, = db.watchlist_rows()
        assert entry['watchlist_reason'] == 'exceptional_volume'
        assert not db.qualified()
        row, = db.screener_market_rows()
        assert row['id'] == pair_id and row['watchlist_priority']
        history = db.conn.execute('SELECT * FROM discovery_history').fetchone()
        assert history['screener_removed_at'] == NOW
        assert history['screener_removal_reason'] == 'promoted_to_watchlist'
        assert history['watchlist_reason'] == 'exceptional_volume'
        db.remove_watchlist(entry['id'])
        assert not db.screener_market_rows()
        assert not db.qualified() and not db.watchlist_rows()
    finally:
        db.close()


@pytest.mark.parametrize('liquidity', [4_999, None])
def test_24h_volume_requires_confirmed_liquidity(monkeypatch, liquidity):
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    db = Database()
    try:
        pair_id = admit(db, market(NOW - 120_000))
        db.set_market(pair_id, market(NOW - 120_000, liquidity, volume=WATCHLIST_VOLUME_USD), 0)
        assert not db.watchlist_rows()
        assert bool(db.qualified()) == (liquidity is None)
    finally:
        db.close()


def test_liquidity_drop_removes_both_overlapping_memberships_and_missing_does_not_remove(monkeypatch):
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    db = Database()
    try:
        created = NOW - 120_000
        pair_id = admit(db, market(created))
        with db.transaction():
            db._add_watchlist(pair_id, 'manual')
        assert not db.set_market(pair_id, market(created, liquidity=None), 0)
        assert db.qualified() and db.watchlist_rows()
        assert db.set_market(pair_id, market(created, liquidity=4_999), 0)
        assert not db.qualified()
        assert not db.watchlist_rows() and not db.screener_market_rows()
        saved = db.conn.execute('SELECT removed_at, removal_reason FROM watchlist').fetchone()
        assert tuple(saved) == (NOW, 'liquidity_below_5000')
        assert db.conn.execute('SELECT liquidity_usd FROM qualified_market_snapshot').fetchone()[0] == 4_999
    finally:
        db.close()


@pytest.mark.parametrize('archived', [False, True])
def test_watchlist_rechecks_existing_pools_and_removes_on_confirmed_zero(monkeypatch, archived):
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    db = Database()
    try:
        created = NOW - 120_000
        pair_id = admit(db, market(created))
        if archived:
            with db.transaction():
                db._add_watchlist(pair_id, 'manual')
            assert db.delete_qualified(pair_id)
            def update(quote):
                db.set_watchlist_market(db.watchlist_market_rows()[0], quote, 0)
        else:
            db.set_market(pair_id, market(created, liquidity=5_000, volume=WATCHLIST_VOLUME_USD), 0)
            def update(quote):
                db.set_market(pair_id, quote, 0)
        assert db.watchlist_rows()
        for reading in (None, False, 5_000, 19_999):
            update(market(created, liquidity=reading, volume=WATCHLIST_VOLUME_USD))
            assert db.watchlist_rows()
        update(market(created, liquidity=0, volume=WATCHLIST_VOLUME_USD))
        assert not db.watchlist_rows() and not db.watchlist_market_rows() and not db.screener_market_rows()
        assert db.conn.execute('SELECT watchlist_at FROM discovery_history').fetchone()[0] == NOW
    finally:
        db.close()


@pytest.mark.parametrize('archived', [False, True])
def test_unavailable_watchlist_pool_is_removed_when_pair_reaches_24_hours(monkeypatch, archived):
    async def scenario():
        timestamp = NOW
        monkeypatch.setattr('app.db.now_ms', lambda: timestamp)
        monkeypatch.setattr('app.scanner.now_ms', lambda: timestamp)
        db = Database()
        scanner = Scanner(Settings(), db)
        pair_id = admit(db, market(NOW - TRENDING_MAX_AGE_MS + 1000))
        with db.transaction():
            db._add_watchlist(pair_id, 'manual')
        if archived:
            db.delete_qualified(pair_id)

        async def missing(*args):
            return []

        scanner.api.monitored_pairs = missing
        try:
            group = db.watchlist_market_rows() if archived else db.screener_market_rows()
            await scanner.refresh_market_group(group, 'qualified', 0)
            assert db.watchlist_rows()
            timestamp += 1000
            group = db.watchlist_market_rows() if archived else db.screener_market_rows()
            await scanner.refresh_market_group(group, 'qualified', 0)
            assert not db.watchlist_rows()
            removed = db.conn.execute('SELECT removed_at, removal_reason FROM watchlist').fetchone()
            assert tuple(removed) == (timestamp, 'quote_unavailable_age_24h')
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


@pytest.mark.parametrize('archived', [False, True])
def test_missing_pair_creation_time_does_not_remove_unavailable_watchlist_pool(monkeypatch, archived):
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    db = Database()
    try:
        pair_id = admit(db, market(NOW - TRENDING_MAX_AGE_MS))
        with db.transaction():
            db._add_watchlist(pair_id, 'manual')
            db.conn.execute('UPDATE pairs SET pair_created_at=NULL WHERE id=?', (pair_id,))
            db.conn.execute("UPDATE watchlist SET snapshot=json_set(snapshot, '$.pair_created_at', NULL)")
        if archived:
            db.delete_qualified(pair_id)
            db.set_watchlist_market(db.watchlist_market_rows()[0], None, 60)
        else:
            db.market_missing(pair_id)
        assert db.watchlist_rows()
    finally:
        db.close()


@pytest.mark.parametrize('liquidity,volume', [(5000, None), (25000, 100), (5000, 1000000)])
def test_hour_liquidity_promotes_and_keeps_quotes_live(monkeypatch, tmp_path, liquidity, volume):
    async def scenario():
        timestamp = NOW
        monkeypatch.setattr('app.db.now_ms', lambda: timestamp)
        monkeypatch.setattr('app.scanner.now_ms', lambda: timestamp)
        path = tmp_path / 'hour.db'
        db = Database(path)
        scanner = Scanner(Settings(), db)
        pair_id = admit(db, market(NOW))
        try:
            timestamp += STAGING_AGE_MS
            scanner.expire_staging()
            assert db.qualified()
            db.qualify(pair_id, '1m', 6_000)
            scanner.expire_staging()
            assert db.qualified()
            db.set_market(pair_id, market(NOW, liquidity, volume=volume), 0)
            scanner.expire_staging()
            scanner.expire_staging()
            assert not db.qualified()
            entry, = db.watchlist_rows()
            assert entry['watchlist_reason'] == 'survival'
            assert entry['liquidity_usd'] == liquidity
            assert db.screener_market_rows()[0]['watchlist_priority']
            timeline = pair_timeline(path, 'solana', ADDRESS)
            assert timeline['locations'] == ['Watchlist']
            assert ('exited', 'hour_liquidity_passed') in [(e['kind'], e['reason']) for e in timeline['events']]
            timestamp += 1000
            db.set_market(pair_id, market(NOW, 4999), 0)
            assert not db.watchlist_rows()
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_age_keeps_inflight_qualification_and_records_unavailable_at_retry_deadline(monkeypatch):
    async def scenario():
        timestamp = NOW
        monkeypatch.setattr('app.db.now_ms', lambda: timestamp)
        monkeypatch.setattr('app.scanner.now_ms', lambda: timestamp)
        db = Database()
        scanner = Scanner(Settings(), db)
        pair_id = admit(db, market(NOW))
        timestamp += STAGING_AGE_MS + STAGING_GRACE_MS
        scanner.inflight.add(pair_id)
        try:
            scanner.expire_staging()
            assert db.qualified()
            scanner.inflight.clear()
            scanner.expire_staging()
            assert not db.qualified()
            assert not db.screener_market_rows()
            history = db.conn.execute('SELECT * FROM discovery_history').fetchone()
            assert history['screener_removed_at'] == timestamp
            assert history['screener_removal_reason'] == 'age_limit_checks_unavailable'
            assert history['first_1h_volume_usd'] is None
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_scheduler_shares_capacity_and_deduplicates_same_chain_addresses():
    def rows(count, priority, chain='solana', start=0):
        return [{'chain': chain, 'pair_address': str(i), 'watchlist_priority': priority,
                 'next_market_refresh_at': 0}
                for i in range(start, count + start)]

    assert refresh_intervals(rows(120, False), 4, 1) == {True: 1, False: 1}
    assert refresh_intervals(rows(120, True) + rows(120, False, start=120), 4, 1) == {True: 1.25, False: 5}
    assert refresh_intervals(rows(30, True) + rows(180, False, start=30), 4, 1) == {True: 1, False: 2}
    assert refresh_intervals(rows(180, True) + rows(30, False, start=180), 4, 1) == {True: 1.875, False: 1.25}
    mixed = rows(10, True) + rows(13, False, start=8) + rows(1, False, 'base')
    groups = due_batches(mixed, {True: 1, False: 1}, {}, {('solana', '19')}, NOW)
    assert len(groups) == 2
    assert len({row['pair_address'] for row in groups[0]}) == 20
    assert {row['chain'] for row in groups[0]} == {'solana'}
    assert any(row['watchlist_priority'] for row in groups[0])
    assert any(not row['watchlist_priority'] for row in groups[0])
    assert len(groups[1]) == 1 and groups[1][0]['chain'] == 'base'


def test_cache_window_uses_explicit_provider_headers():
    assert remaining_cache_seconds({'cache-control': 'public, max-age=15', 'age': '3'}) == 12
    assert remaining_cache_seconds({'cache-control': 'max-age=20, s-maxage=2', 'age': '3'}) == 0
    assert remaining_cache_seconds({'cache-control': 'max-age=30, no-cache'}) == 0
    assert remaining_cache_seconds({}) == 0

@pytest.mark.parametrize('case', ['missing', 'before', 'stale', 'low', 'pinned', 'dismissed', 'manual'])
def test_hour_liquidity_boundaries_and_existing_choices(monkeypatch, case):
    async def run():
        timestamp = NOW
        monkeypatch.setattr('app.db.now_ms', lambda: timestamp)
        monkeypatch.setattr('app.scanner.now_ms', lambda: timestamp)
        db = Database()
        scanner = Scanner(Settings(), db)
        try:
            pair_id = admit(db, market(NOW))
            if case == 'pinned':
                db.set_pinned(pair_id, True)
            if case in ('manual', 'dismissed'):
                assert db.add_to_watchlist(pair_id)
                if case == 'dismissed':
                    db.remove_watchlist(db.watchlist_rows()[0]['id'])
            timestamp += STAGING_AGE_MS - int(case == 'before')
            db.set_market(pair_id, market(NOW, {'missing': None, 'low': 4999}.get(case, 5000)), 0)
            timestamp += {'before': 1, 'stale': 180001}.get(case, 0)
            scanner.expire_staging()
            if case in ('missing', 'before', 'stale'):
                assert db.qualified() and not db.watchlist_rows()
                timestamp += 1000
                db.set_market(pair_id, market(NOW, 5000), 0)
                scanner.expire_staging()
                assert db.watchlist_rows()[0]['watchlist_reason'] == 'survival'
            elif case == 'manual':
                assert [r['watchlist_reason'] for r in db.watchlist_rows()] == ['manual']
                assert not db.qualified()
            else:
                assert not db.watchlist_rows()
                assert bool(db.qualified()) == (case == 'pinned')
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(run())
