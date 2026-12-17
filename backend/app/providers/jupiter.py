"""Browser-free Solana discovery. Jupiter supplies mints, DEX Screener supplies pool metrics."""
import asyncio
from datetime import datetime
import math
from time import monotonic

import httpx

from .discovery_queue import DiscoveryQueue
from .migrations import MigrationFeed
from ..db import now_ms
from ..dexscreener import RateLimiter, TRENDING_INTERVAL, valid_pool

DAY = 86_400_000
BATCH = 30
VOLUME_KEY = {'5m': 'm5', '1h': 'h1'}


class UnmatchedPools(ValueError):
    """A response arrived but contained no verifiable pool in this batch."""


def timestamp_ms(value):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo:
            return int(stamp.timestamp() * 1000)
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    return 0


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def new_view(active):
    return dict(state='starting' if active else 'paused', last_successful_read=None,
                filters_verified=False, rows=0, new_observations=0, last_error=None, next_retry_at=0)


class JupiterSource:
    dom_rows = rejected_rows = duplicate_rows = 0

    def __init__(self, settings, api, db, wake):
        self.settings, self.api = settings, api
        self.filters = {k: settings.validate_discovery_url(k, url) for k, url in settings.discovery_views.items()}
        headers = {'x-api-key': settings.jupiter_api_key} if settings.jupiter_api_key else {}
        self.client = httpx.AsyncClient(base_url='https://api.jup.ag/tokens/v2/', headers=headers, timeout=10)
        self.limiter = RateLimiter(.4)
        self.blocked_until = 0
        self.started = False
        self.wake = wake
        self.queue = DiscoveryQueue(db, settings.max_screening_candidates)
        self.migrations = MigrationFeed(self.queue, wake) if settings.pumpportal_migrations else None
        self.background = False
        self.workers = set()
        self.set_watched_chains([])

    def set_watched_chains(self, chains):
        self.active = 'solana' in chains
        self.views = {key: new_view(self.active) for key in self.filters}
        self.trending = new_view(self.active)
        self.seeds = new_view(self.active)
        self.retry_at = 0
        self.reset_workers()

    def reset_workers(self):
        for task in self.workers:
            task.cancel()
        if self.background and self.active:
            self.launch(self.poll_seeds(), 'jupiter-seeds')
            if self.migrations:
                self.launch(self.migrations.run(), 'pump-migrations')

    def launch(self, coroutine, name):
        task = asyncio.create_task(coroutine, name=name)
        self.workers.add(task)
        task.add_done_callback(self.workers.discard)

    def start_background(self):
        self.background = True
        self.reset_workers()

    async def start(self):
        self.started = True

    def is_connected(self):
        return self.started and not self.client.is_closed

    async def close(self):
        self.started = False
        self.background = False
        self.reset_workers()
        await asyncio.gather(*self.workers, return_exceptions=True)
        await self.client.aclose()

    async def tokens(self, feed):
        await self.limiter.wait()
        if monotonic() < self.blocked_until:
            raise RuntimeError('Jupiter cooldown')
        response = await self.client.get(feed, params={} if feed == 'recent' else {'limit': 100})
        if response.status_code == 429:
            try:
                delay = int(response.headers.get('retry-after', '60'))
            except ValueError:
                delay = 60
            self.blocked_until = monotonic() + max(60, delay)
            raise RuntimeError('Jupiter rate limit')
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list) or not data:
            raise ValueError('Missing Jupiter token list')
        tokens = {}
        for token in data:
            if not isinstance(token, dict) or not valid_pool('solana', token.get('id')):
                continue
            first = token.get('firstPool')
            created = max(timestamp_ms(first.get('createdAt')) if isinstance(first, dict) else 0,
                          timestamp_ms(token.get('graduatedAt')))
            if created:
                tokens[token['id']] = created
        if not tokens:
            raise ValueError('No usable Jupiter pool timestamps')
        return tokens

    async def pools(self, mints, *, allow_empty=False):
        found = {}
        received = False
        for offset in range(0, len(mints), BATCH):
            batch = mints[offset:offset+BATCH]
            for pool in await self.api.solana_tokens(batch):
                received = True
                addr = pool.get('pairAddress')
                created = pool.get('pairCreatedAt')
                if (pool.get('chainId') == 'solana' and valid_pool('solana', addr)
                        and isinstance(pool.get('baseToken'), dict) and pool['baseToken'].get('address') in batch
                        and number(created) and created > 0):
                    found[addr] = pool
        if mints and not found and (received or not allow_empty):
            raise UnmatchedPools('No matching DEX Screener pools returned')
        return found.values()

    @staticmethod
    def row(pool):
        return dict(address=pool['pairAddress'], chain='solana',
                    symbol=str(pool['baseToken'].get('symbol') or '…')[:40])

    @staticmethod
    def success(view, count, now):
        view.update(state='healthy' if count else 'empty', rows=count, last_successful_read=now,
                    last_error=None, filters_verified=True, next_retry_at=0)

    def failure(self, view, exc):
        view.update(state='error', last_error=str(exc)[:200] or type(exc).__name__,
                    filters_verified=False, next_retry_at=now_ms() + int(self.delay() * 1000))

    def delay(self):
        return max(self.settings.discovery_interval, self.blocked_until - monotonic())

    async def refresh_seeds(self):
        view = self.seeds
        seeds = {}
        error = None
        for feed in ['recent', *('toptraded/' + window for window in self.filters)]:
            try:
                tokens = await self.tokens(feed)
                if view is not self.seeds:
                    return
                if self.background:
                    self.queue.offer(tokens, now_ms())
                    self.wake.set()
                for mint, created in tokens.items():
                    seeds[mint] = max(created, seeds.get(mint, 0))
            except Exception as exc:
                error = exc
                if self.blocked_until > monotonic():
                    break
            if view is not self.seeds:
                return
        if view is not self.seeds:
            return
        now = now_ms()
        if not self.background:
            self.queue.offer(seeds, now)
        if error:
            self.failure(view, error)
        else:
            self.success(view, len(seeds), now)
            # An idle schedule is valid after a fresh seed poll. Don't make an
            # extra DEX call or mask an earlier upstream error to prove liveness.
            if not self.queue.stats(now)['due']:
                for window in self.views.values():
                    if (window['state'] in ('healthy', 'empty')
                            and now - window['last_successful_read'] >= self.settings.discovery_interval*1000):
                        self.success(window, 0, now)

    async def poll_seeds(self):
        while True:
            started = monotonic()
            try:
                await self.refresh_seeds()
            except Exception as exc:
                self.failure(self.seeds, exc)
            self.wake.set()
            await asyncio.sleep(max(1, self.settings.discovery_interval - (monotonic()-started),
                                    self.blocked_until - monotonic()))

    def next_delay(self):
        now = now_ms()
        due = self.queue.stats(now)['next_at'] or now + 20_000
        return max(.1, (due-now)/1000, self.retry_at-monotonic(),
                   self.api.budget.delay('discovery', monotonic()))

    async def discover(self, *, wait_for_all=True):
        views = self.views
        if not self.active:
            return []
        try:
            if not self.background:
                await self.refresh_seeds()
                if self.seeds['state'] == 'error':
                    raise RuntimeError(self.seeds['last_error'])
            if views is not self.views or self.retry_at > monotonic():
                return []
            if self.background and self.api.budget.delay('discovery', monotonic()) > 0:
                return []
            batch = self.queue.batch(now_ms())
            if not batch:
                return []
            try:
                pools = await self.pools([row['mint'] for row in batch], allow_empty=True)
            except UnmatchedPools:
                # A non-indexed batch must not keep every other mint waiting.
                if views is self.views:
                    self.queue.finish(batch, now_ms(), set())
                raise
            if views is not self.views:
                return []
            now = now_ms()
            rows, priority = [], set()
            for name, rule in self.filters.items():
                matches = []
                for pool in pools:
                    if not isinstance(pool.get('liquidity'), dict) or not isinstance(pool.get('volume'), dict):
                        continue
                    liquidity = pool['liquidity'].get('usd')
                    volume = pool['volume'].get(VOLUME_KEY[name])
                    if (0 <= now - pool['pairCreatedAt'] <= rule['max_age_ms']
                            and number(liquidity) and liquidity >= rule['minimum_liquidity']
                            and number(volume)):
                        threshold = rule['minimum_volumes'][name]
                        if volume >= threshold:
                            matches.append(dict(self.row(pool), view=name, seen_at=now))
                        elif volume >= .8 * threshold:
                            priority.add(pool['baseToken']['address'])
                self.success(views[name], len(matches), now)
                rows.extend(matches)
            self.queue.finish(batch, now, priority)
            return rows
        except Exception as exc:
            if views is not self.views:
                return []
            self.retry_at = monotonic() + 5
            for view in views.values():
                self.failure(view, exc)
            return []

    async def discover_trending(self):
        view = self.trending
        if not self.active:
            return []
        try:
            tokens = await self.tokens('toptrending/24h')
            now = now_ms()
            pools = await self.pools([k for k, created in tokens.items() if 0 <= now - created <= DAY])
            if view is not self.trending:
                return []
            now = now_ms()
            rows = [self.row(p) for p in pools if 0 <= now - p['pairCreatedAt'] <= DAY]
            self.success(view, len(rows), now)
            return rows
        except Exception as exc:
            self.failure(view, exc)
            return []

    def trending_interval(self):
        return max(TRENDING_INTERVAL, self.delay())

    @staticmethod
    def snapshot(view, interval):
        state = dict(view)
        if state['last_successful_read'] and now_ms() - state['last_successful_read'] > interval * 3000:
            if state['state'] in ('healthy', 'empty'):
                state.update(state='stale', last_error='Waiting for fresh API data')
        return state

    def trending_health(self):
        return self.snapshot(self.trending, TRENDING_INTERVAL)

    def health(self):
        views = {k: self.snapshot(v, self.settings.discovery_interval) for k, v in self.views.items()}
        feeds = {**views, 'trending': self.trending_health(),
                 'jupiter': self.snapshot(self.seeds, self.settings.discovery_interval)}
        warnings = {'view_' + k: v['last_error'] for k, v in feeds.items() if v['last_error']}
        migration = dict(self.migrations.status) if self.migrations else dict(state='disabled')
        if migration['state'] == 'reconnecting':
            warnings['migrations'] = 'PumpPortal reconnecting. Jupiter discovery runs independently.'
        return dict(migrations=migration, mint_queue=self.queue.stats(now_ms()),
                    dex_requests=self.api.usage(), jupiter=feeds['jupiter'],
                    live=self.is_connected() and all(v['state'] in ('healthy', 'empty') for v in feeds.values()),
                    views=views, warnings=warnings, browser_restarts=0,
                    coverage=('PumpSwap migration alerts plus ' if self.migrations else '') +
                             'Jupiter recent and top-traded tokens with DEX Screener pool filters. '
                             'Trending uses Jupiter rankings. Feed limits and indexing can omit pools.')
