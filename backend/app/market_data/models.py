from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StreamingPair:
    id: int
    pair_address: str
    token_address: str
    quote_address: str
    symbol: str
    dex_id: str
    first_seen_at: int
    pair_created_at: int | None
    qualified_at: int
    source: str = "helius_stream"

    @classmethod
    def from_db(cls, pair: dict) -> "StreamingPair":
        return cls(
            id=int(pair["id"]),
            pair_address=pair["pair_address"],
            token_address=pair.get("token_address") or "",
            quote_address=pair.get("quote_address") or "",
            symbol=pair.get("symbol") or "…",
            dex_id=(pair.get("dex_id") or "unknown").lower(),
            first_seen_at=int(pair["first_seen_at"]),
            pair_created_at=pair.get("pair_created_at"),
            qualified_at=int(pair.get("qualified_at") or pair["first_seen_at"]),
        )


@dataclass(frozen=True)
class NormalizedTrade:
    pair_address: str
    dex: str
    timestamp_ms: int
    base_amount: float
    quote_amount: float
    side: str
    price_quote: float
    price_usd: float | None
    volume_usd: float | None
    signature: str
