"""Helius creation events + GeckoTerminal candles. No browser or trade firehose.

Candidate queue and credit ledger survive restarts. Credit counts are local
estimates, not the provider's account-wide bill; leave headroom for in-flight
messages, other apps, and beta pricing changes.
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import random
import time

import websockets

from .budget import Deferred
from .candles import CandleProvider
from .programs import PROGRAMS, ADDRESS, pool_address
from ..db import now_ms


class SolanaSource(CandleProvider):
    dom_rows = rejected_rows = duplicate_rows = 0

    def __init__(self, settings, db):
        super().__init__(settings, db)
        self.programs = {key: spec for key, spec in PROGRAMS.items()
                         if (settings.discovery_include_pumpfun or spec[0] != 'Pump.fun')
                         and (not settings.discovery_program_ids or key in settings.discovery_program_ids)}
        if not self.programs or set(settings.discovery_program_ids) - set(PROGRAMS):
            raise ValueError('DISCOVERY_PROGRAM_IDS must name supported programs and leave at least one enabled')
        self.capacity_paused = False
        self.task = None
        self.connected = False
        self.last_heartbeat = 0
        self.last_event = 0
        self.last_backfill = 0
        self.error = None
        self.backfill_error = None
        self.next_backfill = 0
        self.backfill_page = 1
        self.reconnects = 0

    def is_connected(self):
        # Candle REST requests can continue while Helius reconnects or is capped.
        return self.task is not None and not self.task.done()

    async def start(self):
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._stream(), name='helius-pool-creation')

    async def close(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            self.task = None
        self.connected = False
        await self.client.aclose()

    def accept(self, address, source, signature=None):
        if not self.db.is_chain_watched('solana') or not ADDRESS.fullmatch(address):
            return False
        with self.db.conn:
            timestamp = now_ms()
            self.db.history.see('solana', address, timestamp, source, verified=True)
            cursor = self.db.conn.execute('INSERT OR IGNORE INTO discovery_receipts VALUES (?,?,?,?)', (address, source, signature, timestamp))
            if not cursor.rowcount:
                return False
            # Insert directly: no in-memory queue can lose events on shutdown.
            if self.queue_size() >= self.settings.max_screening_candidates:
                self.budget.set_state('queue_overflow_at', time.time())
                # Don't mark a dropped address as processed: later backfill may recover it.
                self.db.conn.execute('DELETE FROM discovery_receipts WHERE address=?', (address,))
                return False
            return self.db.add_discovered('solana', address, '…', status='SCREENING', first_seen_at=timestamp)

    def queue_size(self):
        counts = self.db.counts()
        return counts['active_candidates'] + counts['screening_candidates']

    def has_room(self):
        return self.db.is_chain_watched('solana') and self.queue_size() < self.settings.max_screening_candidates

    def subscription_filter(self):
        result = {'programs': list(self.programs),
                  'instructionNames': sorted({name for _, _, instructions in self.programs.values() for name in instructions}),
                  'includeFailed': False, 'includeCpi': True}
        # Pump.fun mint creation has no quote-mint account. Opting into that
        # coverage removes this upstream filter; admission still screens quotes.
        if self.settings.discovery_quote_mints and not self.settings.discovery_include_pumpfun:
            result['accounts'] = {'include': list(self.settings.discovery_quote_mints)}
        return result

    def consume(self, message):
        # Every delivered notification costs a credit, even duplicates/bad schemas.
        self.budget.charge('helius')
        self.last_event = now_ms()
        value = message.get('params', {}).get('result', {}).get('value', {})
        tx = value.get('transaction') or {}
        if tx.get('status') != 'ok' or tx.get('error'):
            return
        for ix in value.get('instructions', []):
            address = pool_address(ix)
            if address:
                self.accept(address, 'helius', tx.get('signature'))
            else:
                self.budget.set_state('undecoded_events', self.budget.state('undecoded_events') + 1)
                self.budget.set_state('undecoded_at', time.time())
                name = str(ix.get('programName', 'unknown'))[:60] + ':' + str(ix.get('instructionName', 'unknown'))[:80]
                self.budget.set_state('schema:' + name, time.time())

    def remaining(self):
        s = self.settings
        return self.budget.remaining('helius', s.helius_daily_credits, s.helius_monthly_credits)

    async def _stream(self):
        backoff = 2
        while True:
            try:
                if not self.settings.helius_api_key:
                    self.error = 'Helius key missing; only limited GeckoTerminal backfill is available'
                    await asyncio.sleep(60)
                    continue
                if not self.has_room():
                    self.capacity_paused = True
                if self.capacity_paused:
                    if self.queue_size() >= max(1, int(self.settings.max_screening_candidates * .8)):
                        self.error = 'Screening queue full; Helius paused until capacity recovers'
                        await asyncio.sleep(5)
                        continue
                    self.capacity_paused = False
                if self.remaining() <= self.settings.helius_credit_reserve:
                    self.error = 'Helius budget reached; discovery paused until the next UTC budget period'
                    await asyncio.sleep(60)
                    continue
                url = 'wss://beta.helius-rpc.com/?api-key=' + self.settings.helius_api_key
                async with websockets.connect(url, ping_interval=20, ping_timeout=20, open_timeout=15, max_queue=16, max_size=2**22) as ws:
                    # One subscription prevents overlapping program filters billing
                    # the same transaction more than once.
                    await ws.send(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'parsedTransactionSubscribe', 'params': [
                        self.subscription_filter(),
                        {'commitment': 'confirmed', 'details': 'matched'}]}))
                    ack = json.loads(await asyncio.wait_for(ws.recv(), 20))
                    if ack.get('error') or not isinstance(ack.get('result'), int):
                        raise RuntimeError('Helius rejected the creation subscription; check plan access and API key')
                    self.connected = True
                    self.error = None
                    self.last_heartbeat = now_ms()
                    backoff = 2
                    while self.remaining() > self.settings.helius_credit_reserve and self.has_room():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 15)
                        except asyncio.TimeoutError:
                            pong = await ws.ping()
                            await asyncio.wait_for(pong, 10)
                            self.last_heartbeat = now_ms()
                            continue
                        self.last_heartbeat = now_ms()
                        message = json.loads(raw)
                        if message.get('method') == 'parsedTransactionNotification':
                            self.consume(message)
                    if not self.has_room():
                        self.capacity_paused = True
                        self.error = 'Screening queue full; Helius paused until capacity recovers'
                    else:
                        self.error = 'Helius budget reached; discovery paused until the next UTC budget period'
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Do not expose exception URLs containing the API key.
                self.error = 'Helius stream disconnected (' + type(exc).__name__ + '); reconnecting'
                self.reconnects += 1
            finally:
                self.connected = False
                self.budget.set_state('discovery_gap_at', time.time())
            await asyncio.sleep(backoff + random.random())
            backoff = min(backoff * 2, 120)

    async def discover(self):
        # Best-effort supplemental discovery, NOT an exhaustive replay of missed slots.
        if not self.has_room():
            return []
        if time.time() >= self.next_backfill:
            try:
                data = await self.get('/networks/solana/new_pools', {'page': self.backfill_page}, 'backfill', 30)
                for item in data.get('data', []):
                    dex = item.get('relationships', {}).get('dex', {}).get('data', {}).get('id')
                    if not self.settings.discovery_include_pumpfun and dex in ('pumpfun', 'pump-fun'):
                        continue
                    address = item.get('attributes', {}).get('address', '')
                    if isinstance(address, str):
                        self.accept(address, 'geckoterminal')
                self.last_backfill = now_ms()
                self.backfill_error = None
                self.backfill_page = 1 if self.backfill_page >= 3 else self.backfill_page + 1
                self.next_backfill = time.time() + 35
            except Deferred as exc:
                self.next_backfill = time.time() + exc.seconds
            except Exception as exc:
                self.backfill_error = str(exc)
                self.next_backfill = time.time() + 60
        return []  # Events have already been committed atomically to SQLite.

    def health(self):
        day, month = self.budget.periods()
        live = self.connected and now_ms() - self.last_heartbeat < 45000
        receipts = self.db.conn.execute('SELECT COUNT(*),MAX(received_at) FROM discovery_receipts').fetchone()
        warnings = {}
        if self.error:
            warnings['helius'] = self.error
        if self.backfill_error:
            warnings['backfill'] = self.backfill_error
        if self.capacity_paused or not self.has_room():
            warnings['capacity'] = 'Screening queue full; Helius discovery paused to conserve credits'
        elif time.time() - self.budget.state('queue_overflow_at') < 3600:
            warnings['capacity'] = 'Screening capacity reached; some in-flight creations were not queued'
        if time.time() - self.budget.state('undecoded_at') < 300:
            warnings['schema'] = 'Some creation events could not be decoded; coverage is incomplete'
        if self.budget.state(self.provider + ':blocked') > time.time():
            warnings['candle_limit'] = 'Candle provider rate limited; requests paused automatically'
        if self.budget.remaining(self.provider, self.settings.candle_daily_requests, self.settings.candle_monthly_requests) <= 0:
            warnings['candle_budget'] = 'Candle request budget reached; waiting for next UTC period'
        return {'live': live, 'warnings': warnings, 'last_heartbeat': self.last_heartbeat,
                'last_event': self.last_event, 'last_backfill': self.last_backfill,
                'pools_seen': receipts[0], 'last_pair_seen': receipts[1],
                'helius_credits_today': self.budget.used('helius', day),
                'helius_credits_month': self.budget.used('helius', month),
                'helius_daily_limit': self.settings.helius_daily_credits,
                'helius_monthly_limit': self.settings.helius_monthly_credits,
                'candle_source': self.candle_source,
                'candle_requests_today': self.budget.used(self.provider, day),
                'candle_requests_month': self.budget.used(self.provider, month),
                'candle_daily_limit': self.settings.candle_daily_requests,
                'candle_monthly_limit': self.settings.candle_monthly_requests,
                'candle_requests_per_minute': self.effective_rpm(),
                'candle_configured_limit': self.configured_rpm,
                'candle_lane_rates': self.lane_rates(),
                'reconnects': self.reconnects, 'last_gap_at': self.budget.state('discovery_gap_at') * 1000,
                'unsupported_events': self.budget.state('undecoded_events'),
                'programs': [spec[0] for spec in self.programs.values()],
                'quote_mints': list(self.settings.discovery_quote_mints),
                'include_pumpfun': self.settings.discovery_include_pumpfun,
                'screening_capacity': self.settings.max_screening_candidates,
                'active_capacity': self.settings.active_candidate_limit,
                'coverage': 'Supported Solana pool creations + limited GeckoTerminal backfill; not an exact Dexscreener listing feed',
                'credit_note': 'Local received-event estimate; excludes other apps and in-flight provider charges'}
