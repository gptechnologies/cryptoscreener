"""Historical candle provider, independent of pool discovery and browser health."""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
import math
import time

import httpx

from .budget import Budget, Deferred
from ..candles import Candle
from ..db import now_ms
from ..mini_chart import archive_bars
from ..dexscreener import FirstCandleUnavailable

# Dexscreener chain IDs that differ from GeckoTerminal's network IDs.
# Other chains use their own ID; unavailable networks remain explicitly unverified.
GECKO_NETWORKS = {
    'ethereum': 'eth', 'polygon': 'polygon_pos', 'avalanche': 'avax',
    'cronos': 'cro', 'fantom': 'ftm', 'moonriver': 'movr', 'moonbeam': 'glmr',
    'harmony': 'one', 'iotex': 'iotx', 'telos': 'tlos', 'astar': 'astr',
    'conflux': 'cfx', 'bittorrent': 'bttc', 'ethereumclassic': 'ethereum_classic',
    'sui': 'sui-network', 'starknet': 'starknet-alpha', 'sei': 'sei-network',
    'hedera': 'hedera-hashgraph', 'zora': 'zora-network', 'chiliz': 'chiliz-chain',
    'manta': 'manta-pacific', 'lightlink': 'lightlink-phoenix',
    'immutablezkevm': 'immutable-zkevm', 'merlinchain': 'merlin-chain',
    'map': 'map-protocol', 'bitkub': 'bitkub_chain', 'platon': 'platon_network',
}


class CachedResponse(dict):
    """Already processed at dispatch. A cache hit cannot finalize an open candle."""


class CandleProvider:
    @staticmethod
    def network(pair):
        chain = pair.get('chain', 'solana')
        return GECKO_NETWORKS.get(chain, chain)

    def __init__(self, settings, db, *, provider=None):
        self.settings, self.db = settings, db
        self.budget = Budget(db)
        self.closed_windows = OrderedDict()
        self.window_hits = 0
        self.provider = provider or ('coingecko' if settings.candle_provider == 'coingecko' else 'gecko')
        self.paid_candles = self.provider == 'coingecko'
        if self.paid_candles:
            self.candle_source = 'CoinGecko Pro'
            self.configured_rpm = settings.coingecko_requests_per_minute
            base_url = 'https://pro-api.coingecko.com/api/v3/onchain'
            headers = {'x-cg-pro-api-key': settings.coingecko_api_key}
        elif self.provider == 'coingecko_demo':
            self.candle_source = 'CoinGecko Demo'
            self.configured_rpm = 100
            base_url = 'https://api.coingecko.com/api/v3/onchain'
            headers = {'x-cg-demo-api-key': settings.coingecko_demo_api_key}
        else:
            self.candle_source = 'GeckoTerminal'
            self.configured_rpm = settings.gecko_requests_per_minute
            if settings.scanner_source == 'jupiter':
                self.configured_rpm = min(5, self.configured_rpm)
            base_url = 'https://api.geckoterminal.com/api/v2'
            headers = {}
        self.client = httpx.AsyncClient(base_url=base_url, headers=headers, timeout=15)

    def month_end(self, now):
        current = datetime.fromtimestamp(now, timezone.utc)
        return datetime(current.year + (current.month == 12), current.month % 12 + 1, 1,
                        tzinfo=timezone.utc).timestamp()

    def watchlist_delay(self):
        now = time.time()
        if self.provider == 'coingecko_demo':
            month = self.budget.periods()[1]
            if self.budget.used(self.provider, month) >= self.settings.coingecko_demo_monthly_requests:
                return self.month_end(now) - now
        else:
            # Keep most of any configured budget available to the core scanner.
            remaining = self.budget.remaining(self.provider, self.settings.candle_daily_requests,
                                              self.settings.candle_monthly_requests)
            reserve = min(100, max(1, min(self.settings.candle_daily_requests, self.settings.candle_monthly_requests) // 10))
            if remaining <= reserve:
                return 60
            recent = self.db.conn.execute('SELECT MIN(sent_at), COUNT(*) FROM gecko_recent_requests WHERE sent_at>?',
                                          (now - 60,)).fetchone()
            if recent[1] >= 10:
                return max(.1, 60 - (now - recent[0]))
        return max(0, *(self.budget.state(self.provider + ':' + key) - now
                        for key in ('blocked', 'next', 'watchlist:next')))

    def watchlist_rpm(self, rpm):
        if self.provider != 'coingecko_demo':
            return min(10, rpm)
        now = time.time()
        month = self.budget.periods()[1]
        credits = self.settings.coingecko_demo_monthly_requests - self.budget.used(self.provider, month)
        # Dispatch across the remainder of the UTC month, never above the per-minute limit.
        return min(rpm, 60 * credits / max(1, self.month_end(now) - now))

    def minute_path(self, pair):
        return '/networks/' + self.network(pair) + '/pools/' + pair['pair_address'] + '/ohlcv/minute'

    async def recent_watchlist_candles(self, pair):
        params = {'aggregate': 1, 'limit': 61 if pair.get('trending') else 60, 'currency': 'usd', 'include_empty_intervals': 'true',
                  'token': pair['token_address'] or 'base'}
        data = await self.get(self.minute_path(pair), params, 'watchlist')
        return self.decode(data)

    async def close(self):
        await self.client.aclose()

    async def get(self, path, params, lane, cache_seconds=0):
        key = self.provider + ':' + path + '?' + json.dumps(params, sort_keys=True)
        cached = self.db.conn.execute('SELECT payload FROM candle_cache WHERE key=? AND expires>?', (key, time.time())).fetchone()
        if cached:
            return CachedResponse(json.loads(cached[0]))
        rpm = self.effective_rpm()
        if lane == 'watchlist':
            delay = self.watchlist_delay()
            if delay > 0:
                raise Deferred('Waiting for spare candle capacity', delay)
            lane_rpm = self.watchlist_rpm(rpm)
        else:
            if self.budget.remaining(self.provider, self.settings.candle_daily_requests, self.settings.candle_monthly_requests) <= 0:
                raise Deferred(self.candle_source + ' request budget reached; waiting for next UTC period', 60)
            lane_rpm = self.lane_rates()[lane]
        self.budget.admit_request(self.provider, rpm, lane, lane_rpm)
        if self.provider == 'gecko':
            now = time.time()
            with self.db.transaction():
                self.db.conn.execute('DELETE FROM gecko_recent_requests WHERE sent_at<=?', (now - 60,))
                self.db.conn.execute('INSERT INTO gecko_recent_requests(sent_at) VALUES (?)', (now,))
        try:
            response = await self.client.get(path, params=params)
        except httpx.HTTPError:
            raise RuntimeError(self.candle_source + ' request failed; retrying') from None
        if response.status_code == 429:
            try:
                seconds = max(60, min(float(response.headers.get('retry-after', 60)), 3600))
            except ValueError:
                seconds = 60
            self.budget.set_state(self.provider + ':blocked', time.time() + seconds)
            self.budget.set_state(self.provider + ':rpm', max(2, rpm / 2))
            self.budget.set_state(self.provider + ':rate_changed', time.time())
            raise Deferred(self.candle_source + ' rate limited; all candle requests paused', seconds)
        if self.provider == 'coingecko_demo' and response.status_code in (401, 402, 403):
            self.budget.set_state(self.provider + ':blocked', time.time() + 3600)
            raise Deferred('CoinGecko Demo key or credit allowance unavailable', 3600)
        if response.status_code == 404:
            raise Deferred('Pool is not indexed by ' + self.candle_source + ' yet', 120)
        if response.status_code >= 500:
            self.budget.set_state(self.provider + ':blocked', time.time() + 30)
        if response.status_code != 200:
            raise RuntimeError(self.candle_source + ' HTTP ' + str(response.status_code))
        data = response.json()
        if time.time() - self.budget.state(self.provider + ':rate_changed') > 600 and rpm < self.configured_rpm:
            self.budget.set_state(self.provider + ':rpm', min(self.configured_rpm, rpm + 1))
            self.budget.set_state(self.provider + ':rate_changed', time.time())
        if cache_seconds:
            with self.db.conn:
                self.db.conn.execute('INSERT INTO candle_cache VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload,expires=excluded.expires', (key, json.dumps(data), time.time() + cache_seconds))
                self.db.conn.execute('DELETE FROM candle_cache WHERE expires<?', (time.time() - 86400,))
        return data

    def effective_rpm(self):
        return min(self.configured_rpm, self.budget.state(self.provider + ':rpm') or self.configured_rpm)

    def lane_rates(self):
        rpm = self.effective_rpm()
        # Qualification receives the former RVOL allocation; backfill keeps its reserve.
        return {'candidate': rpm * 11 / 12, 'backfill': rpm / 12}

    def request_delay(self, lane):
        """Schedule only when a lane can dispatch, avoiding thousands of quota retries."""
        if self.budget.remaining(self.provider, self.settings.candle_daily_requests, self.settings.candle_monthly_requests) <= 0:
            return 60
        return max(0, *(self.budget.state(self.provider + ':' + suffix) - time.time()
                        for suffix in ('blocked', 'next', lane + ':next')))

    @staticmethod
    def decode(data):
        rows = data.get('data', {}).get('attributes', {}).get('ohlcv_list')
        if not isinstance(rows, list):
            raise ValueError('Invalid pool candle response')
        result = {}
        for row in rows:
            if not isinstance(row, list) or len(row) != 6:
                raise ValueError('Invalid candle shape')
            values = [float(x) for x in row]
            if any(not math.isfinite(v) or v < 0 for v in values):
                raise ValueError('Invalid candle number')
            ts, op, hi, lo, cl, vol = values
            if ts != int(ts) or lo > min(op, cl) or hi < max(op, cl) or lo > hi:
                raise ValueError('Invalid candle OHLC')
            bar = Candle(int(ts) * 1000, op, hi, lo, cl, vol)
            if bar.timestamp_ms in result:
                raise ValueError('Duplicate candle timestamp')
            result[bar.timestamp_ms] = bar
        return sorted(result.values(), key=lambda b: b.timestamp_ms)

    async def candles(self, pair, resolution, lane, before=None):
        unit, aggregate = ('hour', 1) if resolution == 60 else ('minute', resolution)
        params = {'aggregate': aggregate, 'limit': 12, 'currency': 'usd',
                  'token': pair['token_address'], 'include_empty_intervals': 'true'}
        if before:
            params['before_timestamp'] = before
        path = '/networks/' + self.network(pair) + '/pools/' + pair['pair_address'] + '/ohlcv/' + unit
        return await self.archived_request(pair, path, params, lane, resolution)

    async def archived_request(self, pair, path, params, lane, minutes):
        requested = now_ms()
        data = await self.get(path, params, lane, 30)
        bars = self.decode(data)
        if not isinstance(data, CachedResponse):
            archive_bars(self.db, pair, minutes, bars, self.candle_source, requested)
        return bars

    @staticmethod
    def window_key(pair):
        return (pair.get('chain', 'solana'), pair['pair_address'], pair['token_address'], pair['pair_created_at'])

    def has_closed_bar(self, pair, resolution):
        return resolution in self.closed_windows.get(self.window_key(pair), {})

    async def load_closed_window(self, pair, minutes):
        """One UTC-aligned query. Cache only complete closed buckets for this exact pool."""
        created = pair['pair_created_at']
        first = created // 60000 * 60000
        end = (created // (minutes*60000) + 1) * minutes*60000
        params = {'aggregate': 1, 'limit': minutes, 'currency': 'usd', 'token': pair['token_address'],
                  'include_empty_intervals': 'true', 'before_timestamp': end // 1000}
        key = self.window_key(pair)
        bars = await self.archived_request(pair, self.minute_path(pair), params, 'candidate', 1)
        # If the window is incomplete the next lookup uses the original exact
        # endpoint, including when that request must wait for the next slot.
        self.closed_windows[key] = window = {}
        if len(self.closed_windows) > 1024:
            self.closed_windows.popitem(last=False)
        if any(b.timestamp_ms % 60000 or (b.timestamp_ms < first and b.volume_usd) for b in bars):
            return
        bars = [b for b in bars if first <= b.timestamp_ms < end]
        for size in (1, 5, 60):
            if size > minutes:
                break
            duration = size * 60000
            start = created // duration * duration
            group = [b for b in bars if b.timestamp_ms < start+duration]
            if [b.timestamp_ms for b in group] != list(range(first, start+duration, 60000)):
                break
            window[size] = Candle(start, group[0].open_usd, max(b.high_usd for b in group),
                                  min(b.low_usd for b in group), group[-1].close_usd,
                                  math.fsum(b.volume_usd for b in group))

    async def first_candle(self, pair, resolution):
        created = pair.get('pair_created_at')
        if not created:
            raise Deferred('Waiting for pool creation timestamp', 60)
        duration = resolution * 60000
        start = created // duration * duration
        end = start + duration
        if self.settings.scanner_source == 'jupiter' and self.provider == 'gecko':
            key = self.window_key(pair)
            if resolution == 1 and key not in self.closed_windows:
                for minutes in (60, 5):
                    close = (created // (minutes*60000) + 1) * minutes*60000
                    if now_ms() >= close + 60000:
                        await self.load_closed_window(pair, minutes)
                        break
            if self.has_closed_bar(pair, resolution):
                if resolution != 1:
                    self.window_hits += 1
                return self.closed_windows[key][resolution]
        # Query historical bucket explicitly, never substitute the oldest available
        # recent bar when a queue is delayed. A minute aligns to UTC, not pool age.
        bars = await self.candles(pair, resolution, 'candidate', end // 1000)
        bar = next((b for b in bars if b.timestamp_ms == start), None)
        if bar:
            return bar
        if now_ms() < end + 300000:
            raise Deferred('Waiting for first candle to be indexed', 60)
        raise FirstCandleUnavailable('Exact first candle is missing from GeckoTerminal')

    @staticmethod
    def aggregate(bars, resolution, timestamp):
        """Aggregate complete minute coverage; never invent missing zero bars."""
        if resolution == 1:
            return bars
        duration = resolution * 60000
        groups = {}
        for bar in bars:
            start = bar.timestamp_ms // duration * duration
            groups.setdefault(start, []).append(bar)
        result = []
        for start, group in sorted(groups.items()):
            expected_end = min(start + duration, timestamp // 60000 * 60000 + 60000)
            if [b.timestamp_ms for b in group] != list(range(start, expected_end, 60000)):
                continue
            result.append(Candle(start, group[0].open_usd, max(b.high_usd for b in group),
                                 min(b.low_usd for b in group), group[-1].close_usd,
                                 sum(b.volume_usd for b in group)))
        return result

    def health(self):
        day, month = self.budget.periods()
        warnings = {}
        if self.budget.state(self.provider + ':blocked') > time.time():
            warnings['candle_limit'] = 'Candle provider rate limited; requests paused automatically'
        if self.budget.remaining(self.provider, self.settings.candle_daily_requests, self.settings.candle_monthly_requests) <= 0:
            warnings['candle_budget'] = 'Candle request budget reached; waiting for next UTC period'
        return {
            'warnings': warnings,
            'candle_source': self.candle_source,
            'closed_candle_reuse': self.window_hits,
            'candle_requests_today': self.budget.used(self.provider, day),
            'candle_requests_month': self.budget.used(self.provider, month),
            'candle_daily_limit': self.settings.candle_daily_requests,
            'candle_monthly_limit': self.settings.candle_monthly_requests,
            'candle_requests_per_minute': self.effective_rpm(),
            'candle_configured_limit': self.configured_rpm,
            'candle_lane_rates': self.lane_rates(),
            'candle_cooldown_seconds': max(0, self.budget.state(self.provider + ':blocked') - time.time()),
        }
