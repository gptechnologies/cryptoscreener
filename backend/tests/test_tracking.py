import asyncio
from app.config import Settings
from app.db import Database, now_ms
from app.scanner import Scanner


def quote(address, created, price='1', volume=100_000):
    return {
        'chainId': 'solana', 'pairAddress': address, 'pairCreatedAt': created, 'dexId': 'pumpswap',
        'baseToken': {'address': 'T' * 32, 'symbol': 'TEST'}, 'quoteToken': {'address': 'U' * 32},
        'priceUsd': price, 'liquidity': {'usd': 25_000}, 'volume': {'h1': volume},
    }


def admit(db, market, view='combined'):
    db.observe(view, 'solana/' + market['pairAddress'], 'TEST', 100)
    pending = db.due_observations()
    if not pending:
        return db.get_pair_by_address('solana', market['pairAddress'])['id']
    return db.resolve_observation(pending[0], market)


def test_active_pool_is_quoted_once_and_archived_watchlist_keeps_refreshing():
    async def run():
        db = Database()
        scanner = Scanner(Settings(), db)
        address = 'B' * 32
        created = now_ms() - 120_000
        calls = []

        async def pairs(chain, addresses):
            calls.append((chain, addresses))
            return [quote(address, created, str(len(calls) + 1))]

        scanner.api.pairs = pairs
        try:
            pair_id = admit(db, quote(address, created))
            db.set_pinned(pair_id, True)
            with db.transaction():
                db._add_watchlist(pair_id, 'manual')
            entry_id = db.watchlist_rows()[0]['id']
            db.shorten_screener_market_schedule(0)
            groups, refresh = scanner.qualified_market_groups()
            assert [[item['pair_address'] for item in group] for group in groups] == [[address]]
            await scanner.refresh_market_group(groups[0], 'qualified', refresh)
            assert db.watchlist_rows()[0]['price_usd'] == 2

            db.delete_qualified(pair_id)
            assert db.watchlist_rows()[0]['watchlist_archived']
            groups, refresh = scanner.qualified_market_groups()
            assert groups[0][0]['watchlist_only']
            await scanner.refresh_market_group(groups[0], 'qualified', refresh)
            assert db.watchlist_rows()[0]['price_usd'] == 3
            assert db.get_pair(pair_id) is None and db.is_ignored('solana', address)
            assert len(calls) == 2
            db.remove_watchlist(entry_id)
            assert scanner.qualified_market_groups()[0] == []
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(run())


def test_removing_pool_during_quote_does_not_restore_it():
    async def run():
        db = Database()
        scanner = Scanner(Settings(), db)
        address = 'A' * 32
        created = now_ms() - 120_000
        pair_id = admit(db, quote(address, created))
        requested = asyncio.Event()
        release = asyncio.Event()

        async def pairs(chain, addresses):
            requested.set()
            await release.wait()
            return [quote(address, created, '9')]

        scanner.api.pairs = pairs
        db.shorten_screener_market_schedule(0)
        group = scanner.qualified_market_groups()[0][0]
        task = asyncio.create_task(scanner.refresh_market_group(group, 'qualified', 1))
        try:
            await asyncio.wait_for(requested.wait(), 1)
            assert db.delete_qualified(pair_id)
            release.set()
            await task
            assert not db.qualified() and not db.screener_market_rows()
            assert db.conn.execute('SELECT COUNT(*) FROM qualified_market_snapshot').fetchone()[0] == 0
        finally:
            await scanner.stop()
            db.close()

    asyncio.run(run())
