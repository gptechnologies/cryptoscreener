from __future__ import annotations

from collections import defaultdict

from ...models import NormalizedTrade, StreamingPair


def _account_keys(transaction: dict) -> tuple[list[str], set[str]]:
    message = ((transaction.get("transaction") or {}).get("message") or {})
    keys, signers = [], set()
    for item in message.get("accountKeys") or []:
        if isinstance(item, str):
            keys.append(item)
        else:
            pubkey = item.get("pubkey", "")
            keys.append(pubkey)
            if item.get("signer"):
                signers.add(pubkey)
    return keys, signers


def _token_deltas(transaction: dict) -> dict[str, dict[str, float]]:
    meta = transaction.get("meta") or {}
    balances: dict[tuple[int, str, str], list[float]] = {}
    for side, collection in enumerate((meta.get("preTokenBalances") or [], meta.get("postTokenBalances") or [])):
        for item in collection:
            token = item.get("uiTokenAmount") or {}
            amount = token.get("uiAmountString")
            if amount is None:
                amount = float(token.get("amount") or 0) / (10 ** int(token.get("decimals") or 0))
            key = (int(item.get("accountIndex", -1)), item.get("owner") or "", item.get("mint") or "")
            balances.setdefault(key, [0.0, 0.0])[side] = float(amount)
    by_owner: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for (_, owner, mint), (before, after) in balances.items():
        if owner and mint:
            by_owner[owner][mint] += after - before
    return by_owner


class BalanceDeltaAdapter:
    dex_id = "unknown"

    def parse(self, pair: StreamingPair, signature: str, transaction: dict,
              quote_usd: float | None) -> NormalizedTrade | None:
        if (transaction.get("meta") or {}).get("err") is not None:
            return None
        keys, signers = _account_keys(transaction)
        if pair.pair_address not in keys:
            return None
        candidates = []
        for owner, deltas in _token_deltas(transaction).items():
            base_delta = deltas.get(pair.token_address, 0.0)
            quote_delta = deltas.get(pair.quote_address, 0.0)
            if not base_delta or not quote_delta or base_delta * quote_delta >= 0:
                continue
            # Pool vaults normally share a non-signer authority. Prefer that exact
            # pool movement over a signer's aggregate balance in routed swaps.
            candidates.append((owner not in signers, abs(quote_delta), base_delta, quote_delta))
        if not candidates:
            return None
        _, _, base_delta, quote_delta = max(candidates, key=lambda item: (item[0], item[1]))
        base_amount, quote_amount = abs(base_delta), abs(quote_delta)
        timestamp_ms = int((transaction.get("blockTime") or 0) * 1000)
        if not timestamp_ms or base_amount <= 0 or quote_amount <= 0:
            return None
        price_quote = quote_amount / base_amount
        return NormalizedTrade(
            pair_address=pair.pair_address,
            dex=self.dex_id,
            timestamp_ms=timestamp_ms,
            base_amount=base_amount,
            quote_amount=quote_amount,
            side="buy" if base_delta > 0 else "sell",
            price_quote=price_quote,
            price_usd=price_quote * quote_usd if quote_usd else None,
            volume_usd=quote_amount * quote_usd if quote_usd else None,
            signature=signature,
        )
