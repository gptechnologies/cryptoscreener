import asyncio
from contextlib import suppress
import logging
import math
from collections import defaultdict
from time import monotonic
import re

from .audit_valuation import dexscreener_quote
from .config import Settings, MIN_LIQUIDITY_USD
from .db import (
    MARKET_BATCH_SIZE, SCREENER_MEMBERSHIP, STAGING_AGE_MS, STAGING_GRACE_MS, STAGING_QUOTE_MAX_AGE_MS, MARKET_PAIR_IDS,
    TRENDING_24H, LOW_LIQUIDITY_REASON, INTAKE_AGE_MISMATCH, INTAKE_LOW_LIQUIDITY, Database, now_ms,
)
from .dexscreener import TRENDING_INTERVAL, BrowserSource, PublicApi, FirstCandleUnavailable, RateLimiter, valid_pool
from .discovery_history import nonnegative_number
from .market_scheduler import due_batches, refresh_intervals
from .providers.solana import SolanaSource
from .providers.jupiter import JupiterSource
from .providers.candles import CandleProvider
from .providers.budget import Deferred
from .watchlist_analytics import WatchlistAnalytics


logger = logging.getLogger(__name__)
STAGES = ("1m", "5m", "1h")
RESOLUTIONS = {"1m": 1, "5m": 5, "1h": 60}
DURATIONS_MS = {"1m": 60_000, "5m": 300_000, "1h": 3_600_000}
STATUS = {"1m": "WATCHING_1M", "5m": "WATCHING_5M", "1h": "WATCHING_1H"}


def chain_batches(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row['chain']].append(row)
    return [group[offset:offset + MARKET_BATCH_SIZE] for group in groups.values()
            for offset in range(0, len(group), MARKET_BATCH_SIZE)]


class Events:
    def __init__(self):
        self.listeners: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue = asyncio.Queue(maxsize=32)
        self.listeners.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue):
        self.listeners.discard(queue)

    def publish(self, kind: str):
        for queue in tuple(self.listeners):
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(kind)


class Scanner:
    def __init__(self, settings: Settings, db: Database, streaming=None):
        self.settings = settings
        self.db = db
        self.db.set_watched_chains(db.load_watched_chains(), persist=False)
        self.api = PublicApi(settings)
        self.quote_request_rate = self.api.request_rate
        self.metadata_limiter = RateLimiter(min(1, settings.api_rate * .25))
        self.quote_inflight = set()
        self.quote_last_sent = {}
        self.quote_tasks = set()
        self.native = settings.scanner_source == "helius"
        self.discovery_wake = asyncio.Event()
        self.jupiter = settings.scanner_source == 'jupiter'
        if self.jupiter:
            self.db.set_watched_chains(self.db.watched_chains & {'solana'}, persist=False)
            self.browser = JupiterSource(settings, self.api, db, self.discovery_wake)
        else:
            self.browser = SolanaSource(settings, db) if self.native else BrowserSource(settings)
        if not self.native:
            self.browser.set_watched_chains(self.db.watched_chains)
        self.trending_wake = asyncio.Event()
        self.market_wake = asyncio.Event()
        self.candles = self.browser if self.native else CandleProvider(settings, db)
        self.streaming = streaming
        self.events = Events()
        self.tasks: list[asyncio.Task] = []
        self.worker_tasks: set[asyncio.Task] = set()
        self.inflight: set[int] = set()
        self.browser_connected = False
        self.discovery_rows = 0
        self.last_successful_scan = None
        self.last_pair_seen = self.db.conn.execute("SELECT MAX(first_seen_at) FROM pairs WHERE id IN (SELECT pair_id FROM discovery_observations WHERE status='resolved')").fetchone()[0]
        self.last_chart_success = None
        self.last_market_success = None
        self.last_error = None
        self.errors = {}
        self.started_at = now_ms()
        self._last_discovery_warning_at = 0
        self.watchlist_analytics = WatchlistAnalytics(self)

    def chain_settings(self):
        common = {'solana': 'Solana', 'ethereum': 'Ethereum', 'base': 'Base', 'bsc': 'BNB Chain',
                  'arbitrum': 'Arbitrum', 'polygon': 'Polygon', 'avalanche': 'Avalanche',
                  'optimism': 'Optimism', 'sui': 'Sui', 'ton': 'TON'}
        known = {row[0] for row in self.db.conn.execute('SELECT DISTINCT chain FROM pairs')}
        known.update(self.db.watched_chains)
        options = [{'id': chain, 'name': common.get(chain, chain.replace('-', ' ').title()),
                    'available': not (self.native or self.jupiter) or chain == 'solana'}
                   for chain in dict.fromkeys([*common, *sorted(known)])]
        return {'watched_chains': sorted(self.db.watched_chains), 'available_chains': options,
                'discovery_url': None if self.jupiter else self.settings.discovery_url if self.native else self.browser.views['5m']['url']}

    def set_watched_chains(self, chains):
        if any(not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', chain) for chain in chains):
            raise ValueError('Invalid chain identifier')
        if self.jupiter and any(chain != 'solana' for chain in chains):
            raise ValueError('Jupiter discovery supports Solana only')
        if self.native and any(chain != 'solana' for chain in chains):
            raise ValueError('The Helius discovery source supports Solana only')
        self.db.set_watched_chains(chains)
        if not self.native:
            self.browser.set_watched_chains(self.db.watched_chains)
        self.discovery_wake.set()
        self.trending_wake.set()
        self.market_wake.set()
        # Cancel candidate checks for chains that were switched off, including
        # requests already waiting on a provider budget.
        for task in tuple(self.worker_tasks):
            pair_id = int(task.get_name().removeprefix('candidate-'))
            pair = self.db.get_pair(pair_id)
            if pair and not self.db.is_chain_watched(pair['chain']):
                task.cancel()
        if self.streaming:
            for address in list(self.streaming.state.pairs):
                if not self.db.is_chain_watched('solana'):
                    self.streaming.unregister_pair(address)
            for pair in self.db.qualified():
                if pair['chain'] == 'solana':
                    self.streaming.register_pair(pair)
        self.events.publish('chains_updated')
        self.events.publish('candidate_updated')
        self.events.publish('qualified_updated')
        self.events.publish('health')
        return self.chain_settings()

    def start(self):
        self.db.prepare_staging_schedule()
        self.db.shorten_screener_market_schedule(0)
        if not self.native:
            self.db.requeue_browser_candidates(self.settings.candidate_max_age_hours)
        if self.jupiter:
            self.browser.start_background()
        self.tasks = [
            asyncio.create_task(self.discovery_loop(), name="discovery"),
            asyncio.create_task(self.candidate_loop(), name="candidates"),
            asyncio.create_task(self.market_loop(), name="market"),
            asyncio.create_task(self.watchlist_analytics.run(), name="watchlist-analytics"),
        ]
        self.tasks.append(asyncio.create_task(self.market_loop('candidate'), name='metadata'))
        if not self.native:
            self.tasks.append(asyncio.create_task(self.observation_loop(), name='intake'))
            self.tasks.append(asyncio.create_task(self.trending_loop(), name='trending'))

    def effective_market_refresh(self):
        rows = self.db.screener_market_rows() + self.db.trending_market_rows() + self.db.watchlist_market_rows()
        return max(refresh_intervals(rows, self.api.monitoring_rate(), max(1, self.settings.qualified_refresh),
                                     watch_share=.25).values())

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        for task in self.worker_tasks:
            task.cancel()
        for task in self.tasks:
            with suppress(asyncio.CancelledError):
                await task
        for task in tuple(self.worker_tasks):
            with suppress(asyncio.CancelledError):
                await task
        for task in tuple(self.quote_tasks):
            task.cancel()
        if self.quote_tasks:
            await asyncio.gather(*self.quote_tasks, return_exceptions=True)
        await self.watchlist_analytics.close()
        await self.browser.close()
        if self.candles is not self.browser:
            await self.candles.close()
        await self.api.close()

    async def wait_for_discovery(self, seconds):
        try:
            await asyncio.wait_for(self.discovery_wake.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def discovery_loop(self):
        retry = 2.0
        while True:
            self.discovery_wake.clear()
            try:
                scan_started = asyncio.get_running_loop().time()
                if not self.db.watched_chains:
                    await self.wait_for_discovery(self.settings.discovery_interval)
                    continue
                if not self.browser.is_connected():
                    if not self.native and not self.jupiter:
                        await self.browser.close()
                    await self.browser.start()
                    if not self.native:
                        self.trending_wake.set()
                rows = await (self.browser.discover() if self.native else self.browser.discover(wait_for_all=False))
                if self.native:
                    source = self.browser.health()
                    self.last_successful_scan = source['last_heartbeat'] or None
                    self.last_pair_seen = source['last_pair_seen']
                    if self.discovery_rows != source['pools_seen']:
                        self.events.publish('candidate_added')
                    self.discovery_rows = source['pools_seen']
                    self.events.publish('health')
                    await self.wait_for_discovery(2)
                    continue
                source = self.browser.health()
                self.browser_connected = self.browser.is_connected()
                successful = [v['last_successful_read'] for v in source['views'].values() if v['last_successful_read']]
                self.last_successful_scan = max(successful, default=None)
                self.discovery_rows = len(rows)
                self.errors.pop('discovery', None)
                retry = 2.0
                observed = False
                for row in rows:
                    identifier = row['chain'] + '/' + row['address']
                    if self.db.observe(row['view'], identifier, row['symbol'], self.settings.max_screening_candidates,
                                       seen_at=row.get('seen_at')):
                        self.browser.views[row['view']]['new_observations'] += 1
                        observed = True
                if observed:
                    self.events.publish('qualified_sighting_added')
                self.events.publish('health')
                delay = self.browser.next_delay() if self.jupiter else max(
                    0, self.settings.discovery_interval - (asyncio.get_running_loop().time() - scan_started))
                await self.wait_for_discovery(delay)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = f"Discovery: {exc}"
                changed = error != self.last_error
                self.last_error = error
                self.errors['discovery'] = error
                self.browser_connected = self.browser.is_connected()
                timestamp = now_ms()
                if changed or timestamp - self._last_discovery_warning_at >= 30_000:
                    logger.warning("DISCOVERY_ERROR error=%s", exc)
                    self._last_discovery_warning_at = timestamp
                if changed:
                    self.events.publish("health")
                # Keep an attached challenge page open so the user can complete it.
                if "challenge" not in str(exc).lower():
                    if not self.browser.is_connected():
                        await self.browser.close()
                    retry = min(retry * 1.5, 30)
                else:
                    retry = 5.0
                await self.wait_for_discovery(retry)

    def remove_illiquid_pair(self, pair, market):
        # Missing/invalid data is not proof of a liquidity drop.
        liquidity = (market.get('liquidity') or {}).get('usd')
        if (isinstance(liquidity, (int, float)) and not isinstance(liquidity, bool)
                and math.isfinite(liquidity) and 0 <= liquidity < MIN_LIQUIDITY_USD):
            self.db.fail(pair['id'], LOW_LIQUIDITY_REASON)
            if self.streaming:
                self.streaming.unregister_pair(pair['pair_address'])
            self.events.publish('candidate_removed')
            self.events.publish('qualified_updated')
            self.events.publish('health')
            logger.info('PAIR_LIQUIDITY_REMOVED pair=%s liquidity_usd=%s', pair['pair_address'], liquidity)
            return True
        return False

    async def trending_loop(self):
        next_intake_at = 0
        while True:
            self.trending_wake.clear()
            try:
                if self.db.is_chain_watched('solana') and self.browser.is_connected():
                    rows = await self.browser.discover_trending()
                    for row in rows:
                        if self.db.observe(TRENDING_24H, 'solana/' + row['address'], row['symbol'], self.settings.max_screening_candidates):
                            self.browser.trending['new_observations'] += 1
                    now = asyncio.get_running_loop().time()
                    if rows or now >= next_intake_at:
                        next_intake_at = now + TRENDING_INTERVAL
                        for _ in range(max(1, (len(rows) + MARKET_BATCH_SIZE - 1) // MARKET_BATCH_SIZE)):
                            if not await self.resolve_observations(trending=True):
                                break
                        self.browser.trending['intake_error'] = None
                    self.events.publish('health')
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.browser.trending['intake_error'] = str(exc)[:300]
                logger.warning('TRENDING_INTAKE_ERROR error=%s', exc)
                self.events.publish('health')
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.trending_wake.wait(), self.browser.trending_interval())

    async def resolve_observations(self, *, trending=False):
        observations = self.db.due_observations(trending=trending)
        if not observations:
            return False
        grouped = defaultdict(list)
        for row in observations:
            # Old durable receipts contain only a Solana identifier. New ones
            # include the chain, preventing equal addresses on different chains merging.
            chain, address = row['identifier'].split('/', 1) if '/' in row['identifier'] else ('solana', row['identifier'])
            if trending:
                known = self.db.known_trending_identity(row['identifier'], address)
                if known:
                    if self.db.resolve_trending(row, known['pair_address'], known['pair_created_at']):
                        self.events.publish('candidate_updated')
                        self.events.publish('qualified_updated')
                    continue
            grouped[chain].append(address)
        markets = []
        for chain, addresses in grouped.items():
            if not self.db.is_chain_watched(chain):
                continue
            cache = self.api.cache if self.jupiter and chain == 'solana' else None
            unique = list(dict.fromkeys(addresses))
            cached = [address for address in unique if cache and cache.fresh(address)]
            missing = [address for address in unique if address not in cached]
            if missing:
                if trending:
                    await self.metadata_limiter.wait()
                markets.extend(await self.api.pairs(chain, missing))
            # Metadata may have waited for its own rate limit. Check TTL again
            # before use and let the durable intake retry expired rows.
            for address in cached:
                row = cache.get(address)
                if row:
                    markets.append(row)
        for row in observations:
            chain, address = row['identifier'].split('/', 1) if '/' in row['identifier'] else ('solana', row['identifier'])
            if not self.db.is_chain_watched(chain):
                continue
            if trending and address not in grouped.get(chain, ()):
                continue
            matches = {market['pairAddress']: market for market in markets
                       if market.get('chainId') == chain
                       and valid_pool(chain, market.get('pairAddress', ''))
                       and market['pairAddress'].lower() == address.lower()}
            if address in matches:
                matches = {address: matches[address]}
            if len(matches) != 1:
                self.db.retry_observation(row['view'], row['identifier'], 'Pool metadata unavailable or ambiguous')
                continue
            try:
                market = next(iter(matches.values()))
                # A slug match is permitted only during URL resolution. Canonical
                # addresses are then persisted and compared with exact casing.
                created = market.get('pairCreatedAt')
                if trending:
                    if not isinstance(created, (int, float)) or isinstance(created, bool) or not math.isfinite(created) or created <= 0 or created > row['first_seen_at']:
                        self.db.record_discovery_identity(row, chain, market['pairAddress'], market=market)
                        self.db.retry_observation(row['view'], row['identifier'], 'Waiting for a valid pool creation time')
                        continue
                    if self.db.resolve_trending(row, market['pairAddress'], created, market, max(1, self.settings.qualified_refresh)):
                        self.events.publish('candidate_updated')
                        self.events.publish('qualified_updated')
                    continue
                view = row['view']
                legacy = view not in self.settings.discovery_views
                filters = self.settings.validate_discovery_url('combined' if legacy else view,
                    self.settings.discovery_url if legacy else self.settings.discovery_views[view])
                max_age = filters['max_age_ms'] + (60_000 if legacy else 0)
                if (not isinstance(created, (int, float)) or isinstance(created, bool) or not math.isfinite(created)
                        or not 0 <= row['first_seen_at'] - created <= max_age or created <= 0):
                    self.db.record_discovery_identity(row, chain, market['pairAddress'], market=market)
                    self.db.retry_observation(row['view'], row['identifier'], INTAKE_AGE_MISMATCH)
                    continue
                before = self.db.get_pair_by_address(chain, market['pairAddress'])
                if (before and before['admitted_at'] is None and before['status'] != 'QUALIFIED'
                        and self.remove_illiquid_pair(before, market)):
                    self.db.record_discovery_identity(row, chain, market['pairAddress'], market=market)
                    continue
                liquidity = (market.get('liquidity') or {}).get('usd')
                if (not isinstance(liquidity, (int, float)) or isinstance(liquidity, bool)
                        or not math.isfinite(liquidity) or liquidity < MIN_LIQUIDITY_USD):
                    self.db.record_discovery_identity(row, chain, market['pairAddress'], market=market)
                    self.db.retry_observation(row['view'], row['identifier'], INTAKE_LOW_LIQUIDITY)
                    continue
                pid = self.db.resolve_observation(row, market, max(1, self.settings.qualified_refresh))
                if pid:
                    self.last_market_success = now_ms()
                    self.events.publish('qualified_updated')
                if pid and not before:
                    self.last_pair_seen = now_ms()
                    self.events.publish('candidate_added')
                    logger.info('DISCOVERY_PAIR_FOUND view=%s pair=%s', row['view'], market['pairAddress'])
                elif pid:
                    if before['trending_only']:
                        self.last_pair_seen = now_ms()
                    self.events.publish('candidate_updated')
            except (ValueError, TypeError, KeyError) as exc:
                self.db.retry_observation(row['view'], row['identifier'], f'Invalid pool metadata: {exc}')
        return True

    async def observation_loop(self):
        while True:
            try:
                await self.resolve_observations()
                self.errors.pop('intake', None)
                await asyncio.sleep(2)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.errors['intake'] = f'Discovery intake: {exc}'
                self.events.publish('health')
                logger.warning('DISCOVERY_INTAKE_ERROR error=%s', exc)
                await asyncio.sleep(30)

    async def candidate_loop(self):
        next_screen = 0
        while True:
            try:
                if now_ms() >= next_screen:
                    started = monotonic()
                    if self.db.screen_candidates(self.settings, self.inflight):
                        self.events.publish('candidate_updated')
                        if not self.native:
                            self.events.publish('qualified_updated')
                    self.expire_staging()
                    elapsed = monotonic() - started
                    if elapsed >= 1:
                        logger.warning("Slow candidate screening and staging cleanup: %.2fs", elapsed)
                    next_screen = now_ms() + 2000
                # Keep the shared candle queue bounded between candidate checks.
                if self.candles.request_delay('candidate') > 0:
                    await asyncio.sleep(min(2, max(.1, self.candles.request_delay('candidate'))))
                    continue
                capacity = max(0, 1 - len(self.inflight))
                if capacity:
                    for pair in self.db.due_candidates(limit=capacity + len(self.inflight)):
                        pair_id = pair["id"]
                        if pair_id in self.inflight:
                            continue
                        self.inflight.add(pair_id)
                        task = asyncio.create_task(self._evaluate(pair_id), name=f"candidate-{pair_id}")
                        self.worker_tasks.add(task)
                        task.add_done_callback(lambda finished, pid=pair_id: self._finish_candidate(pid, finished))
                        capacity -= 1
                        if capacity <= 0:
                            break
                await asyncio.sleep(0.35)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("CANDIDATE_LOOP_ERROR")
                await asyncio.sleep(2)

    def _finish_candidate(self, pair_id: int, task: asyncio.Task):
        self.inflight.discard(pair_id)
        self.worker_tasks.discard(task)
        if not task.cancelled():
            error = task.exception()
            if error:
                logger.error("CANDIDATE_TASK_ERROR pair_id=%s error=%s", pair_id, error)

    async def _evaluate(self, pair_id: int):
        pair = self.db.get_pair(pair_id)
        if not pair or not self.db.is_chain_watched(pair['chain']) or pair["status"] in ("QUALIFIED", "FAILED", "UNVERIFIED", "SCREENING"):
            return
        stage = pair["stage"]
        index = STAGES.index(stage)
        try:
            # Expiry is an explicit unknown, never a fabricated failed candle.
            if now_ms() - pair['first_seen_at'] > self.settings.candidate_max_age_hours * 3600000:
                self.db.mark_history_incomplete(pair_id)
                self.db.unverified(pair_id)
                self.events.publish('candidate_updated')
                if pair['admitted_at'] is not None:
                    self.events.publish('qualified_updated')
                return
            snapshot = self.db.conn.execute('SELECT volume_h24,updated_at FROM qualified_market_snapshot WHERE pair_id=?', (pair_id,)).fetchone()
            # Prioritize likely candidates using a fresh rolling volume signal.
            # This only delays checking; it never substitutes for a candle or
            # declares a failure. Cross-provider volumes can differ.
            if (self.native and snapshot and snapshot['volume_h24'] is not None
                    and pair.get('pair_created_at')
                    and 0 <= snapshot['volume_h24'] < self.settings.thresholds[index] * self.settings.admission_volume_fraction
                    and now_ms() - snapshot['updated_at'] < 180000
                    and 0 <= now_ms() - pair['pair_created_at'] < 86400000):
                self.db.set_candidate_state(pair_id, 'SCREENING', stage, 60)
                self.events.publish('candidate_updated')
                return
            if not pair['dex_id'] or not pair['token_address'] or not pair['quote_address'] or not pair['pair_created_at'] or not pair['identity_verified']:
                exact = await self.api.search_pair(pair['discovery_key'], url_identifier=not bool(pair['identity_verified']), chain=pair['chain'])
                if not exact:
                    raise RuntimeError("Pair is not yet available in the public API")
                self.db.set_metadata(pair_id, exact)
                pair = self.db.get_pair(pair_id)
                if not pair:
                    return
                self.events.publish("candidate_updated")
            if not pair['pair_created_at'] or not pair['token_address']:
                raise Deferred('Waiting for required pool metadata', 60)
            bound = self.db.candidate_volume_bound(pair_id, stage)
            timestamp = now_ms()
            # For a pool younger than 24h, its API 24h volume bounds any one
            # first candle. After observing that candle once, skip redundant
            # requests while a fresh bound is still below the threshold.
            # Always fetch again on close; never substitute API volume for bars.
            if (bound and pair.get('pair_created_at')
                    and 0 <= timestamp - pair['pair_created_at'] < 86_400_000
                    and timestamp - bound['updated_at'] <= 20_000
                    and bound['volume_h24'] is not None
                    and 0 <= bound['volume_h24'] < self.settings.thresholds[index]
                    and timestamp < bound['first_candle_timestamp'] + DURATIONS_MS[stage] + 2500):
                self.db.set_candidate_state(pair_id, STATUS[stage], stage, self.settings.candidate_intervals[index])
                return
            bar = await self.candles.first_candle(pair, RESOLUTIONS[stage])
            # A market refresh can remove this pool while the request is in flight.
            current = self.db.get_pair(pair_id)
            if not current or current['staging_removed_at'] is not None:
                return
            if bar is None:
                self.db.set_candidate_state(pair_id, STATUS[stage], stage, self.settings.candidate_intervals[index])
                return
            self.last_chart_success = now_ms()
            is_closed = now_ms() >= bar.timestamp_ms + DURATIONS_MS[stage] + 60000
            self.db.record_candle(pair_id, stage, bar.timestamp_ms, bar.volume_usd, is_closed)
            if bar.volume_usd >= self.settings.thresholds[index]:
                if not self.db.qualify(pair_id, stage, bar.volume_usd):
                    return
                qualified_pair = self.db.get_pair(pair_id)
                if self.streaming and qualified_pair and qualified_pair['staging_removed_at'] is None and qualified_pair['exceptional_volume_at'] is None:
                    self.streaming.register_pair(qualified_pair)
                logger.info("PAIR_QUALIFIED pair=%s trigger=%s volume_usd=%.2f", pair["pair_address"], stage, bar.volume_usd)
                self.events.publish("qualified_added")
                return
            if is_closed:
                if index == len(STAGES) - 1:
                    if pair.get('history_incomplete'):
                        self.db.unverified(pair_id)
                    elif pair['admitted_at'] is not None or pair['trending_only']:
                        self.db.below_candle_thresholds(pair_id)
                    else:
                        self.db.fail(pair_id, 'below_thresholds')
                    logger.info("PAIR_%s pair=%s", "UNVERIFIED" if pair.get("history_incomplete") else "FAILED", pair["pair_address"])
                    self.events.publish("candidate_removed")
                    if pair['admitted_at'] is not None:
                        self.events.publish('qualified_updated')
                else:
                    next_stage = STAGES[index + 1]
                    self.db.set_candidate_state(pair_id, STATUS[next_stage], next_stage, 0)
                    logger.info("CANDLE_%s_FAILED pair=%s volume_usd=%.2f", stage.upper(), pair["pair_address"], bar.volume_usd)
                    self.events.publish("candidate_updated")
                    # At most two further stages, with no new network dispatch.
                    if self.jupiter and self.candles.has_closed_bar(current, RESOLUTIONS[next_stage]):
                        await self._evaluate(pair_id)
                return
            delay = self.settings.candidate_intervals[index]
            if pair['admitted_at'] is not None or pair['trending_only']:
                close_delay = (bar.timestamp_ms + DURATIONS_MS[stage] + 60_000 - now_ms()) / 1000
                delay = max(delay, min(60, close_delay))
            self.db.set_candidate_state(pair_id, STATUS[stage], stage, delay)
            self.events.publish("candidate_updated")
        except asyncio.CancelledError:
            raise
        except Deferred as exc:
            self.db.set_candidate_state(pair_id, STATUS[stage], stage, max(60, exc.seconds))
            with self.db.conn:
                self.db.conn.execute('UPDATE pairs SET last_error=? WHERE id=?', (str(exc), pair_id))
            self.events.publish('candidate_updated')
        except FirstCandleUnavailable:
            # A missing 1m history must not prevent a valid 5m/1h OR signal.
            # If none can be verified, retain an explicit unknown outcome.
            self.db.mark_history_incomplete(pair_id)
            if index < len(STAGES) - 1:
                next_stage = STAGES[index + 1]
                self.db.set_candidate_state(pair_id, STATUS[next_stage], next_stage, 0)
            else:
                self.db.unverified(pair_id)
                if pair['admitted_at'] is not None:
                    self.events.publish('qualified_updated')
            self.events.publish('candidate_updated')
        except Exception as exc:
            errors = pair["error_count"] + 1
            backoff = min(3 * (2 ** min(errors - 1, 4)), 60)
            self.db.candidate_error(pair_id, str(exc), backoff)
            self.last_error = f"Candle {stage}: {exc}"
            logger.warning("DEXSCREENER_REQUEST_FAILED pair=%s stage=%s error=%s", pair["pair_address"], stage, exc)
            self.events.publish("candidate_updated")

    def expire_staging(self):
        timestamp = now_ms()
        for pair in self.db.expired_staging_rows():
            pair_id = pair['id']
            if pair_id in self.inflight:
                continue
            if self.db.evaluate_staging_quote(pair_id, review_age=True):
                self.staging_changed(pair_id)
                continue
            checkpoint = pair['pair_created_at'] + STAGING_AGE_MS
            quote_pending = (not pair['identity_verified'] or not pair['quote_at'] or pair['quote_at'] < checkpoint
                             or timestamp - pair['quote_at'] > STAGING_QUOTE_MAX_AGE_MS or pair['market_unavailable_since']
                             or nonnegative_number(pair['liquidity_usd']) is None)
            deadline = max(checkpoint + STAGING_GRACE_MS, pair['staging_review_until'] or 0)
            if quote_pending and timestamp < deadline:
                continue
            reason = 'age_limit_checks_unavailable' if quote_pending else 'watchlist_dismissed'
            if self.db.exit_staging(pair_id, reason):
                self.staging_changed(pair_id)

    def staging_changed(self, pair_id):
        pair = self.db.get_pair(pair_id)
        if self.streaming and pair and pair['chain'] == 'solana':
            self.streaming.unregister_pair(pair['pair_address'])
        self.events.publish('qualified_updated')
        self.events.publish('candidate_updated')

    async def audit_quote(self, address):
        pair = self.db.get_pair_by_address('solana', address)
        if pair:
            saved = self.db.audit_market_quote(pair['id'])
            if saved and now_ms() - saved['quoted_at'] <= 1000:
                return saved
            if ('solana', address) in self.quote_inflight:
                return None  # The background request already covers this pool.
        markets = await self.api.pairs('solana', [address])
        for market in markets:
            if market.get('pairAddress') == address:
                return dexscreener_quote(market, now_ms())
        return None

    def qualified_market_groups(self):
        rows = self.db.screener_market_rows() + self.db.trending_market_rows() + self.db.watchlist_market_rows()
        active = {(row['chain'], row['pair_address'], bool(row.get('watchlist_only'))) for row in rows}
        self.quote_last_sent = {key: timestamp for key, timestamp in self.quote_last_sent.items() if key in active}
        target = max(1, self.settings.qualified_refresh)
        intervals = refresh_intervals(rows, self.api.monitoring_rate(), target,
                                      watch_share=.25)
        return due_batches(rows, intervals, self.quote_last_sent, self.quote_inflight, now_ms()), max(intervals.values())

    def current_market_row(self, request, lane):
        if request.get('watchlist_only'):
            rows = self.db.watchlist_market_rows(request['id'])
            return rows[0] if rows else None
        pair = self.db.get_pair(request['id'])
        if not pair or pair['pair_address'] != request['pair_address'] or not self.db.is_chain_watched(pair['chain']):
            return None
        saved = pair['status'] == 'QUALIFIED' or pair['admitted_at'] is not None
        if request.get('trending_monitor') and self.db.active_trending(pair['id']):
            return pair
        if lane == 'candidate':
            if (pair['chain'], pair['pair_address']) in self.quote_inflight or self.db.market_row_active(pair['id']):
                return None
            return pair if self.db.active_trending(pair['id']) or (not saved and pair['staging_removed_at'] is None) else None
        if not self.db.market_row_active(pair['id']):
            return None
        return pair

    async def refresh_market_group(self, group, lane, refresh):
        if lane == 'candidate':
            await self.metadata_limiter.wait()
        group = [request for request in group if self.current_market_row(request, lane)]
        if not group:
            return
        chain = group[0]['chain']
        if lane == 'qualified':
            self.quote_last_sent.update({(chain, row['pair_address'], bool(row.get('watchlist_only'))): now_ms() for row in group})
        fetch = self.api.monitored_pairs if lane == 'qualified' else self.api.pairs
        markets = await fetch(chain, list(dict.fromkeys(request['pair_address'] for request in group)))
        delay = max(refresh if lane == 'candidate' else 0, getattr(markets, 'cache_seconds', 0))
        by_address = {item.get('pairAddress'): item for item in markets}
        changed = False
        for request in group:
            current = self.current_market_row(request, lane)
            if not current:
                continue
            pair_id = current['id']
            market = by_address.get(current['pair_address'])
            if request.get('watchlist_only'):
                self.db.set_watchlist_market(current, market, delay if market else 60)
                changed = True
                continue
            if not market and not current['identity_verified']:
                matches = [item for item in markets if item.get('pairAddress', '').lower() == current['discovery_key'].lower()]
                market = matches[0] if len(matches) == 1 else None
            if market:
                if lane == 'candidate' and not current['trending_only'] and not self.db.active_trending(pair_id) and self.remove_illiquid_pair(current, market):
                    continue
                with self.db.transaction():
                    self.db.set_metadata(pair_id, market)
                    exited = self.db.set_market(pair_id, market, delay)
                if exited:
                    self.staging_changed(pair_id)
                changed = True
            else:
                age = now_ms() - current['first_seen_at']
                missing_delay = (600 if age >= 3600000 else 300 if age >= 600000 else 60) if self.native else 60
                self.db.market_missing(pair_id, missing_delay)
                changed = True
        if changed:
            if markets:
                self.last_market_success = now_ms()
                self.errors.pop('market', None)
            self.events.publish('qualified_updated')
            if lane == 'candidate':
                self.events.publish('candidate_updated')

    async def run_quote_batch(self, group, lane, refresh):
        try:
            await self.refresh_market_group(group, lane, refresh)
        except Exception as exc:
            pending = [request for request in group if self.current_market_row(request, lane)]
            self.db.defer_market([row['id'] for row in pending if not row.get('watchlist_only')], 15)
            self.db.defer_watchlist_market([row['id'] for row in pending if row.get('watchlist_only')], 15)
            self.last_error = f"Market API: {type(exc).__name__}" + (f": {exc}" if str(exc) else "")
            self.errors['market'] = self.last_error
            logger.warning("MARKET_DATA_ERROR lane=%s count=%s error=%s", lane, len(group), self.last_error)
            self.events.publish("health")
        finally:
            if lane == 'qualified':
                self.quote_inflight.difference_update((row['chain'], row['pair_address']) for row in group)

    async def market_loop(self, lane='qualified'):
        while True:
            try:
                if lane == 'qualified':
                    self.market_wake.clear()
                    started = monotonic()
                    groups, refresh = self.qualified_market_groups()
                    elapsed = monotonic() - started
                    if elapsed >= 1:
                        logger.warning("Slow market scheduling: %.2fs for %d due batches", elapsed, len(groups))
                    if groups and len(self.quote_tasks) < 8:
                        group = groups[0]
                        self.quote_inflight.update((row['chain'], row['pair_address']) for row in group)
                        task = asyncio.create_task(self.run_quote_batch(group, lane, refresh))
                        self.quote_tasks.add(task)
                        task.add_done_callback(self.quote_tasks.discard)
                        # The shared HTTP limiter enforces the actual send rate,
                        # including discovery, audit and metadata calls.
                        await asyncio.sleep(1 / self.quote_request_rate)
                    else:
                        with suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(self.market_wake.wait(), timeout=.1)
                else:
                    due = self.db.due_market(include_unresolved=True, lane=lane)
                    seen = {row['id'] for row in due}
                    due.extend(row for row in self.db.due_trending_market() if row['id'] not in seen)
                    monitored = {row['id'] for row in self.db.trending_market_rows()}
                    groups = chain_batches(row for row in due if row['id'] not in monitored)
                    for group in groups:
                        await self.run_quote_batch(group, lane, self.settings.candidate_market_refresh)
                    await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("MARKET_LOOP_ERROR")
                await asyncio.sleep(2)

    def health(self):
        now = now_ms()
        counts = self.db.counts()
        browser_connected = self.browser.is_connected()
        source = self.browser.health()
        provider = self.candles.health()
        live = source['live']
        candidate_errors = counts.get('ERROR', 0)
        errors = dict(self.errors)
        errors.update(provider['warnings'])
        if source:
            errors.update(source['warnings'])
            delayed = self.db.conn.execute("SELECT COUNT(*) FROM pairs WHERE status LIKE 'WATCHING_%' AND first_seen_at<? AND last_error IS NOT NULL" + self.db.watch_clause(), (now - 300000,)).fetchone()[0]
            if delayed:
                errors['candidate_wait'] = f'{delayed} candidates delayed by indexing, activity screening or candle limits'
            if self.native and not live and not source['warnings']:
                errors['helius'] = 'Waiting for Helius creation subscription'
        if candidate_errors:
            errors['candles'] = f"{candidate_errors} candidate(s) waiting for candle data; retrying automatically"
        market_refresh = self.effective_market_refresh()
        market_stale_after_seconds = max(60, market_refresh * 3)
        market_stale = self.db.conn.execute(
            f"""SELECT COUNT(*) FROM pairs p LEFT JOIN qualified_market_snapshot m ON m.pair_id=p.id
            WHERE p.id IN ({MARKET_PAIR_IDS}) AND p.market_unavailable_since IS NULL
            AND (m.updated_at IS NULL OR m.updated_at < ?)""" + self.db.watch_clause('p.chain'), (now - int(market_stale_after_seconds * 1000),)
        ).fetchone()[0]
        if market_stale:
            errors['market_stale'] = f"{market_stale} saved pool(s) awaiting fresh market data"
        if live and not errors:
            status = "ok"
        elif errors:
            status = "degraded"
        else:
            status = "starting"
        screener_count, market_unavailable_count = self.db.conn.execute(
            f"SELECT COUNT(CASE WHEN exceptional_volume_at IS NULL AND staging_removed_at IS NULL THEN 1 END), "
            f"COUNT(market_unavailable_since)"
            f" FROM pairs WHERE id IN ({MARKET_PAIR_IDS}) AND {SCREENER_MEMBERSHIP}"
            + self.db.watch_clause()).fetchone()
        result = {
            "status": status,
            **self.chain_settings(),
            "discovery_status": "LIVE" if live else "STALE",
            "browser_connected": browser_connected and not self.jupiter,
            "browser_mode": "not-required" if self.native or self.jupiter else ("attached" if self.settings.browser_cdp_url else "managed"),
            "last_discovery_at": self.last_pair_seen,
            "candidate_count": counts["active_candidates"],
            "screening_count": counts['screening_candidates'],
            "unverified_count": counts.get('UNVERIFIED', 0),
            "market_unavailable_count": market_unavailable_count,
            "qualified_count": counts.get("QUALIFIED", 0),
            "screener_count": screener_count,
            "rvol_enabled": False,
            "discovery_source": self.settings.scanner_source,
            "last_successful_scan": self.last_successful_scan,
            "last_pair_seen": self.last_pair_seen,
            "last_chart_success": self.last_chart_success,
            "last_market_success": self.last_market_success,
            "last_error": next(iter(errors.values()), None),
            "errors": errors,
            "thresholds": dict(zip(STAGES, self.settings.thresholds)),
            "market_refresh_seconds": market_refresh,
            "market_stale_after_seconds": market_stale_after_seconds,
            "trending_stale_after_seconds": market_stale_after_seconds,
            "market_target_seconds": self.settings.qualified_refresh,
            "discovery_interval_seconds": self.settings.discovery_interval,
            "candidate_backlog": self.db.conn.execute(
                "SELECT COUNT(*) FROM pairs WHERE status IN ('NEW','WATCHING_1M','WATCHING_5M','WATCHING_1H','ERROR') AND next_check_at < ?" + self.db.watch_clause(),
                (now - 30_000,)).fetchone()[0],
            "discovery_rows": self.discovery_rows,
            "discovery_dom_rows": self.browser.dom_rows,
            "discovery_rejected_rows": self.browser.rejected_rows,
            "discovery_duplicate_rows": self.browser.duplicate_rows,
            "counts": counts,
            "started_at": self.started_at,
            "server_time": now,
        }
        if source:
            result['providers'] = {**source, **provider, 'warnings': {**source['warnings'], **provider['warnings']}}
            result['candle_source'] = self.candles.candle_source
            result['admission'] = {'min_volume_fraction': self.settings.admission_volume_fraction if self.native else None,
                                   'min_liquidity_usd': max(MIN_LIQUIDITY_USD, self.settings.admission_min_liquidity),
                                   'min_transactions_5m': self.settings.admission_min_transactions}
        if not self.native:
            result['discovery_views'] = source['views']
            result['trending_discovery'] = self.browser.trending_health()
            result['browser_restarts'] = source['browser_restarts']
            result['discovery_diagnostics'] = self.db.discovery_diagnostics()
        if self.streaming:
            result["streaming"] = self.streaming.health()
        return result
