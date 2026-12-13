import asyncio
from datetime import datetime, timezone

import httpx
import pytest

from app.config import Settings
from app.db import Database, now_ms
from app.scanner import Scanner

MINT = 'B' * 32
PAIR = 'A' * 32


def pool(age=120_000, volume=100_000, liquidity=5000):
    return dict(chainId='solana', pairAddress=PAIR, pairCreatedAt=now_ms() - age,
                dexId='pumpswap', baseToken=dict(address=MINT, symbol='TOKEN'),
                quoteToken=dict(address='C' * 32), liquidity=dict(usd=liquidity),
                volume=dict(m5=volume, h1=volume, h24=volume))


def run_with_feeds(check, markets, *, rate_limit=False):
    async def scenario():
        db = Database()
        db.set_watched_chains(['base', 'solana'])
        scanner = Scanner(Settings(scanner_source='jupiter', jupiter_api_key='test-only'), db)
        source = scanner.browser
        requests = []

        def respond(request):
            requests.append(request)
            if request.url.host == 'api.jup.ag':
                assert request.headers['x-api-key'] == 'test-only'
                if rate_limit:
                    return httpx.Response(429, headers={'retry-after': '180'})
                created = datetime.now(timezone.utc).isoformat()
                return httpx.Response(200, json=[{'id': MINT, 'firstPool': {'createdAt': created}}])
            assert 'x-api-key' not in request.headers
            if request.url.path.startswith('/tokens/v1/solana/'):
                return httpx.Response(200, json=markets)
            return httpx.Response(200, json={'pairs': markets})

        await source.client.aclose()
        await scanner.api.client.aclose()
        source.client = httpx.AsyncClient(base_url='https://api.jup.ag/tokens/v2/',
                                          headers={'x-api-key': 'test-only'}, transport=httpx.MockTransport(respond))
        scanner.api.client = httpx.AsyncClient(base_url='https://api.dexscreener.com', transport=httpx.MockTransport(respond))
        source.limiter.spacing = scanner.api.limiter.spacing = 0
        try:
            await source.start()
            await check(scanner, requests)
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


@pytest.mark.parametrize('market,expected', [
    (pool(), ['5m', '1h']), (pool(volume=10000), ['5m']), (pool(volume=9999), []),
    (pool(age=320_000), ['1h']), (pool(age=3_610_000), []), (pool(age=-60_000), []),
    (pool(liquidity=4999), []), (pool(liquidity=None), []), (pool(volume=True), []),
])
def test_pool_metrics_apply_before_admission(market, expected):
    async def check(scanner, requests):
        rows = await scanner.browser.discover()
        assert [row['view'] for row in rows] == expected
        assert all(row['address'] == PAIR for row in rows)
        assert len(requests) == 4
        assert all(v['filters_verified'] for v in scanner.browser.views.values())
    run_with_feeds(check, [market, market])


def test_jupiter_startup_intake_and_pause():
    async def check(scanner, requests):
        source = scanner.browser
        assert scanner.db.load_watched_chains() == ['base', 'solana']
        assert scanner.health()['watched_chains'] == ['solana']
        assert scanner.candles.effective_rpm() <= 5
        with pytest.raises(ValueError):
            scanner.set_watched_chains(['ethereum'])
        source.started = False
        task = asyncio.create_task(scanner.discovery_loop())
        try:
            await asyncio.wait_for(scanner.trending_wake.wait(), 2)
            assert source.is_connected()
            assert not source.health()['live']
            assert [p['address'] for p in await source.discover_trending()] == [PAIR]
            assert scanner.health()['discovery_status'] == 'LIVE'
            assert not scanner.health()['browser_connected']
            await scanner.resolve_observations()
            assert scanner.db.get_pair_by_address('solana', PAIR)
            source.views['5m']['last_successful_read'] -= 90_000
            assert not source.health()['live']
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        scanner.set_watched_chains([])
        assert await source.discover() == []
        assert await source.discover_trending() == []
        assert source.trending_health()['state'] == 'paused'
    run_with_feeds(check, [pool()])


def test_rate_limit_pauses_all_jupiter_feeds():
    async def check(scanner, requests):
        assert await scanner.browser.discover() == []
        assert await scanner.browser.discover_trending() == []
        assert len(requests) == 1
        assert scanner.browser.delay() > 170
        assert scanner.browser.views['5m']['state'] == 'error'
        assert scanner.health()['discovery_status'] == 'STALE'
    run_with_feeds(check, [], rate_limit=True)


def test_wrong_chain_or_mint_does_not_report_live():
    async def check(scanner, requests):
        assert await scanner.browser.discover() == []
        assert scanner.browser.views['1h']['state'] == 'error'
        assert scanner.health()['discovery_status'] == 'STALE'
    run_with_feeds(check, [dict(pool(), chainId='base'), dict(pool(), baseToken={'address': 'D'*32})])


def test_trending_age_limit():
    async def check(scanner, requests):
        assert await scanner.browser.discover_trending() == []
        assert scanner.browser.trending_health()['state'] == 'empty'
    run_with_feeds(check, [pool(age=86_500_000)])
