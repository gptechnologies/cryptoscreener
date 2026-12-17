"""Offline regression tests for the browser-free OVH configuration."""
import asyncio
import json

import httpx
import pytest

from app.config import Settings
from app.db import Database, now_ms
from app.dexscreener import PublicApi, valid_pool
from app.providers.candles import CandleProvider
from app.providers.discovery_queue import DiscoveryQueue, HOUR, interval_ms
from app.providers.quote_budget import PoolCache, QuoteBudget
from app.scanner import Scanner


MINT = 'B'*32
PAIR = 'A'*32
EVENT = dict(mint=MINT, txType='migrate', pool='pump-amm', signature='S'*88)


def settings():
    return Settings(scanner_source='jupiter', pumpportal_migrations=True, candle_provider='geckoterminal')


def market(created):
    return dict(pairAddress=PAIR, chainId='solana', pairCreatedAt=created, priceUsd='1',
                dexId='pumpswap', baseToken=dict(address=MINT, symbol='TEST'),
                quoteToken=dict(address='C'*32), liquidity=dict(usd=20000),
                volume=dict(m5=10000, h1=100000, h24=100000))


def test_queue_restart_and_expiry(tmp_path):
    path = tmp_path / 'scanner.db'
    now = now_ms()
    db = Database(path)
    queue = DiscoveryQueue(db, 100)
    queue.offer({MINT: now-2*HOUR, PAIR: now-1000}, now)
    batch = queue.batch(now)
    assert [r['mint'] for r in batch] == [PAIR]
    queue.finish(batch, now, set())
    db.close()
    db = Database(path)
    queue = DiscoveryQueue(db, 100)
    queue.offer({MINT: now-2*HOUR, PAIR: now-1000}, now+1)
    assert not queue.batch(now+4999)
    assert queue.batch(now+5000)[0]['mint'] == PAIR
    queue.offer({PAIR: now-1000}, now+HOUR)
    assert queue.stats(now+HOUR)['pending'] == 0
    assert [interval_ms(t*1000) for t in (0, 60, 300, 900, 1800)] == [5000, 10000, 30000, 60000, 120000]
    db.close()


def test_migration_race_dedup_and_bound(tmp_path):
    now = now_ms()
    path = tmp_path / 'scanner.db'
    db = Database(path)
    queue = DiscoveryQueue(db, 33)
    queue.offer({str(i): now-i for i in range(50)}, now)
    assert queue.stats(now)['pending'] == 33
    assert len(queue.batch(now)) == 30
    queue.offer({MINT: now-1}, now)
    inflight = queue.batch(now)
    assert queue.offer({MINT: now}, now, EVENT['signature'])
    queue.finish(inflight, now, set())
    assert queue.batch(now)[0]['mint'] == MINT
    db.close()
    db = Database(path)
    queue = DiscoveryQueue(db, 33)
    assert not queue.offer({MINT: now}, now, EVENT['signature'])
    assert not queue.offer({PAIR: now}, now, EVENT['signature'])
    db.close()


def test_only_migration_subscription_and_clean_shutdown(monkeypatch):
    async def scenario():
        db = Database()
        scanner = Scanner(settings(), db)
        source = scanner.browser
        source.set_watched_chains(['solana'])
        sent, closed = [], asyncio.Event()

        class Socket:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                closed.set()

            async def send(self, message):
                sent.append(json.loads(message))

            async def recv(self):
                return json.dumps({'message': "Subscribed to 'migration' events."})

            async def __aiter__(self):
                yield '{bad'
                for event in (dict(EVENT, txType='buy'), dict(EVENT, mint='bad'), dict(EVENT, pool='other'),
                              dict(EVENT, signature=''), EVENT, EVENT):
                    yield json.dumps(event)
                await asyncio.Event().wait()

        def connect(url, **options):
            assert url == 'wss://pumpportal.fun/api/data'
            return Socket()

        async def hang():
            await asyncio.Event().wait()

        monkeypatch.setattr('app.providers.migrations.connect', connect)
        monkeypatch.setattr(source, 'poll_seeds', hang)
        try:
            source.start_background()
            await asyncio.wait_for(scanner.discovery_wake.wait(), 1)
            assert sent == [{'method': 'subscribeMigration'}]
            assert source.migrations.status['received'] == 1
            assert source.queue.stats(now_ms())['due'] == 1
            scanner.set_watched_chains([])
            await asyncio.wait_for(closed.wait(), 1)
            assert source.migrations.status['state'] == 'paused'
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_budget_independent_rolling_limits():
    budget = QuoteBudget()
    for lane, capacity in budget.rates.items():
        assert budget.delay(lane, 0) == 0
        budget.sent[lane].append(0)
        assert budget.delay(lane, 0) == 60/capacity
        budget.sent[lane].extend([0]*(capacity-1))
        assert budget.delay(lane, 59) == 1
    assert sum(budget.rates.values()) == 220
    assert all(budget.delay(lane, 60) == 0 for lane in budget.rates)


def test_dex_throttle_blocks_other_lanes():
    async def run():
        api = PublicApi(settings())
        await api.client.aclose()
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(429, headers={'retry-after': '120'})

        api.client = httpx.AsyncClient(base_url='https://api.dexscreener.com', transport=httpx.MockTransport(respond))
        try:
            with pytest.raises(RuntimeError, match='rate limit'):
                await api.solana_tokens([MINT])
            with pytest.raises(RuntimeError, match='cooldown'):
                await api.monitored_pairs('solana', [PAIR])
            assert len(requests) == api.usage()['rate_limits'] == 1
            assert api.usage()['monitoring'] == 0
        finally:
            await api.close()

    asyncio.run(run())


def test_cache_identity_validation_and_expiration(monkeypatch):
    clock = [0]
    monkeypatch.setattr('app.providers.quote_budget.monotonic', lambda: clock[0])
    cache = PoolCache()
    row = market(now_ms())
    for bad in (dict(row, quoteToken=None), dict(row, chainId='base'), dict(row, priceUsd='nan'),
                dict(row, liquidity={}), dict(row, volume={'m5': True})):
        cache.remember(bad, valid_pool)
        assert cache.get(PAIR) is None
    cache.remember(row, valid_pool)
    assert cache.get(PAIR.lower()) is None
    assert cache.get(PAIR) == row
    clock[0] += 10
    assert cache.get(PAIR) is None


def test_lookup_once_for_two_views_and_intake_but_fresh_prices():
    async def run():
        db = Database()
        db.set_watched_chains(['solana'])
        scanner = Scanner(settings(), db)
        source = scanner.browser
        await scanner.api.client.aclose()
        requests = []
        row = market(now_ms()-30_000)

        def respond(request):
            requests.append(request)
            if request.url.path.startswith('/tokens/'):
                return httpx.Response(200, json=[row])
            return httpx.Response(200, json={'pairs': [dict(row, priceUsd='2')]})

        scanner.api.client = httpx.AsyncClient(base_url='https://api.dexscreener.com', transport=httpx.MockTransport(respond))
        try:
            source.background = True
            source.migrations.receive(EVENT)
            rows = await source.discover()
            assert [r['view'] for r in rows] == ['5m', '1h']
            for item in rows:
                db.observe(item['view'], 'solana/'+PAIR, 'TEST', 50)
            assert await scanner.resolve_observations()
            assert db.get_pair_by_address('solana', PAIR)
            assert await source.discover() == []
            assert len(requests) == scanner.api.usage()['cache_hits'] == 1
            assert (await scanner.api.monitored_pairs('solana', [PAIR]))[0]['priceUsd'] == '2'
            assert len(requests) == 2
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(run())


def test_closed_first_hour_one_request_three_stages():
    async def run():
        db = Database()
        db.set_watched_chains(['solana'])
        scanner = Scanner(settings(), db)
        hour = now_ms()//HOUR*HOUR-2*HOUR
        requests = []

        async def get(path, params, lane, cache_seconds):
            requests.append(params)
            assert params['before_timestamp'] == (hour+HOUR)//1000
            assert params['aggregate'] == 1 and params['limit'] == 60
            bars = [[hour//1000+i*60, 1, 2, 1, 1, 2000] for i in range(2, 60)]
            return {'data': {'attributes': {'ohlcv_list': bars[::-1]}}}

        scanner.candles.get = get
        try:
            db.observe('1h', 'solana/'+PAIR, 'TEST', 50)
            pid = db.resolve_observation(db.due_observations()[0], market(hour+135_000))
            db.set_candidate_state(pid, 'WATCHING_1M', '1m', 0)
            await scanner._evaluate(pid)
            assert len(requests) == 1
            assert db.get_pair(pid)['qualification_trigger'] == '1h'
            assert db.get_pair(pid)['qualification_volume'] == 116000
            assert scanner.candles.window_hits == 2
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(run())


@pytest.mark.parametrize('gap', ['missing', 'prior', 'open'])
def test_incomplete_and_open_candles_fall_back_to_provider(gap, monkeypatch):
    async def run():
        db = Database()
        provider = CandleProvider(settings(), db)
        hour = 1_800_000_000_000
        pair = dict(pair_address=PAIR, token_address=MINT, pair_created_at=hour+135_000)
        monkeypatch.setattr('app.providers.candles.now_ms', lambda: hour+(180000 if gap == 'open' else HOUR*2))
        requests = []

        async def get(path, params, lane, cache_seconds):
            requests.append(params)
            if params['limit'] == 60:
                minutes = [2, 4] if gap == 'missing' else range(60)
            else:
                minutes = [2] if params['aggregate'] == 1 else [0]
            bars = [[hour//1000+i*60, 1, 1, 1, 1, 123] for i in minutes]
            return {'data': {'attributes': {'ohlcv_list': bars}}}

        provider.get = get
        try:
            await provider.first_candle(pair, 1)
            assert not provider.has_closed_bar(pair, 5)
            assert (await provider.first_candle(pair, 5)).volume_usd == 123
            assert requests[-1]['aggregate'] == 5
            if gap == 'open':
                assert requests[0]['limit'] == 12
        finally:
            await provider.close()
            db.close()

    asyncio.run(run())


def test_migrations_still_use_pool_rules_during_jupiter_outage():
    async def run():
        db = Database()
        db.set_watched_chains(['solana'])
        scanner = Scanner(settings(), db)
        source = scanner.browser
        checked = []

        async def down(feed):
            raise RuntimeError('offline')

        async def pools(mints):
            checked.append(mints)
            return [dict(market(now_ms()-5000), liquidity={'usd': 4999})]

        try:
            source.background = True
            source.tokens = down
            scanner.api.solana_tokens = pools
            await source.refresh_seeds()
            assert source.seeds['state'] == 'error'
            source.migrations.receive(EVENT)
            assert await source.discover() == []
            assert checked == [[MINT]]
            assert not source.health()['live']
            assert source.queue.stats(now_ms())['due'] == 0
            assert not db.due_observations()
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(run())


def test_unmatched_batch_cannot_starve_other_mints():
    async def run():
        db = Database()
        db.set_watched_chains(['solana'])
        scanner = Scanner(settings(), db)
        source = scanner.browser

        async def wrong_chain(mints):
            return [dict(market(now_ms()), chainId='base')]

        try:
            source.background = True
            scanner.api.solana_tokens = wrong_chain
            now = now_ms()
            source.queue.offer({letter*32: now for letter in 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefgh'}, now)
            assert await source.discover() == []
            assert source.views['5m']['state'] == 'error'
            assert source.queue.stats(now_ms())['due'] == 2
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(run())
