from __future__ import annotations

import asyncio
import time

import httpx


class SolanaRpc:
    def __init__(self, url: str, commitment: str, requests_per_second: float = 8):
        self.url = url
        self.commitment = commitment
        self.client = httpx.AsyncClient(timeout=15)
        self.request_id = 0
        self._spacing = 1 / max(requests_per_second, 0.1)
        self._next_request_at = 0.0
        self._rate_lock = asyncio.Lock()

    async def close(self):
        await self.client.aclose()

    async def _rate_limit(self):
        async with self._rate_lock:
            now = time.monotonic()
            delay = max(0.0, self._next_request_at - now)
            if delay:
                await asyncio.sleep(delay)
            self._next_request_at = time.monotonic() + self._spacing

    async def call(self, method: str, params: list | dict, *, retry_null: bool = False) -> dict | None:
        for attempt in range(5):
            await self._rate_limit()
            self.request_id += 1
            try:
                response = await self.client.post(self.url, json={
                    "jsonrpc": "2.0", "id": self.request_id, "method": method, "params": params,
                })
            except httpx.RequestError:
                if attempt == 4:
                    raise RuntimeError("Helius RPC request failed after retries") from None
                await asyncio.sleep(0.2 * (2 ** attempt))
                continue

            if response.status_code in (429, 503):
                if attempt == 4:
                    raise RuntimeError(f"Helius RPC HTTP {response.status_code} after retries")
                retry_after = response.headers.get("Retry-After", "")
                try:
                    delay = max(float(retry_after), 0.0)
                except ValueError:
                    delay = 0.2 * (2 ** attempt)
                await asyncio.sleep(min(delay, 30))
                continue
            if response.is_error:
                raise RuntimeError(f"Helius RPC HTTP {response.status_code}")
            try:
                payload = response.json()
            except ValueError:
                raise RuntimeError("Helius RPC returned invalid JSON") from None
            error = payload.get("error")
            if error:
                if error.get("code") == -32029 and attempt < 4:
                    await asyncio.sleep(0.2 * (2 ** attempt))
                    continue
                raise RuntimeError(f"Helius RPC {method} failed (code {error.get('code')})")
            result = payload.get("result")
            if result is not None or not retry_null:
                return result
            await asyncio.sleep(0.2 * (2 ** attempt))
        return None

    async def get_transaction(self, signature: str) -> dict | None:
        return await self.call("getTransaction", [signature, {
            "commitment": self.commitment,
            "encoding": "jsonParsed",
            "maxSupportedTransactionVersion": 0,
        }], retry_null=True)

    async def get_asset(self, mint: str) -> dict | None:
        return await self.call("getAsset", {
            "id": mint,
            "displayOptions": {"showFungible": True},
        })
