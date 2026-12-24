"""Multichain discovery must preserve identity and route downstream data correctly."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace

from app.config import Settings
from app.db import Database, now_ms
from app.dexscreener import BrowserSource, valid_pool
from app.providers.candles import CandleProvider
from app.scanner import Scanner, chain_batches


POOL = '0x' + 'a' * 40


def market(chain, price='2'):
    return {'chainId': chain, 'pairAddress': POOL, 'dexId': 'uniswap',
            'pairCreatedAt': now_ms() - 120000, 'priceUsd': price,
            'baseToken': {'address': '0x' + 'b' * 40, 'symbol': chain.upper()},
            'quoteToken': {'address': '0x' + 'c' * 40},
            'liquidity': {'usd': 25_000},
            'volume': {'m5': 10000, 'h1': 100000, 'h24': 100000}}


def test_same_pool_address_on_two_chains_is_resolved_and_deleted_independently():
    async def scenario():
        db = Database()
        db.set_watched_chains(['ethereum', 'base'])
        scanner = Scanner(Settings(), db)
        try:
            for chain in ('ethereum', 'base'):
                db.observe('combined', chain + '/' + POOL, chain, 100)
            requests = []
            async def pairs(chain, addresses):
                requests.append((chain, addresses))
                return [market(chain)]
            scanner.api.pairs = pairs
            await scanner.resolve_observations()
            assert requests == [('ethereum', [POOL]), ('base', [POOL])]
            db.screen_candidates(scanner.settings)
            assert db.counts()['active_candidates'] == 2  # EVM quote tokens are admitted.
            ethereum = db.get_pair_by_address('ethereum', POOL)
            base = db.get_pair_by_address('base', POOL)
            assert ethereum['id'] != base['id']
            assert ethereum['dexscreener_url'] == 'https://dexscreener.com/ethereum/' + POOL
            assert base['dexscreener_url'] == 'https://dexscreener.com/base/' + POOL
            for pair in (ethereum, base):
                db.qualify(pair['id'], '1m', 5000)
            assert {pair['chain'] for pair in db.qualified(compact=True)} == {'ethereum', 'base'}
            db.delete_qualified(ethereum['id'])
            assert db.is_ignored('ethereum', POOL) and not db.is_ignored('base', POOL)
            assert db.get_pair(base['id']) is not None
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_quotes_with_the_same_address_cannot_cross_chain_boundaries():
    async def scenario():
        db = Database()
        db.set_watched_chains(['ethereum', 'base'])
        scanner = Scanner(Settings(), db)
        try:
            for chain in ('ethereum', 'base'):
                db.add_discovered(chain, POOL, chain)
                pid = db.get_pair_by_address(chain, POOL)['id']
                db.set_metadata(pid, market(chain))
                db.qualify(pid, '1m', 5000)
            calls = []
            async def pairs(chain, addresses):
                calls.append(chain)
                assert addresses == [POOL]
                return [market(chain, '2' if chain == 'ethereum' else '3')]
            scanner.api.pairs = pairs
            task = asyncio.create_task(scanner.market_loop())
            scanner.tasks.append(task)
            for _ in range(100):
                if len(calls) >= 2:
                    break
                await asyncio.sleep(.01)
            values = {row['chain']: row['price_usd'] for row in db.qualified()}
            assert values == {'ethereum': 2, 'base': 3}
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_qualification_candles_use_each_pools_gecko_network():
    async def scenario():
        db = Database()
        source = CandleProvider(Settings(), db)
        paths = []
        async def get(path, params, lane, cache_seconds):
            paths.append(path)
            return {'data': {'attributes': {'ohlcv_list': []}}}
        source.get = get
        try:
            for chain, network in [('solana', 'solana'), ('ethereum', 'eth'), ('base', 'base'),
                                   ('polygon', 'polygon_pos'), ('sui', 'sui-network')]:
                pair = {'chain': chain, 'pair_address': POOL, 'token_address': 'token'}
                await source.candles(pair, 1, 'candidate')
                assert paths[-1] == '/networks/' + network + '/pools/' + POOL + '/ohlcv/minute'
        finally:
            await source.close()
            db.close()
    asyncio.run(scenario())


def test_quote_batches_preserve_chains_and_the_thirty_pool_limit():
    rows = [{'chain': chain, 'id': index} for index in range(35) for chain in ('base', 'ethereum')]
    batches = chain_batches(rows)
    assert sum(map(len, batches)) == 70
    assert all(len(batch) <= 30 and len({row['chain'] for row in batch}) == 1 for batch in batches)


def test_quote_budget_counts_each_chain_and_existing_schedules_are_shortened():
    async def scenario():
        db = Database()
        db.set_watched_chains([f'chain{i}' for i in range(31)])
        scanner = Scanner(replace(Settings(), qualified_refresh=1, api_rate=6), db)
        for chain in sorted(db.watched_chains):
            db.add_discovered(chain, POOL, chain)
            pid = db.get_pair_by_address(chain, POOL)['id']
            db.qualify(pid, '1m', 6000)
            db.set_market(pid, market(chain), 60)
        assert scanner.effective_market_refresh() == 31 / 5
        db.set_watched_chains(['chain0', 'chain1'])
        scanner.start()
        try:
            assert scanner.effective_market_refresh() == 1
            for chain in db.watched_chains:
                pair = db.get_pair_by_address(chain, POOL)
                assert pair['next_market_refresh_at'] <= now_ms()
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_quote_worker_batches_due_rows_across_pins():
    async def scenario():
        db = Database()
        scanner = Scanner(replace(Settings(), qualified_refresh=10), db)
        pools = ['0x' + f'{number:040x}' for number in range(1, 32)]
        for pool in pools:
            db.add_discovered('solana', pool, 'TEST')
            pid = db.get_pair_by_address('solana', pool)['id']
            db.qualify(pid, '1m', 6000)
            db.set_market(pid, market('solana'), 60)
        db.set_pinned(2, True)
        with db.transaction():
            db.conn.execute('UPDATE pairs SET next_market_refresh_at=0')
        calls = []
        fetched = asyncio.Event()

        async def pairs(chain, addresses):
            calls.append((chain, addresses))
            if len(calls) == 2:
                fetched.set()
            return [{**market(chain), 'pairAddress': address, 'priceUsd': '3'} for address in addresses]

        scanner.api.pairs = pairs
        scanner.tasks.append(asyncio.create_task(scanner.market_loop()))
        try:
            await asyncio.wait_for(fetched.wait(), timeout=2)
            assert calls == [('solana', pools[:30]), ('solana', pools[30:])]
            assert {pair['price_usd'] for pair in db.qualified()} == {3}
            assert db.get_pair(2)['next_market_refresh_at'] <= now_ms()
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(scenario())


def test_pool_validation_accepts_multichain_ids_but_rejects_path_injection():
    for chain, address in [('ethereum', POOL), ('sui', '0x' + 'a' * 64),
                           ('ton', 'EQ' + 'a' * 46), ('hedera', '0.0.123456')]:
        assert valid_pool(chain, address, url_identifier=True)
    assert not valid_pool('base', '../other-pool')
    assert not valid_pool('base/ethereum', POOL)


def test_start_reuses_both_legacy_tabs_and_preserves_unrelated_tabs(monkeypatch):
    async def scenario():
        settings = replace(Settings(), browser_cdp_url='', browser_channel='')
        class Page:
            def __init__(self, url): self.url, self.closed = url, False
            async def close(self): self.closed = True
            def is_closed(self): return self.closed
        first, second = [Page(url) for url in settings.legacy_discovery_urls]
        detail = Page('https://dexscreener.com/base/' + POOL)
        context = SimpleNamespace(pages=[first, second, detail])
        async def launch(*args, **kwargs): return context
        async def start(): return SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))
        monkeypatch.setattr('app.dexscreener.async_playwright', lambda: SimpleNamespace(start=start))
        source = BrowserSource(settings)
        await source.start()
        assert source.pages == {'5m': first, '1h': second}
        assert not any(page.closed for page in (first, second, detail))
        assert len(source.views) == 2
    asyncio.run(scenario())
