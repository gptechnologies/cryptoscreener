import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.config import Settings
from app.db import Database, STAGING_AGE_MS, TRENDING_24H, TRENDING_MAX_AGE_MS, now_ms
from app.dexscreener import BrowserSource, FirstCandleUnavailable, TRENDING_URL
from app.main import create_app
from app.scanner import Scanner


NOW = 1_800_000_000_000
POOL = 'A' * 32


def market(created, *, address=POOL, liquidity=25_000, volume=100000):
    return {'chainId': 'solana', 'pairAddress': address, 'pairCreatedAt': created, 'dexId': 'pumpswap',
            'baseToken': {'address': 'B' * 32, 'symbol': 'TEST'}, 'quoteToken': {'address': 'C' * 32},
            'liquidity': {'usd': liquidity}, 'volume': {'h1': volume}, 'priceUsd': '1'}


def admit(db, quote):
    db.observe('combined', 'solana/' + quote['pairAddress'], 'TEST', 100)
    return db.resolve_observation(db.due_observations()[0], quote)


@pytest.mark.parametrize('trending_first', [True, False])
def test_trending_match_works_in_both_orders_and_keeps_history(tmp_path, monkeypatch, trending_first):
    async def run():
        timestamp = NOW
        monkeypatch.setattr('app.db.now_ms', lambda: timestamp)
        path = tmp_path / 'watchlist.db'
        db = Database(path)
        scanner = Scanner(Settings(), db)
        quote = market(NOW - 600000)
        calls = []

        async def pairs(chain, addresses):
            calls.append((chain, addresses))
            return [quote]

        scanner.api.pairs = pairs
        if not trending_first:
            pair_id = admit(db, quote)
        db.observe(TRENDING_24H, 'solana/' + POOL, 'TEST', 100)
        await scanner.resolve_observations(trending=True)
        if trending_first:
            assert db.qualified() == db.watchlist_rows() == []
            assert db.candidates()[0]['first_trending_at'] == NOW
            pair_id = admit(db, quote)
        assert len(calls) == int(trending_first)
        timestamp += 60000
        db.observe(TRENDING_24H, 'solana/' + POOL, 'TEST', 100)
        await scanner.resolve_observations(trending=True)
        assert len(calls) == int(trending_first)
        assert not db.watchlist_rows()
        quote['volume']['h24'] = 1_000_000
        db.set_market(pair_id, quote, 0)
        entry, = db.watchlist_rows()
        assert entry['first_trending_at'] == NOW
        assert entry['last_trending_at'] == NOW + 60000
        assert entry['watchlist_reason'] == 'exceptional_volume'
        assert db.qualified() == []
        assert not db.delete_qualified(pair_id)
        await scanner.stop()
        db.close()
        db = Database(path)
        assert db.watchlist_rows()[0]['id'] == entry['id']
        assert db.watchlist_rows()[0]['symbol'] == 'TEST'
        assert db.remove_watchlist(entry['id'])
        assert not db.watchlist_rows()
        db.close()

    asyncio.run(run())


@pytest.mark.parametrize('hours,accepted', [(23, True), (24, False)])
def test_trending_age_and_candle_qualification(monkeypatch, hours, accepted):
    async def run():
        monkeypatch.setattr('app.db.now_ms', lambda: NOW)
        db = Database()
        scanner = Scanner(Settings(), db)
        db.observe(TRENDING_24H, 'solana/' + POOL, 'TEST', 100)
        created = NOW - hours * TRENDING_MAX_AGE_MS // 24

        async def pairs(*args):
            return [market(created, liquidity=25_000)]

        async def candle(pair, resolution):
            if resolution == 1:
                raise FirstCandleUnavailable('first 1m missing')
            return Candle(created, 1, 1, 1, 1, 12000)

        scanner.api.pairs = pairs
        scanner.candles.first_candle = candle
        await scanner.resolve_observations(trending=True)
        assert bool(db.candidates()) == accepted
        assert not db.qualified()
        if accepted:
            db.screen_candidates(scanner.settings)
            pair_id = db.due_candidates()[0]['id']
            await scanner._evaluate(pair_id)
            await scanner._evaluate(pair_id)
            assert db.qualified()[0]['qualification_trigger'] == '5m'
            assert db.watchlist_rows() == []
            assert db.liquidity_audit(pair_id)['status'] == 'no_snapshot'
        await scanner.stop()
        db.close()

    asyncio.run(run())


def test_trending_challenge_does_not_change_regular_browser_health():
    async def run():
        source = BrowserSource(Settings())

        async def title():
            return 'Just a moment'

        for view, url in source.settings.discovery_views.items():
            source.pages[view] = SimpleNamespace(url=url, is_closed=lambda: False)
            source.views[view].update(state='healthy', last_successful_read=now_ms(), filters_verified=True)
        trending = SimpleNamespace(url=TRENDING_URL, is_closed=lambda: False, title=title)
        source.context = SimpleNamespace(pages=[*source.pages.values(), trending])
        assert await source.discover_trending() == []
        assert source.trending_health()['state'] == 'blocked'
        assert source.health()['live']

    asyncio.run(run())


def test_watchlist_api_removal_is_independent_of_volume_screener(tmp_path, monkeypatch):
    monkeypatch.setattr(Scanner, 'start', lambda self: None)
    monkeypatch.setattr('app.db.now_ms', lambda: NOW)
    config = replace(Settings(), database_path=tmp_path / 'watchlist-api.db')
    db = Database(config.database_path)
    pair_id = admit(db, market(NOW - STAGING_AGE_MS))
    with db.transaction():
        db._add_watchlist(pair_id, 'manual')
    entry, = db.watchlist_rows()
    db.close()
    with TestClient(create_app(config)) as client:
        snapshot = client.get('/api/snapshot?include_watchlist=true').json()
        assert snapshot['watchlist'][0]['id'] == entry['id']
        assert client.delete(f"/api/watchlist/{entry['id']}").json() == {'deleted': True}
        snapshot = client.get('/api/snapshot?include_watchlist=true').json()
        assert snapshot['watchlist'] == []
        assert snapshot['qualified'][0]['id'] == pair_id


def test_trending_screener_filters_and_refreshes_after_staging(monkeypatch):
    timestamp = NOW
    monkeypatch.setattr('app.db.now_ms', lambda: timestamp)
    db = Database()
    quote = market(NOW - 60_000)
    quote['volume']['h24'] = 100_000
    db.observe(TRENDING_24H, 'solana/' + POOL, 'TEST', 100)
    observation = db.due_observations(trending=True)[0]
    pair_id = db.resolve_trending(observation, POOL, quote['pairCreatedAt'], quote, 0)
    assert db.trending_screener() == []
    quote['volume']['h24'] = 100_001
    db.set_market(pair_id, quote, 0)
    assert [row['id'] for row in db.trending_screener()] == [pair_id]
    db.conn.execute("UPDATE pairs SET status='FAILED', staging_removed_at=? WHERE id=?", (NOW, pair_id))
    assert [row['id'] for row in db.due_trending_market()] == [pair_id]
    timestamp = quote['pairCreatedAt'] + TRENDING_MAX_AGE_MS
    assert db.trending_screener() == []
    assert db.due_trending_market() == []
    db.close()
