"""Low-priority collection and analytics for completed Watchlist and Trending candles."""

import asyncio
from collections import defaultdict
import json
import logging
from statistics import fmean, median, pstdev

from .db import TRENDING_FILTER, TRENDING_MAX_AGE_MS, now_ms
from .dexscreener import valid_pool
from .providers.budget import Deferred
from .providers.candles import CandleProvider


MINUTE = 60_000
logger = logging.getLogger(__name__)


def volume_metrics(rows):
    """Rows are descending (UTC bucket start, USD volume). Every window must be contiguous."""
    volumes = []
    if rows:
        latest = rows[0][0]
        for bucket, volume in rows:
            if bucket != latest - len(volumes) * MINUTE:
                break
            volumes.append(volume)

    def window(length, offset=0):
        return volumes[offset:offset + length] if len(volumes) >= offset + length else None

    def measure(length, aggregate, offset=0):
        values = window(length, offset)
        return aggregate(values) if values is not None else None

    def ratio(value, baseline):
        return value / baseline if value is not None and baseline else None

    latest_volume = volumes[0] if volumes else None
    average5 = measure(5, fmean)
    average10 = measure(10, fmean)

    def participation(values):
        return sum(volume >= 1000 for volume in values) / len(values)

    return {
        'volume_1m': latest_volume,
        'average_5m': average5,
        'average_10m': average10,
        'average_30m': measure(30, fmean),
        'median_10m': measure(10, median),
        'minimum_10m': measure(10, min),
        'maximum_10m': measure(10, max),
        'rvol_1m': ratio(latest_volume, measure(1, fmean, 1)),
        'rvol_5m': ratio(latest_volume, measure(5, fmean, 1)),
        'rvol_10m': ratio(latest_volume, measure(10, fmean, 1)),
        'trend_5m': ratio(average5, measure(5, fmean, 5)),
        'participation_10m': measure(10, participation),
        'participation_30m': measure(30, participation),
        'variability_10m': ratio(measure(10, pstdev), average10),
    }


def rolling_vwap(rows, created_at, window=60):
    """Estimate base units from USD turnover and each minute's typical price."""
    if not rows:
        return None, 0
    length = min(window, 1 + (rows[0][0] - created_at // MINUTE * MINUTE) // MINUTE) if created_at else window
    if length <= 0 or len(rows) < length:
        return None, 0
    dollars = units = 0
    for i, (stamp, volume, _, high, low, close) in enumerate(rows[:length]):
        if stamp != rows[0][0] - i * MINUTE:
            return None, 0
        if not volume:
            continue
        if min(high, low, close) <= 0:
            return None, 0
        dollars += volume
        units += volume / ((high + low + close) / 3)
    return (dollars / units, length) if units else (None, 0)


class WatchlistAnalytics:
    def __init__(self, scanner):
        self.scanner = scanner
        self.settings, self.db = scanner.settings, scanner.db
        self.core_candles = scanner.candles
        self.gecko = self.core_candles if self.core_candles.provider == 'gecko' else CandleProvider(
            self.settings, self.db, provider='gecko')
        self.demo = CandleProvider(self.settings, self.db, provider='coingecko_demo') if self.settings.coingecko_demo_api_key else None
        self.providers = [provider for provider in (self.gecko, self.demo) if provider]
        self.retry_at = defaultdict(dict)
        self.cache_checked_minute = {}

    async def close(self):
        for provider in self.providers:
            if provider is not self.core_candles:
                await provider.close()

    def health(self):
        budget = (self.demo or self.gecko).budget
        month = budget.periods()[1]
        return {
            'coingecko_demo_enabled': self.demo is not None,
            'coingecko_demo_requests_this_month': budget.used('coingecko_demo', month),
            'coingecko_demo_monthly_limit': self.settings.coingecko_demo_monthly_requests,
            'usage_month_utc': month,
        }

    def due_rows(self, current):
        # Negative keys keep trending work distinct from watchlist IDs. One request
        # covers both memberships. Give active trends a head start on the queue.
        rows = self.db.conn.execute(f"""WITH trends AS (
            SELECT p.id,p.chain,p.pair_address,p.token_address,p.pair_created_at
            FROM trending_pools t JOIN pairs p USING(chain,pair_address)
            JOIN qualified_market_snapshot m ON m.pair_id=p.id
            WHERE p.chain='solana' AND p.identity_verified=1 AND {TRENDING_FILTER}
        ), targets AS (
            SELECT -id AS id,chain,pair_address,token_address,pair_created_at,1 AS trending FROM trends
            UNION ALL
            SELECT w.id,w.chain,w.pair_address,
                COALESCE(p.token_address,json_extract(w.snapshot, '$.token_address')),
                COALESCE(p.pair_created_at,json_extract(w.snapshot, '$.pair_created_at')),0
            FROM watchlist w LEFT JOIN pairs p USING(chain,pair_address)
            WHERE w.chain='solana' AND w.removed_at IS NULL
                AND w.pair_address NOT IN (SELECT pair_address FROM trends)
        )
        SELECT x.*,a.refreshed_at FROM targets x LEFT JOIN watchlist_volume_analytics a
            ON a.chain=x.chain AND a.pool_address=x.pair_address
        WHERE a.refreshed_at IS NULL OR a.refreshed_at<=?
        ORDER BY a.refreshed_at IS NOT NULL, COALESCE(a.refreshed_at, 0)-x.trending*?, x.id""",
            (current - TRENDING_MAX_AGE_MS, current, current - MINUTE, 5 * MINUTE))
        return [dict(row) for row in rows]

    def save(self, pair, bars, source, requested_at, retrieved_at):
        # A candle that was still forming at dispatch cannot be made final by
        # the clock crossing the minute boundary while the response is in flight.
        created_at = pair['pair_created_at']
        first_bucket = created_at // MINUTE * MINUTE if created_at else 0
        complete = [bar for bar in bars if bar.timestamp_ms >= first_bucket and bar.timestamp_ms % MINUTE == 0
                    and bar.timestamp_ms + MINUTE <= requested_at]
        if not complete:
            return False
        key = pair['chain'], pair['pair_address']
        with self.db.transaction():
            if not self.db.is_chain_watched(pair['chain']):
                return False
            if pair.get('trending'):
                if not self.db.active_trending(-pair['id']):
                    return False
            elif not self.db.conn.execute("""SELECT 1 FROM watchlist
                    WHERE id=? AND chain=? AND pair_address=? AND removed_at IS NULL""", (pair['id'], *key)).fetchone():
                return False
            self.db.conn.executemany("""INSERT INTO watchlist_candles VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(chain,pool_address,candle_at) DO UPDATE SET open_usd=excluded.open_usd,
                high_usd=excluded.high_usd, low_usd=excluded.low_usd, close_usd=excluded.close_usd,
                volume_usd=excluded.volume_usd, source=excluded.source, retrieved_at=excluded.retrieved_at
                WHERE excluded.retrieved_at >= watchlist_candles.retrieved_at""",
                ((*key, bar.timestamp_ms, bar.open_usd, bar.high_usd, bar.low_usd, bar.close_usd,
                  bar.volume_usd, source, retrieved_at) for bar in complete))
            rows = self.db.conn.execute("""SELECT candle_at, volume_usd, source, high_usd, low_usd, close_usd FROM watchlist_candles
                WHERE chain=? AND pool_address=? ORDER BY candle_at DESC LIMIT 60""", key).fetchall()
            vwap, minutes = rolling_vwap(rows, created_at)
            vwap_5m, span = rolling_vwap(rows, created_at, 5)
            payload = {'vwap_5m': vwap_5m, 'vwap_5m_minutes': span, 'vwap': vwap, 'vwap_minutes': minutes,
                       'refreshed_at': retrieved_at, 'latest_candle_at': rows[0][0],
                       'sources': sorted({row['source'] for row in rows}), 'metrics': volume_metrics([(row[0], row[1]) for row in rows])}
            changed = self.db.conn.execute("""INSERT INTO watchlist_volume_analytics VALUES (?,?,?,?)
                ON CONFLICT(chain,pool_address) DO UPDATE SET refreshed_at=excluded.refreshed_at, payload=excluded.payload
                WHERE excluded.refreshed_at >= watchlist_volume_analytics.refreshed_at""",
                (*key, retrieved_at, json.dumps(payload))).rowcount
        if changed:
            self.scanner.events.publish('watchlist_analytics_updated')
        return bool(changed)

    def cached_window(self, pair, current):
        """Reuse compatible, recently fetched first-minute data if it covers the needed window."""
        existing = self.db.conn.execute("""SELECT MAX(candle_at) FROM watchlist_candles
            WHERE chain=? AND pool_address=?""", (pair['chain'], pair['pair_address'])).fetchone()[0]
        latest = (current // MINUTE - 1) * MINUTE
        if existing is not None and existing >= latest:
            return None
        created_at = pair['pair_created_at']
        pool_start = created_at // MINUTE * MINUTE if created_at else latest - 59 * MINUTE
        provider = self.core_candles
        prefix = provider.provider + ':' + provider.minute_path(pair) + '?'
        for key, payload, expires in self.db.conn.execute("""SELECT key,payload,expires FROM candle_cache
                WHERE key>=? AND key<? AND expires>? ORDER BY expires DESC""",
                (prefix, prefix + '~', current / 1000)):
            params = json.loads(key[len(prefix):])
            if (params.get('aggregate') != 1 or params.get('currency') != 'usd'
                    or params.get('token') != (pair['token_address'] or 'base')
                    or params.get('include_empty_intervals') != 'true'):
                continue
            # Candidate requests cache for 30s. Allow for their HTTP timeout
            # when deciding whether a cached candle was already closed.
            retrieved_at = round((expires - 30) * 1000)
            requested_at = retrieved_at - 15_000
            bars = provider.decode(json.loads(payload))
            completed = {bar.timestamp_ms for bar in bars if bar.timestamp_ms + MINUTE <= requested_at}
            if latest >= pool_start and all(bucket in completed for bucket in
                    range(max(pool_start, latest - 59 * MINUTE), latest + 1, MINUTE)):
                return bars, provider.candle_source, requested_at, retrieved_at
        return None

    def gecko_has_priority_work(self):
        return self.core_candles.provider == 'gecko' and (
            bool(self.scanner.inflight) or bool(self.db.due_candidates(limit=1, due_by=now_ms() + 6500)))

    async def collect_one(self):
        if not self.db.is_chain_watched('solana'):
            return False
        timestamp = now_ms()
        due = self.due_rows(timestamp)
        if not due:
            return False
        gecko_ready = self.gecko.watchlist_delay() <= 0 and not self.gecko_has_priority_work()
        demo_ready = self.demo is not None and self.demo.watchlist_delay() <= 0
        minute = timestamp // MINUTE
        self.cache_checked_minute = {pair_id: checked for pair_id, checked in self.cache_checked_minute.items()
                                     if checked == minute}
        self.retry_at = defaultdict(dict, {
            pair_id: {name: when for name, when in attempts.items() if when > timestamp}
            for pair_id, attempts in self.retry_at.items() if any(when > timestamp for when in attempts.values())
        })
        for pair in due:
            pair_id = pair['id']
            if not valid_pool(pair['chain'], pair['pair_address']):
                continue
            if self.cache_checked_minute.get(pair_id) != minute:
                self.cache_checked_minute[pair_id] = minute
                try:
                    cached = self.cached_window(pair, timestamp)
                except (ValueError, TypeError, AttributeError):
                    cached = None
                if cached and self.save(pair, *cached):
                    return True
            providers = ([self.gecko] if gecko_ready else []) + ([self.demo] if demo_ready else [])
            for provider in providers:
                if provider.provider in self.retry_at.get(pair_id, {}):
                    continue
                # No core provider awaits between this gate and its admission.
                try:
                    requested_at = now_ms()
                    bars = await provider.recent_watchlist_candles(pair)
                    if self.save(pair, bars, provider.candle_source, requested_at, now_ms()):
                        self.retry_at.pop(pair_id, None)
                    else:
                        self.retry_at[pair_id][provider.provider] = now_ms() + MINUTE
                except Deferred as exc:
                    self.retry_at[pair_id][provider.provider] = now_ms() + int(exc.seconds * 1000)
                except (RuntimeError, ValueError, TypeError, AttributeError):
                    self.retry_at[pair_id][provider.provider] = now_ms() + 2 * MINUTE
                    logger.warning('Watchlist candle fetch failed for %s via %s', pair['pair_address'], provider.candle_source)
                return True
        return False

    async def run(self):
        while True:
            try:
                worked = await self.collect_one()
                await asyncio.sleep(.25 if worked else 1)
            except Exception:
                logger.exception('Watchlist volume analytics worker failed')
                await asyncio.sleep(5)
