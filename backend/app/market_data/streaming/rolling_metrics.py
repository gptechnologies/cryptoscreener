from __future__ import annotations


WINDOWS = (60, 300, 3600)


class RollingMetrics:
    """One-second ring buffer with incrementally maintained rolling totals."""

    def __init__(self, started_at_ms: int):
        self.started_at_ms = started_at_ms
        self.last_second: int | None = None
        self.bucket_seconds = [-1] * 3600
        self.bucket_volumes = [0.0] * 3600
        self.bucket_prices: list[float | None] = [None] * 3600
        self.totals = {window: 0.0 for window in WINDOWS}
        self.current_price: float | None = None

    def _advance(self, second: int):
        if self.last_second is None:
            self.last_second = second
            return
        if second <= self.last_second:
            return
        if second - self.last_second >= 3600:
            self.bucket_seconds = [-1] * 3600
            self.bucket_volumes = [0.0] * 3600
            self.bucket_prices = [None] * 3600
            self.totals = {window: 0.0 for window in WINDOWS}
            self.last_second = second
            return
        for cursor in range(self.last_second + 1, second + 1):
            for window in WINDOWS:
                expired = cursor - window
                index = expired % 3600
                if self.bucket_seconds[index] == expired:
                    self.totals[window] = max(0.0, self.totals[window] - self.bucket_volumes[index])
            index = cursor % 3600
            if self.bucket_seconds[index] != cursor:
                self.bucket_seconds[index] = cursor
                self.bucket_volumes[index] = 0.0
                self.bucket_prices[index] = None
        self.last_second = second

    def add(self, timestamp_ms: int, volume_usd: float, price_usd: float):
        second = timestamp_ms // 1000
        self._advance(second)
        if self.last_second is None or second < self.last_second - 3599:
            return
        index = second % 3600
        if self.bucket_seconds[index] != second:
            self.bucket_seconds[index] = second
            self.bucket_volumes[index] = 0.0
            self.bucket_prices[index] = None
        amount = max(0.0, volume_usd)
        self.bucket_volumes[index] += amount
        self.bucket_prices[index] = price_usd
        for window in WINDOWS:
            if second > self.last_second - window:
                self.totals[window] += amount
        if second >= self.last_second:
            self.current_price = price_usd

    def _opening_price(self, window: int) -> float | None:
        if self.last_second is None:
            return None
        start = self.last_second - window + 1
        for second in range(start, self.last_second + 1):
            index = second % 3600
            if self.bucket_seconds[index] == second and self.bucket_prices[index] is not None:
                return self.bucket_prices[index]
        return None

    def snapshot(self, now_ms: int) -> dict:
        self._advance(now_ms // 1000)
        result = {"priceUsd": self.current_price}
        elapsed = max(0.0, (now_ms - self.started_at_ms) / 1000)
        for seconds, label in ((60, "1m"), (300, "5m"), (3600, "1h")):
            result[f"volume{label}"] = round(self.totals[seconds], 8)
            result[f"coverage{label}"] = min(1.0, elapsed / seconds)
            opening = self._opening_price(seconds)
            result[f"change{label}"] = (
                ((self.current_price / opening) - 1) * 100
                if self.current_price is not None and opening not in (None, 0)
                else None
            )
        return result
