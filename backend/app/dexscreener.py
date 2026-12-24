import asyncio
import logging
import random
from collections import deque
from contextlib import suppress
from contextvars import ContextVar
from datetime import timezone
from email.utils import parsedate_to_datetime
from time import monotonic
import re
from typing import Optional
from urllib.parse import parse_qsl, quote, urlsplit

import httpx
from playwright.async_api import TimeoutError as PlaywrightTimeoutError, async_playwright

from .db import MARKET_BATCH_SIZE, TRENDING_24H, now_ms
from .config import Settings
from .browser_runtime import ensure_local_chrome
from .providers.quote_budget import PoolCache, QuoteBudget


logger = logging.getLogger(__name__)
PAIR_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
DOM_PAIR_ID_PATTERN = r"[A-Za-z0-9]{32,44}"
DOM_PAIR_ID = re.compile(rf"^{DOM_PAIR_ID_PATTERN}$")
CHAIN_ID = re.compile(r'^[a-z0-9][a-z0-9-]{0,63}$')
POOL_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:~-]{1,199}$')
TRENDING_INTERVAL = 60
DISCOVERY_PROBE_INTERVAL = 5
DISCOVERY_READY_GRACE_MS = 30_000
TRENDING_URL = 'https://dexscreener.com/solana?rankBy=trendingScoreH24&order=desc&maxAge=24'


def valid_pool(chain, address, *, url_identifier=False):
    pattern = DOM_PAIR_ID if chain == 'solana' and url_identifier else PAIR_ADDRESS if chain == 'solana' else POOL_ID
    return isinstance(chain, str) and CHAIN_ID.fullmatch(chain) and isinstance(address, str) and pattern.fullmatch(address)


def discovery_url_key(url, *, ignore_chains=False):
    parsed = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parsed.query) if not (ignore_chains and key == 'chainIds')]
    return parsed.scheme, parsed.netloc, parsed.path.rstrip('/'), tuple(sorted(query)), parsed.fragment


class FirstCandleUnavailable(RuntimeError):
    pass


class DiscoveryPageError(RuntimeError):
    def __init__(self, status: int, retry_after: str = '0'):
        super().__init__(f'Dexscreener page HTTP {status}')
        self.status = status
        self.blocked = status in (403, 429)
        try:
            self.cooldown = max(0, int(retry_after))
        except ValueError:
            try:
                deadline = parsedate_to_datetime(retry_after)
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=timezone.utc)
                self.cooldown = max(0, deadline.timestamp() - now_ms() / 1000)
            except (ValueError, OverflowError):
                self.cooldown = 0


class DiscoveryChallenge(RuntimeError):
    pass


class DiscoveryNotReady(RuntimeError):
    pass


class RateLimiter:
    def __init__(self, requests_per_second: float):
        self.spacing = 1 / requests_per_second
        self.next_at = 0.0
        self.lock = asyncio.Lock()

    async def wait(self):
        loop = asyncio.get_running_loop()
        async with self.lock:
            delay = self.next_at - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
            self.next_at = loop.time() + self.spacing


class MarketQuote(dict):
    """Keep the provider observation time through intake cache reuse, outside JSON."""
    def __init__(self, pool, asof):
        super().__init__(pool)
        self.asof = asof


class PairQuotes(list):
    def __init__(self, pairs, cache_seconds):
        super().__init__(pairs)
        self.cache_seconds = cache_seconds


def remaining_cache_seconds(headers):
    directives = {}
    for field in headers.get('cache-control', '').lower().split(','):
        name, _, value = field.strip().partition('=')
        directives[name] = value.strip('"')
    if 'no-cache' in directives or 'no-store' in directives:
        return 0
    try:
        max_age = int(directives.get('s-maxage', directives.get('max-age', 0)))
        return max(0, max_age - max(0, int(headers.get('age', 0))))
    except ValueError:
        return 0


_monitoring_request = ContextVar('monitoring_request', default=False)


class PublicApi:
    def __init__(self, settings: Settings):
        # All lanes share this 300 requests/minute ceiling.
        self.request_rate = min(settings.api_rate, 5)
        self.limiter = RateLimiter(self.request_rate)
        self.budget = QuoteBudget() if settings.scanner_source == 'jupiter' else None
        self.cache = PoolCache() if self.budget else None
        self.other_requests = deque()
        self.blocked_until = 0
        self.client = httpx.AsyncClient(base_url="https://api.dexscreener.com", timeout=12)

    async def close(self):
        await self.client.aclose()

    def usage(self):
        return dict(self.budget.usage(), cache_hits=self.cache.hits, total_limit=self.request_rate * 60) if self.budget else {}

    def check_cooldown(self):
        if self.blocked_until > asyncio.get_running_loop().time():
            raise RuntimeError("Dexscreener request cooldown; retrying automatically")

    async def _get(self, path, params=None, *, with_cache=False, lane='metadata'):
        if self.budget:
            await self.budget.wait('monitoring' if _monitoring_request.get() else lane,
                                   self.limiter, self.check_cooldown)
        else:
            await self.limiter.wait()
            self.check_cooldown()
        loop = asyncio.get_running_loop()
        if not _monitoring_request.get():
            self.prune_other_requests()
            self.other_requests.append(monotonic())
        response = await self.client.get(path, params=params)
        if response.status_code == 429:
            if self.budget:
                self.budget.limited += 1
            try:
                delay = max(60, min(float(response.headers.get('retry-after', 60)), 3600))
            except ValueError:
                delay = 60
            self.blocked_until = max(self.blocked_until, loop.time() + delay)
            raise RuntimeError("Dexscreener rate limit; all quote requests paused")
        if response.status_code >= 500:
            self.blocked_until = max(self.blocked_until, loop.time() + 15)
        response.raise_for_status()
        data = response.json()
        if with_cache or lane == 'discovery':
            pools = data.get('pairs') if isinstance(data, dict) else data
            if isinstance(pools, list):
                try:
                    age = max(0, int(response.headers.get('age', 0)))
                except ValueError:
                    age = 0
                asof = now_ms() // 1000 * 1000 - age * 1000
                for index, pool in enumerate(pools):
                    if isinstance(pool, dict):
                        pools[index] = MarketQuote(pool, asof)
        return (data, remaining_cache_seconds(response.headers)) if with_cache else data

    def prune_other_requests(self):
        cutoff = monotonic() - 10
        while self.other_requests and self.other_requests[0] <= cutoff:
            self.other_requests.popleft()

    def monitoring_rate(self):
        self.prune_other_requests()
        return max(self.request_rate / 20, self.request_rate - len(self.other_requests) / 10)

    async def monitored_pairs(self, chain, addresses):
        token = _monitoring_request.set(True)
        try:
            return await self.pairs(chain, addresses)
        finally:
            _monitoring_request.reset(token)

    async def pairs(self, chain: str, addresses: list[str]) -> list[dict]:
        if not addresses:
            return []
        if len(addresses) > MARKET_BATCH_SIZE:
            raise ValueError(f"Pair batches must contain at most {MARKET_BATCH_SIZE} addresses")
        if not CHAIN_ID.fullmatch(chain) or any(not POOL_ID.fullmatch(address) for address in addresses):
            raise ValueError('Invalid chain or pool identifier')
        path = f"/latest/dex/pairs/{chain}/{','.join(quote(address, safe='') for address in addresses)}"
        data, cache_seconds = await self._get(path, with_cache=True)
        quotes = PairQuotes((p for p in data.get("pairs") or [] if p.get('chainId') == chain), cache_seconds)
        if self.cache:
            for pool in quotes:
                if pool.get('pairAddress') in addresses:
                    self.cache.remember(pool, valid_pool)
        return quotes

    async def solana_tokens(self, mints):
        if not 1 <= len(mints) <= 30 or any(not valid_pool('solana', mint) for mint in mints):
            raise ValueError('Expected 1 to 30 Solana mints')
        data = await self._get('/tokens/v1/solana/' + ','.join(mints), lane='discovery')
        if not isinstance(data, list) or not all(isinstance(pool, dict) for pool in data):
            raise ValueError('Invalid DEX Screener token response')
        if self.cache:
            for pool in data:
                if isinstance(pool.get('baseToken'), dict) and pool['baseToken'].get('address') in mints:
                    self.cache.remember(pool, valid_pool)
        return data

    async def search_pair(self, discovery_key: str, *, url_identifier: bool = False, chain: str = 'solana') -> Optional[dict]:
        data = await self._get("/latest/dex/search", {"q": discovery_key})
        matches = [item for item in data.get('pairs') or []
                   if item.get('chainId') == chain and valid_pool(chain, item.get('pairAddress', ''))
                   and (item['pairAddress'].lower() == discovery_key.lower() if url_identifier else item['pairAddress'] == discovery_key)]
        unique = {item['pairAddress']: item for item in matches}
        return next(iter(unique.values())) if len(unique) == 1 else None



class BrowserSource:
    """Read the filtered screeners for the selected chains."""

    EXTRACT_ROWS = r"""() => {
      const anchors = [...new Set([
        ...document.querySelectorAll('a[data-selector="table-row"]'),
        ...[...document.querySelectorAll('[data-selector="table-row-wrapper"]')].map(el => el.closest('a'))
      ].filter(Boolean))];
      const rows = [], seen = new Set();
      let rejected = 0, duplicates = 0;
      for (const anchor of anchors) {
        const match = new URL(anchor.href).pathname.match(/^\/([a-z0-9-]+)\/([^/]+)\/?$/);
        const symbol = anchor.querySelector('[data-selector="base-token-symbol"]');
        if (!match || !symbol || !anchor.querySelector('[data-cell="pairAge"]')) { rejected++; continue; }
        const address = decodeURIComponent(match[2]);
        const key = match[1] + '/' + address;
        if (seen.has(key)) { duplicates++; continue; }
        seen.add(key);
        rows.push({chain: match[1], address, symbol: symbol.textContent.trim().slice(0,40)});
      }
      const text = document.body?.innerText ?? '';
      const empty = /no pairs found|no results found|no matching pairs|nothing to see here\.{3}/i.test(text);
      return {rows, empty, dom_rows: anchors.length, rejected_rows: rejected, duplicate_rows: duplicates,
              signature: anchors.map(a => [a.getAttribute('href'),
                ...[...a.querySelectorAll('[data-cell="price"],[data-cell="volume"],[data-cell="buys"],[data-cell="sells"]')]
                  .map(cell => cell.textContent)].join('|')).join('\n')};
    }"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.playwright = self.cdp_browser = self.context = None
        self.pages = {}
        self.reads = {}
        self.owned_pages = set()
        self.dom_rows = self.rejected_rows = self.duplicate_rows = 0
        self.restart_count = 0
        self.starts = 0
        self.views = {view: {'url': url, 'state': 'starting', 'last_successful_read': None,
                            'last_activity_at': None, 'last_error': None, 'rows': 0,
                            'new_observations': 0, 'filters_verified': False,
                            'next_retry_at': 0, 'probe_during_cooldown': False,
                            'failures': 0, 'last_navigation_at': 0}
                      for view, url in settings.discovery_views.items()}
        self.signatures = {}
        self.trending = {**next(iter(self.views.values())), 'url': TRENDING_URL}
        self.trending_page = None
        self.watched_chains = None

    def set_watched_chains(self, chains):
        chains = tuple(sorted(set(chains)))
        if chains == self.watched_chains:
            return
        self.watched_chains = chains
        for view, task in tuple(self.reads.items()):
            if task.done():
                self.reads.pop(view)
            else:
                task.cancel()
        # Replace state rather than mutating it: an older in-flight page read
        # must not mark the new selection as verified or overwrite its health.
        for view, state in list(self.views.items()):
            url = self.settings.discovery_url_for(chains, view)
            blocked = state['next_retry_at'] > now_ms() and (
                state['state'] in ('blocked', 'paused') or state['probe_during_cooldown'])
            self.views[view] = {**state, 'url': url or state['url'],
                                'state': ('blocked' if blocked else 'starting') if chains else 'paused',
                                'filters_verified': False, 'rows': 0, 'new_observations': 0,
                                'last_successful_read': None, 'last_activity_at': None,
                                'last_error': state['last_error'] if blocked else None,
                                'next_retry_at': state['next_retry_at'] if blocked else 0, 'failures': 0,
                                'last_navigation_at': now_ms(),
                                'reload_pending': blocked and state.get('reload_pending', False)}
            self.signatures.pop(view, None)
        self.dom_rows = self.rejected_rows = self.duplicate_rows = 0

    async def start(self):
        started_local_chrome = False
        if self.settings.browser_cdp_url:
            started_local_chrome = await ensure_local_chrome(self.settings)
        self.playwright = await async_playwright().start()
        if self.settings.browser_cdp_url:
            self.cdp_browser = await self.playwright.chromium.connect_over_cdp(self.settings.browser_cdp_url, timeout=15000)
            self.context = self.cdp_browser.contexts[0]
        else:
            options = {'headless': self.settings.browser_headless, 'viewport': {'width': 1440, 'height': 900}}
            if self.settings.browser_channel:
                options['channel'] = self.settings.browser_channel
            self.context = await self.playwright.chromium.launch_persistent_context(str(self.settings.browser_profile_path), **options)
        self.restart_count += bool(self.starts)
        self.starts += 1
        # Chrome may normalize the trailing slash or reorder query parameters.
        # Match only configured discovery URLs; leave other Dexscreener tabs alone.
        def url_key(url):
            return discovery_url_key(url, ignore_chains=True)
        known_urls = {url_key(url) for url in (self.settings.discovery_url, *self.settings.legacy_discovery_urls,
                                               *(state['url'] for state in self.views.values()))}
        legacy_urls = known_urls - {url_key(state['url']) for state in self.views.values()}
        for view, health in self.views.items():
            url = health['url']
            page = next((p for p in self.context.pages if url_key(p.url) == url_key(url) and p not in self.pages.values()), None)
            if not page:
                page = next((p for p in self.context.pages if url_key(p.url) in legacy_urls and p not in self.pages.values()), None)
            if not page:
                page = next((p for p in self.context.pages if p.url == 'about:blank' and p not in self.pages.values()), None)
                if not page:
                    page = await self.context.new_page()
                self.owned_pages.add(page)
            self.pages[view] = page
            health.update(filters_verified=False, last_navigation_at=now_ms())
            if health['next_retry_at'] <= now_ms():
                health.update(state='starting', last_error=None, next_retry_at=0)
        for page in tuple(self.context.pages):
            if page not in self.pages.values() and (url_key(page.url) in known_urls or (started_local_chrome and page.url == 'about:blank')):
                await page.close()
        logger.info('PLAYWRIGHT_READY mode=%s views=%s', 'attached' if self.cdp_browser else 'managed', len(self.pages))

    def is_connected(self):
        if self.cdp_browser:
            return self.cdp_browser.is_connected()
        return bool(self.context and any(not p.is_closed() for p in self.pages.values()))

    async def close(self):
        for task in self.reads.values():
            task.cancel()
        await asyncio.gather(*self.reads.values(), return_exceptions=True)
        self.reads.clear()
        # Attached tabs belong to the user's session. Disconnect without closing
        # them so restarts can reuse the same discovery tab.
        if self.context and not self.cdp_browser:
            with suppress(Exception):
                await asyncio.wait_for(self.context.close(), 5)
        if self.playwright:
            with suppress(Exception):
                await asyncio.wait_for(self.playwright.stop(), 5)
        self.context = self.cdp_browser = self.playwright = None
        self.pages.clear()
        self.owned_pages.clear()
        self.trending_page = None
        self.signatures.pop(TRENDING_24H, None)

    async def _navigate(self, page, health):
        health.update(last_navigation_at=now_ms(), filters_verified=False)
        response = await page.goto(health['url'], wait_until='domcontentloaded', timeout=30000)
        self._check_response(response)
        health['reload_pending'] = False

    @staticmethod
    def _check_response(response):
        if response and response.status >= 400:
            raise DiscoveryPageError(response.status, response.headers.get('retry-after', '0'))

    @staticmethod
    def _matches_view(page, health):
        return discovery_url_key(page.url) == discovery_url_key(health['url'])

    async def _read_results(self, page, health):
        title = (await asyncio.wait_for(page.title(), timeout=5)).lower()
        if 'just a moment' in title or 'attention required' in title:
            raise DiscoveryChallenge('Dexscreener browser challenge')
        result = await asyncio.wait_for(page.evaluate(self.EXTRACT_ROWS), timeout=15)
        if not self._matches_view(page, health):
            raise RuntimeError('Discovery tab URL does not match the configured filters')
        if not isinstance(result, dict) or not isinstance(result.get('rows'), list):
            raise RuntimeError('Discovery parser schema changed')
        if result.get('rejected_rows'):
            raise RuntimeError('Some result rows could not be parsed; discovery structure changed')
        if not result['rows'] and not result.get('empty'):
            raise DiscoveryNotReady('No result rows or explicit empty-results state; parser or page may be unavailable')
        return result

    @staticmethod
    def _still_starting(health, exc):
        return (health['state'] == 'starting'
                and now_ms() - health['last_navigation_at'] < DISCOVERY_READY_GRACE_MS
                and isinstance(exc, (DiscoveryNotReady, asyncio.TimeoutError, PlaywrightTimeoutError)))

    @staticmethod
    def _record_block(health, exc, *, jitter=0):
        if not (isinstance(exc, DiscoveryChallenge) or isinstance(exc, DiscoveryPageError) and exc.blocked):
            return False
        health.update(state='blocked', filters_verified=False, last_error=str(exc),
                      next_retry_at=now_ms() + int((max(300, getattr(exc, 'cooldown', 0)) + jitter) * 1000),
                      probe_during_cooldown=getattr(exc, 'status', None) != 429,
                      reload_pending=isinstance(exc, DiscoveryPageError))
        return True

    @staticmethod
    def _keep_cooldown(health, exc):
        # A blocked tab can be checked in place, but probing never extends the
        # deadline or triggers another page request. Leave a challenge visible.
        if isinstance(exc, DiscoveryChallenge):
            health.update(state='blocked', filters_verified=False, last_error=str(exc), reload_pending=False)

    def trending_interval(self):
        if self.watched_chains is None or 'solana' in self.watched_chains:
            state = self.trending
            if state['state'] == 'starting' or (state['state'] == 'blocked' and state['probe_during_cooldown']):
                return DISCOVERY_PROBE_INTERVAL
        return TRENDING_INTERVAL

    async def discover_trending(self):
        if not self.context or (self.watched_chains is not None and 'solana' not in self.watched_chains):
            return []
        context = self.context
        health = self.trending
        cooling = now_ms() < health['next_retry_at']
        if cooling and not health['probe_during_cooldown']:
            return []
        try:
            page = self.trending_page
            if not page or page.is_closed():
                page = next((p for p in context.pages if discovery_url_key(p.url) == discovery_url_key(TRENDING_URL)), None)
                if not page and cooling:
                    return []
                self.trending_page = page = page or await context.new_page()
                health['last_navigation_at'] = now_ms()
            if cooling and not self._matches_view(page, health):
                return []
            if not cooling and (not self._matches_view(page, health) or health.get('reload_pending')):
                await self._navigate(page, health)
            result = await self._read_results(page, health)
            rows = result['rows']
            if any(row['chain'] != 'solana' or not valid_pool('solana', row['address'], url_identifier=True) for row in rows):
                raise RuntimeError('Trending returned an invalid Solana pool identifier')
            if self.context is not context:
                return []
            timestamp = now_ms()
            if health['state'] == 'blocked' or result['signature'] != self.signatures.get(TRENDING_24H):
                self.signatures[TRENDING_24H] = result['signature']
                health['last_activity_at'] = timestamp
            idle_since = max(health['last_activity_at'] or 0, health['last_navigation_at'])
            health.update(state='healthy' if rows else 'empty', rows=len(rows), last_successful_read=timestamp,
                          last_error=None, failures=0, next_retry_at=health['next_retry_at'] if cooling else 0,
                          reload_pending=timestamp - idle_since >= 300000)
            return rows
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if cooling:
                self._keep_cooldown(health, exc)
                return []
            if self._still_starting(health, exc):
                return []
            health['failures'] += 1
            if not self._record_block(health, exc):
                delay = max(TRENDING_INTERVAL, getattr(exc, 'cooldown', 0))
                health.update(state='error', last_error=str(exc)[:300], probe_during_cooldown=False,
                              next_retry_at=now_ms() + int(delay * 1000), reload_pending=True)
            logger.warning('TRENDING_DISCOVERY_ERROR error=%s', exc)
            return []

    def trending_health(self):
        state = dict(self.trending)
        if self.watched_chains is not None and 'solana' not in self.watched_chains:
            state['state'] = 'paused'
        elif state['state'] in ('healthy', 'empty') and (
                not self.trending_page or self.trending_page.is_closed()
                or now_ms() - state['last_successful_read'] > TRENDING_INTERVAL * 3000):
            state['state'] = 'stale'
        return state

    async def _validate_filters(self, page, view):
        health = self.views[view]
        expected = self.settings.validate_discovery_url(view, health['url'])
        await page.get_by_role('button', name=re.compile(r'^Filters')).click(timeout=10000)
        dialog = page.get_by_role('dialog')
        try:
            read_inputs = """el => {
              let parent = el.parentElement;
              while(parent && !parent.querySelector('input')) parent=parent.parentElement;
              return parent ? [...parent.querySelectorAll('input')].map(i=>i.value.replaceAll(',','')) : [];
            }"""
            age = await dialog.get_by_text('Pair Age', exact=True).evaluate(read_inputs)
            unit = await dialog.locator('select[name="pairAgeUnit"]').input_value()
            liquidity = await dialog.get_by_text('Liquidity', exact=True).evaluate(read_inputs)
            multiplier = {'minutes': 60000, 'hours': 3600000, 'days': 86400000}.get(unit, 0)
            if (len(age) != 2 or age[0] or round(float(age[1] or 0) * multiplier) != expected['max_age_ms']
                    or len(liquidity) != 2 or float(liquidity[0] or 0) != expected['minimum_liquidity'] or liquidity[1]):
                raise RuntimeError('Effective screener filters do not match configured age or minimum liquidity')
            for window in ('5m', '1h'):
                minimum = expected['minimum_volumes'].get(window, 0)
                await dialog.get_by_role('button', name=re.compile('^' + window.upper())).click(timeout=5000)
                volume = await dialog.get_by_text(window.upper() + ' volume', exact=True).evaluate(read_inputs)
                if len(volume) != 2 or float(volume[0] or 0) != minimum or volume[1]:
                    raise RuntimeError(f'Effective {window} volume filter does not match the {view} discovery view')
        finally:
            # The site may dismiss the dialog during a live rerender. Keep the
            # validation exception, if any, instead of replacing it with Close.
            with suppress(Exception):
                await dialog.get_by_role('button', name='Close', exact=True).click(timeout=1500)
        health['filters_verified'] = True

    async def _read_view(self, view):
        health = self.views[view]
        cooling = now_ms() < health['next_retry_at']
        if cooling and not health['probe_during_cooldown']:
            return []
        try:
            page = self.pages.get(view)
            if not page or page.is_closed():
                if cooling:
                    return []
                self.owned_pages = {p for p in self.owned_pages if not p.is_closed()}
                page = await self.context.new_page()
                self.owned_pages.add(page)
                self.pages[view] = page
                health.update(state='starting', filters_verified=False)
            if cooling and not self._matches_view(page, health):
                return []
            if not cooling and (not self._matches_view(page, health) or health.get('reload_pending')):
                await self._navigate(page, health)
            result = await self._read_results(page, health)
            if health is not self.views[view]:
                return []
            if not health['filters_verified'] or health['state'] == 'blocked':
                await self._validate_filters(page, view)
                result = await self._read_results(page, health)
            if health is not self.views[view] or self.watched_chains == ():
                return []
            timestamp = now_ms()
            expected_chains = self.settings.validate_discovery_url(view, health['url'])['chains']
            if expected_chains is not None and any(row.get('chain') not in expected_chains for row in result['rows']):
                raise RuntimeError('Discovery results do not match the selected chain filter')
            if any(not valid_pool(row.get('chain'), row.get('address'), url_identifier=True) for row in result['rows']):
                raise RuntimeError('Discovery returned an invalid chain or pool identifier')
            signature = result.get('signature', '')
            if health['state'] == 'blocked' or signature != self.signatures.get(view):
                health['last_activity_at'] = timestamp
                self.signatures[view] = signature
            inactivity = timestamp - (health['last_activity_at'] or health['last_navigation_at'] or timestamp)
            # A quiet empty view is valid. Revalidate it gently after five minutes.
            needs_refresh = ((bool(result['rows']) and inactivity > max(120000, self.settings.discovery_interval*3000))
                             or (result.get('empty') and timestamp - health['last_navigation_at'] > 300000))
            if needs_refresh and not cooling and health['state'] != 'blocked':
                health['state'] = 'stale'
                health['filters_verified'] = False
                response = await page.reload(wait_until='domcontentloaded', timeout=30000)
                health['last_navigation_at'] = now_ms()
                self._check_response(response)
                return []
            health.update(state='healthy' if result['rows'] else 'empty', last_successful_read=timestamp,
                          last_error=None, rows=len(result['rows']), failures=0, reload_pending=False,
                          next_retry_at=health['next_retry_at'] if cooling else 0)
            return [{**row, 'view': view, 'seen_at': timestamp} for row in result['rows']]
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if cooling:
                self._keep_cooldown(health, exc)
                return []
            if self._still_starting(health, exc):
                return []
            health['failures'] += 1
            jitter = random.random() * 3
            if not self._record_block(health, exc, jitter=jitter):
                delay = max(2 ** min(health['failures'], 8), getattr(exc, 'cooldown', 0))
                health.update(state='error', last_error=str(exc)[:300], probe_during_cooldown=False,
                              next_retry_at=now_ms() + int((delay + jitter) * 1000))
                if health['failures'] >= 3:
                    health.update(filters_verified=False, reload_pending=True)
            logger.warning('DISCOVERY_VIEW_ERROR view=%s error=%s', view, exc)
            return []

    async def discover(self, *, wait_for_all=True):
        if self.watched_chains == ():
            return []
        if not self.context:
            raise RuntimeError('Discovery browser is closed')
        for view in self.views:
            if view not in self.reads:
                self.reads[view] = asyncio.create_task(self._read_view(view))
        # Production intake can ingest a healthy tab while its sibling is navigating.
        await asyncio.wait(self.reads.values(), timeout=None if wait_for_all else 1)
        rows = []
        for view, task in tuple(self.reads.items()):
            if task.done():
                del self.reads[view]
                if not task.cancelled():
                    rows.extend(task.result())
        self.dom_rows = sum(v['rows'] for v in self.views.values())
        self.duplicate_rows = len(rows) - len({(row['chain'], row['address']) for row in rows})
        return rows

    def health(self):
        timestamp = now_ms()
        views = {}
        for view, health in self.views.items():
            state = dict(health)
            page = self.pages.get(view)
            if state['state'] in ('healthy','empty') and (not page or page.is_closed() or not state['filters_verified']):
                state['state'] = 'stale'
            if state['state'] in ('healthy','empty') and timestamp - (state['last_successful_read'] or 0) > self.settings.discovery_interval * 3000:
                state['state'] = 'stale'
            views[view] = state
        return {'live': self.is_connected() and all(v['state'] in ('healthy','empty') for v in views.values()),
                'views': views, 'browser_restarts': self.restart_count,
                'warnings': {'view_' + view: v['last_error'] or 'Discovery view stale'
                             for view,v in views.items() if v['state'] not in ('healthy','empty','starting','paused')},
                'coverage': 'Loaded rows for selected chains only; ranking, indexing and result limits may omit qualifiers'}
