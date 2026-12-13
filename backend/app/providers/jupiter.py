"""Browser-free Solana discovery. Jupiter supplies mints, DEX Screener supplies pool metrics."""
from datetime import datetime
import math
from time import monotonic

import httpx

from ..db import now_ms
from ..dexscreener import RateLimiter, TRENDING_INTERVAL, valid_pool

DAY = 86_400_000
BATCH = 30
VOLUME_KEY = {'5m': 'm5', '1h': 'h1'}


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

    def __init__(self, settings, api):
        self.settings, self.api = settings, api
        self.filters = {k: settings.validate_discovery_url(k, url) for k, url in settings.discovery_views.items()}
        headers = {'x-api-key': settings.jupiter_api_key} if settings.jupiter_api_key else {}
        self.client = httpx.AsyncClient(base_url='https://api.jup.ag/tokens/v2/', headers=headers, timeout=10)
        self.limiter = RateLimiter(.4)
        self.blocked_until = 0
        self.started = False
        self.set_watched_chains([])

    def set_watched_chains(self, chains):
        self.active = 'solana' in chains
        self.views = {key: new_view(self.active) for key in self.filters}
        self.trending = new_view(self.active)
        self.pending = {}

    async def start(self):
        self.started = True

    def is_connected(self):
        return self.started and not self.client.is_closed

    async def close(self):
        self.started = False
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
            created = max(timestamp_ms((token.get('firstPool') or {}).get('createdAt')),
                          timestamp_ms(token.get('graduatedAt')))
            if created:
                tokens[token['id']] = created
        if not tokens:
            raise ValueError('No usable Jupiter pool timestamps')
        return tokens

    async def pools(self, mints):
        found = {}
        for offset in range(0, len(mints), BATCH):
            batch = mints[offset:offset+BATCH]
            for pool in await self.api.solana_tokens(batch):
                addr = pool.get('pairAddress')
                created = pool.get('pairCreatedAt')
                if (pool.get('chainId') == 'solana' and valid_pool('solana', addr)
                        and (pool.get('baseToken') or {}).get('address') in batch
                        and number(created) and created > 0):
                    found[addr] = pool
        if mints and not found:
            raise ValueError('No matching DEX Screener pools returned')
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

    async def discover(self, *, wait_for_all=True):
        views = self.views
        if not self.active:
            return []
        try:
            # Revisit new mints after indexing and as volume builds. Bound work
            # per pass so discovery cannot monopolize the shared quote limiter.
            seeds = await self.tokens('recent')
            for window in views:
                seeds.update(await self.tokens('toptraded/' + window))
            if views is not self.views:
                return []
            now = now_ms()
            self.pending = {k: v for k, v in self.pending.items() if now - v[0] <= 3_600_000}
            for mint, created in seeds.items():
                if 0 <= now - created <= DAY:
                    previous = self.pending.get(mint)
                    if not previous or previous[0] < created:
                        self.pending[mint] = (created, 0)
            due = sorted((k for k, (_, at) in self.pending.items() if at <= now),
                         key=lambda k: self.pending[k][1])[:12 * BATCH]
            if not due:
                # The recent list can be identical on consecutive reads.
                due = list(self.pending)[:BATCH]
            if not due:
                raise ValueError('No recent Solana mints available')
            pools = await self.pools(due)
            if views is not self.views:
                return []
            now = now_ms()
            for mint in due:
                created, _ = self.pending[mint]
                self.pending[mint] = (created, now + (30_000 if now - created <= 300_000 else 180_000))
            rows = []
            for name, rule in self.filters.items():
                matches = []
                for pool in pools:
                    liquidity = (pool.get('liquidity') or {}).get('usd')
                    volume = (pool.get('volume') or {}).get(VOLUME_KEY[name])
                    if (0 <= now - pool['pairCreatedAt'] <= rule['max_age_ms']
                            and number(liquidity) and liquidity >= rule['minimum_liquidity']
                            and number(volume) and volume >= rule['minimum_volumes'][name]):
                        matches.append(dict(self.row(pool), view=name, seen_at=now))
                self.success(views[name], len(matches), now)
                rows.extend(matches)
            return rows
        except Exception as exc:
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
        feeds = {**views, 'trending': self.trending_health()}
        warnings = {'view_' + k: v['last_error'] for k, v in feeds.items() if v['last_error']}
        return dict(live=self.is_connected() and all(v['state'] in ('healthy', 'empty') for v in feeds.values()),
                    views=views, warnings=warnings, browser_restarts=0,
                    coverage='Jupiter recent and top-traded tokens with DEX Screener pool filters. '
                             'Trending uses Jupiter rankings. Feed limits and indexing can omit pools.')
