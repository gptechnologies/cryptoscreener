import json
import logging
from logging.handlers import RotatingFileHandler


def difference_percent(reference, value):
    if reference in (None, 0) or value is None:
        return None
    return ((float(value) - float(reference)) / float(reference)) * 100


class ComparisonLogger:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.logger = logging.getLogger("streaming.comparison")
        self.logger.propagate = False
        if not self.logger.handlers:
            handler = RotatingFileHandler(path, maxBytes=10_000_000, backupCount=3)
            handler.setFormatter(logging.Formatter("%(message)s"))
            self.logger.addHandler(handler)
            self.logger.setLevel(logging.INFO)

    def capture(self, timestamp: int, dexscreener_rows: list[dict], streaming_rows: list[dict]):
        by_address = {row["pairAddress"]: row for row in streaming_rows}
        for dex in dexscreener_rows:
            stream = by_address.get(dex["pair_address"])
            if not stream:
                continue
            record = {
                "timestamp": timestamp,
                "pair": dex["pair_address"],
                "symbol": dex.get("symbol"),
                "dex": dex.get("dex_id"),
                "dexscreener": {
                    "priceUsd": dex.get("price_usd"),
                    "volume5m": dex.get("volume_m5"),
                    "volume1h": dex.get("volume_h1"),
                    "updatedAt": dex.get("market_updated_at"),
                },
                "streaming": {
                    "source": stream.get("source"),
                    "priceUsd": stream.get("priceUsd"),
                    "volume1m": stream.get("volume1m"),
                    "volume5m": stream.get("volume5m"),
                    "volume1h": stream.get("volume1h"),
                    "coverage1m": stream.get("coverage1m"),
                    "coverage5m": stream.get("coverage5m"),
                    "coverage1h": stream.get("coverage1h"),
                    "lastTradeAt": stream.get("lastTradeAt"),
                },
                "differencePercent": {
                    "price": difference_percent(dex.get("price_usd"), stream.get("priceUsd")),
                    "volume5m": difference_percent(dex.get("volume_m5"), stream.get("volume5m")),
                    "volume1h": difference_percent(dex.get("volume_h1"), stream.get("volume1h")),
                },
            }
            self.logger.info(json.dumps(record, separators=(",", ":")))
