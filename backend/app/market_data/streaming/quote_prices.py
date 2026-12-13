from __future__ import annotations

import asyncio
import logging
import math
import time


logger = logging.getLogger(__name__)
WSOL = "So11111111111111111111111111111111111111112"
USD_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}


class QuotePriceService:
    def __init__(self, settings, rpc):
        self.settings = settings
        self.rpc = rpc
        self.manual_sol_usd = settings.streaming_sol_usd_price or None
        self.sol_usd = self.manual_sol_usd
        self.updated_at = None
        self.source = "manual" if self.sol_usd else None
        self._task = None

    async def start(self):
        if self.settings.helius_api_key:
            self._task = asyncio.create_task(self._loop(), name="stream-quote-price")

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
    async def _loop(self):
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("STREAM_QUOTE_PRICE_ERROR error=%s", exc)
            await asyncio.sleep(300)

    async def refresh(self):
        asset = await self.rpc.get_asset(WSOL)
        price_info = ((asset or {}).get("token_info") or {}).get("price_info") or {}
        usd = float(price_info.get("price_per_token") or 0)
        if math.isfinite(usd) and usd > 0:
            self.sol_usd = usd
            self.updated_at = time.time()
            self.source = "helius_das"
        elif self.source != "manual":
            logger.warning("STREAM_QUOTE_PRICE_UNAVAILABLE mint=%s", WSOL)

    def _helius_stale(self) -> bool:
        return self.source == "helius_das" and (
            self.updated_at is None or time.time() - self.updated_at > 900
        )

    def get(self, mint: str) -> float | None:
        if mint in USD_MINTS:
            return 1.0
        if mint == WSOL:
            if self._helius_stale():
                return self.manual_sol_usd
            return self.sol_usd
        return None

    def current_source(self) -> str | None:
        if self._helius_stale():
            return "manual" if self.manual_sol_usd else "stale"
        return self.source
