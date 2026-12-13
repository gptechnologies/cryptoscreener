from __future__ import annotations

from dataclasses import dataclass

from ...db import now_ms
from ..models import NormalizedTrade, StreamingPair
from .rolling_metrics import RollingMetrics


@dataclass
class PairState:
    pair: StreamingPair
    metrics: RollingMetrics
    stream_status: str
    last_trade_at: int | None = None
    last_event_at: int | None = None
    last_signature: str | None = None
    error: str | None = None

    def row(self, timestamp: int) -> dict:
        return {
            "id": self.pair.id,
            "pairAddress": self.pair.pair_address,
            "tokenAddress": self.pair.token_address,
            "quoteAddress": self.pair.quote_address,
            "symbol": self.pair.symbol,
            "dex": self.pair.dex_id,
            "firstSeenAt": self.pair.first_seen_at,
            "pairCreatedAt": self.pair.pair_created_at,
            "qualifiedAt": self.pair.qualified_at,
            "source": self.pair.source,
            "streamStatus": self.stream_status,
            "lastTradeAt": self.last_trade_at,
            "lastEventAt": self.last_event_at,
            "lastSignature": self.last_signature,
            "error": self.error,
            **self.metrics.snapshot(timestamp),
        }


class StreamingState:
    def __init__(self):
        self.pairs: dict[str, PairState] = {}
        self._last_emitted: dict[str, dict] = {}
        self._dirty: set[str] = set()
        self._last_refresh_second = -1

    def register(self, pair: StreamingPair, status: str):
        current = self.pairs.get(pair.pair_address)
        if current:
            current.pair = pair
            current.stream_status = status
        else:
            self.pairs[pair.pair_address] = PairState(
                pair=pair,
                metrics=RollingMetrics(pair.qualified_at),
                stream_status=status,
            )
        self._dirty.add(pair.pair_address)

    def unregister(self, pair_address: str) -> bool:
        existed = self.pairs.pop(pair_address, None) is not None
        self._dirty.discard(pair_address)
        self._last_emitted.pop(pair_address, None)
        return existed

    def get_pair(self, pair_address: str) -> StreamingPair | None:
        state = self.pairs.get(pair_address)
        return state.pair if state else None

    def addresses(self, supported_dexes: set[str]) -> set[str]:
        return {
            address for address, state in self.pairs.items()
            if state.pair.dex_id in supported_dexes and state.pair.token_address and state.pair.quote_address
        }

    def set_status(self, pair_address: str, status: str, error: str | None = None):
        state = self.pairs.get(pair_address)
        if state and (state.stream_status != status or state.error != error):
            state.stream_status = status
            state.error = error
            self._dirty.add(pair_address)

    def set_all_status(self, addresses: set[str], status: str, error: str | None = None):
        for address in addresses:
            self.set_status(address, status, error)

    def record_event(self, pair_address: str, timestamp: int):
        state = self.pairs.get(pair_address)
        if state:
            state.last_event_at = timestamp
            self._dirty.add(pair_address)

    def apply_trade(self, trade: NormalizedTrade):
        state = self.pairs.get(trade.pair_address)
        if not state or trade.price_usd is None or trade.volume_usd is None:
            return
        state.metrics.add(trade.timestamp_ms, trade.volume_usd, trade.price_usd)
        state.last_trade_at = trade.timestamp_ms
        state.last_event_at = now_ms()
        state.last_signature = trade.signature
        state.stream_status = "live"
        state.error = None
        self._dirty.add(trade.pair_address)

    def snapshot(self) -> list[dict]:
        timestamp = now_ms()
        return sorted(
            (state.row(timestamp) for state in self.pairs.values()),
            key=lambda row: row["qualifiedAt"],
            reverse=True,
        )

    def take_changes(self) -> dict[str, dict]:
        timestamp = now_ms()
        # A one-second refresh expires rolling buckets even during quiet periods.
        if timestamp // 1000 != self._last_refresh_second:
            self._dirty.update(self.pairs)
            self._last_refresh_second = timestamp // 1000
        updates = {}
        for address in tuple(self._dirty):
            state = self.pairs.get(address)
            if not state:
                continue
            row = state.row(timestamp)
            previous = self._last_emitted.get(address)
            changes = row if previous is None else {key: value for key, value in row.items() if previous.get(key) != value}
            if changes:
                updates[address] = changes
                self._last_emitted[address] = row
        self._dirty.clear()
        return updates
