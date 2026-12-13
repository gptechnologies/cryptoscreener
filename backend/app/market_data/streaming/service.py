from __future__ import annotations

import asyncio
from collections import deque
from contextlib import suppress
import logging

from ...db import now_ms
from ..models import StreamingPair
from .adapters import ADAPTERS
from .helius_ws import HeliusWebSocket
from .broadcaster import Broadcaster
from .comparison import ComparisonLogger
from .quote_prices import QuotePriceService, WSOL
from .rpc import SolanaRpc
from .state import StreamingState


logger = logging.getLogger(__name__)


class StreamingService:
    def __init__(self, settings, db):
        self.settings = settings
        self.db = db
        self.state = StreamingState()
        self.broadcaster = Broadcaster()
        self.rpc = SolanaRpc(
            settings.helius_http_url,
            settings.streaming_commitment,
            settings.helius_requests_per_second,
        )
        self.prices = QuotePriceService(settings, self.rpc)
        self.socket = HeliusWebSocket(settings, self)
        self.comparisons = None
        self.tasks: list[asyncio.Task] = []
        self.signature_queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue(maxsize=4096)
        self.seen_signatures: set[tuple[str, str]] = set()
        self.seen_order: deque[tuple[str, str]] = deque()
        self.connected = False
        self.last_error = None

    @staticmethod
    def timestamp() -> int:
        return now_ms()

    async def start(self):
        for row in self.db.qualified():
            self.register_pair(row, publish=False)
        self.tasks.append(asyncio.create_task(self._broadcast_loop(), name="stream-broadcast"))
        if self.settings.streaming_enabled:
            self.tasks.extend(
                asyncio.create_task(self._transaction_worker(), name=f"stream-transaction-{index}")
                for index in range(12)
            )
            self.comparisons = ComparisonLogger(self.settings.streaming_comparison_log)
            if self.settings.helius_api_key:
                await self.prices.start()
                self.tasks.append(asyncio.create_task(self.socket.run(), name="helius-stream"))
                self.tasks.append(asyncio.create_task(self._comparison_loop(), name="stream-comparison"))
            else:
                self.last_error = "Streaming is enabled but HELIUS_API_KEY is missing"
                self.state.set_all_status(set(self.state.pairs), "misconfigured", self.last_error)

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            with suppress(asyncio.CancelledError):
                await task
        await self.prices.stop()
        await self.rpc.close()

    def _initial_status(self, pair: StreamingPair) -> str:
        if not self.settings.streaming_enabled:
            return "disabled"
        if pair.dex_id not in ADAPTERS:
            return "unsupported"
        if not pair.token_address or not pair.quote_address:
            return "missing_metadata"
        return "connecting" if not self.connected else "subscribing"

    def register_pair(self, row: dict, publish: bool = True):
        if row.get('chain', 'solana') != 'solana' or not self.db.is_chain_watched('solana'):
            return
        pair = StreamingPair.from_db(row)
        is_new = self.state.get_pair(pair.pair_address) is None
        self.state.register(pair, self._initial_status(pair))
        if publish and is_new:
            self.broadcaster.publish({"type": "pair_added", "pair": self._row(pair.pair_address)})

    def unregister_pair(self, pair_address: str):
        if self.state.unregister(pair_address):
            self.broadcaster.publish({"type": "pair_removed", "pairAddress": pair_address})

    def _row(self, pair_address: str) -> dict:
        state = self.state.pairs[pair_address]
        return state.row(now_ms())

    def snapshot(self) -> dict:
        return {
            "pairs": self.state.snapshot(),
            "stream": self.health(),
            "sequence": self.broadcaster.sequence,
        }

    def subscribe(self):
        return self.broadcaster.subscribe()

    def unsubscribe(self, queue):
        self.broadcaster.unsubscribe(queue)

    def subscribable_addresses(self) -> set[str]:
        return self.state.addresses(set(ADAPTERS)) if self.settings.streaming_enabled else set()

    def connection_changed(self, connected: bool, error: str | None = None):
        self.connected = connected
        self.last_error = error
        addresses = self.subscribable_addresses()
        self.state.set_all_status(addresses, "subscribing" if connected else "disconnected", error)
        self.broadcaster.publish({"type": "stream_status", "stream": self.health()})

    def pair_status(self, address: str, status: str, error: str | None = None):
        self.state.set_status(address, status, error)

    def record_event(self, address: str, timestamp: int):
        self.state.record_event(address, timestamp)

    def schedule_signature(self, pair_address: str, signature: str):
        key = (pair_address, signature)
        if key in self.seen_signatures:
            return
        self.seen_signatures.add(key)
        self.seen_order.append(key)
        while len(self.seen_order) > 50_000:
            self.seen_signatures.discard(self.seen_order.popleft())
        try:
            self.signature_queue.put_nowait(key)
        except asyncio.QueueFull:
            self.seen_signatures.discard(key)
            self.state.set_status(pair_address, "overloaded", "Transaction queue is full")

    async def _transaction_worker(self):
        while True:
            pair_address, signature = await self.signature_queue.get()
            try:
                await self._process_signature(pair_address, signature)
            finally:
                self.signature_queue.task_done()

    async def _process_signature(self, pair_address: str, signature: str):
        pair = self.state.get_pair(pair_address)
        if not pair:
            return
        adapter = ADAPTERS.get(pair.dex_id)
        if not adapter:
            return
        try:
            transaction = await self.rpc.get_transaction(signature)
            if not transaction:
                raise RuntimeError("Transaction was not available after retries")
            quote_usd = self.prices.get(pair.quote_address)
            trade = adapter.parse(pair, signature, transaction, quote_usd)
            if trade and trade.price_usd is not None:
                self.state.apply_trade(trade)
            elif trade:
                self.state.set_status(pair_address, "waiting_quote_price", "No USD price for quote mint")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("STREAM_TRANSACTION_ERROR pair=%s signature=%s error=%s", pair_address, signature, exc)
            self.state.set_status(pair_address, "error", str(exc)[:200])

    async def _broadcast_loop(self):
        interval = max(0.05, self.settings.streaming_broadcast_interval_ms / 1000)
        while True:
            updates = self.state.take_changes()
            if updates:
                self.broadcaster.publish({"type": "streaming_patch", "updates": updates})
            await asyncio.sleep(interval)

    async def _comparison_loop(self):
        while True:
            await asyncio.sleep(max(1.0, self.settings.streaming_comparison_interval))
            try:
                if self.comparisons:
                    self.comparisons.capture(now_ms(), self.db.qualified(), self.state.snapshot())
            except Exception:
                logger.exception("STREAM_COMPARISON_ERROR")

    def health(self) -> dict:
        status = "disabled"
        if self.settings.streaming_enabled:
            status = "connected" if self.connected else ("error" if self.last_error else "connecting")
        return {
            "enabled": self.settings.streaming_enabled,
            "status": status,
            "supportedDexes": sorted(ADAPTERS),
            "pairCount": len(self.state.pairs),
            "transactionQueueDepth": self.signature_queue.qsize(),
            "lastError": self.last_error,
            "provider": "helius",
            "solUsd": self.prices.get(WSOL),
            "solUsdSource": self.prices.current_source(),
            "solUsdFetchedAt": int(self.prices.updated_at * 1000) if self.prices.updated_at else None,
            **self.socket.health(),
        }
