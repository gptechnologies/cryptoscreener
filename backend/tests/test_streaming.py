import asyncio
import json
import time

import httpx
import pytest

from app.config import Settings
from app.db import Database
from app.market_data.models import StreamingPair
from app.market_data.streaming.adapters import ADAPTERS
from app.market_data.streaming.rolling_metrics import RollingMetrics
from app.market_data.streaming.helius_ws import HeliusWebSocket, _redact
from app.market_data.streaming.quote_prices import QuotePriceService, WSOL, USD_MINTS
from app.market_data.streaming.rpc import SolanaRpc
from app.market_data.streaming.service import StreamingService


PAIR = "6YX9meWTvAYRtCyTbxibAw6RgoXoyyeaCo8R7LMpump"
BASE = "B" * 32
QUOTE = "So11111111111111111111111111111111111111112"
OWNER = "O" * 32


def stream_pair():
    return StreamingPair(
        id=1,
        pair_address=PAIR,
        token_address=BASE,
        quote_address=QUOTE,
        symbol="TEST",
        dex_id="pumpswap",
        first_seen_at=1_000_000,
        pair_created_at=900_000,
        qualified_at=1_000_000,
    )


def token_balance(index, mint, amount):
    return {
        "accountIndex": index,
        "mint": mint,
        "owner": OWNER,
        "uiTokenAmount": {"uiAmountString": str(amount), "decimals": 6},
    }


def test_rolling_metrics_expire_at_exact_window_boundaries():
    metrics = RollingMetrics(1_000_000)
    metrics.add(1_000_000, 10, 2)
    metrics.add(1_059_000, 5, 3)
    before = metrics.snapshot(1_059_999)
    assert before["volume1m"] == 15
    assert before["volume5m"] == 15
    assert before["change1m"] == 50

    after = metrics.snapshot(1_060_000)
    assert after["volume1m"] == 5
    assert after["volume5m"] == 15
    assert after["coverage1m"] == 1

    five_minutes = metrics.snapshot(1_359_000)
    assert five_minutes["volume5m"] == 0
    assert five_minutes["volume1h"] == 15
    assert five_minutes["coverage5m"] == 1


def test_pumpswap_adapter_normalizes_signer_balance_deltas():
    transaction = {
        "blockTime": 1_789_800_000,
        "transaction": {"message": {"accountKeys": [
            {"pubkey": OWNER, "signer": True},
            {"pubkey": PAIR, "signer": False},
            {"pubkey": "token-account-a", "signer": False},
            {"pubkey": "token-account-b", "signer": False},
        ]}},
        "meta": {
            "err": None,
            "preTokenBalances": [token_balance(2, BASE, 100), token_balance(3, QUOTE, 10)],
            "postTokenBalances": [token_balance(2, BASE, 150), token_balance(3, QUOTE, 8)],
        },
    }
    trade = ADAPTERS["pumpswap"].parse(stream_pair(), "signature", transaction, 150)
    assert trade is not None
    assert trade.side == "buy"
    assert trade.base_amount == 50
    assert trade.quote_amount == 2
    assert trade.price_quote == pytest.approx(0.04)
    assert trade.price_usd == pytest.approx(6)
    assert trade.volume_usd == pytest.approx(300)


def test_streaming_service_mirrors_qualified_pair_lifecycle_while_disabled(tmp_path):
    async def scenario():
        db = Database(tmp_path / "scanner.db")
        db.add_discovered("solana", PAIR, "TEST")
        pair_id = db.get_pair_by_address("solana", PAIR)["id"]
        db.set_metadata(pair_id, {
            "pairAddress": PAIR,
            "baseToken": {"address": BASE, "symbol": "TEST"},
            "quoteToken": {"address": QUOTE, "symbol": "SOL"},
            "dexId": "pumpswap",
            "pairCreatedAt": 900_000,
            "url": f"https://dexscreener.com/solana/{PAIR}",
        })
        db.qualify(pair_id, "1m", 5001)
        service = StreamingService(Settings(
            streaming_enabled=False,
            streaming_comparison_log=tmp_path / "comparisons.jsonl",
        ), db)
        try:
            await service.start()
            snapshot = service.snapshot()
            assert len(snapshot["pairs"]) == 1
            assert snapshot["pairs"][0]["pairAddress"] == PAIR
            assert snapshot["pairs"][0]["streamStatus"] == "disabled"

            service.unregister_pair(PAIR)
            assert service.snapshot()["pairs"] == []
        finally:
            await service.stop()
            db.close()

    asyncio.run(scenario())


def test_helius_settings_build_mainnet_endpoints_from_one_key():
    settings = Settings(helius_api_key="test-key")
    assert settings.helius_http_url == "https://mainnet.helius-rpc.com/?api-key=test-key"
    assert settings.helius_ws_url == "wss://mainnet.helius-rpc.com/?api-key=test-key"
    assert stream_pair().source == "helius_stream"


def test_helius_rpc_retries_rate_limit_and_uses_shared_request_spacing():
    async def scenario():
        requests = []

        def respond(request):
            requests.append((time.monotonic(), request))
            if len(requests) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(200, json={"jsonrpc": "2.0", "result": {"slot": 7}})

        rpc = SolanaRpc("https://mainnet.helius-rpc.com/?api-key=secret", "confirmed", 8)
        await rpc.client.aclose()
        rpc.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        try:
            result = await rpc.get_transaction("signature")
            assert result == {"slot": 7}
            assert len(requests) == 2
            assert requests[1][0] - requests[0][0] >= 0.11
            payload = json.loads(requests[1][1].content)
            assert payload["method"] == "getTransaction"
            assert payload["params"][1]["encoding"] == "jsonParsed"
        finally:
            await rpc.close()

    asyncio.run(scenario())


def test_helius_quote_price_and_manual_stale_fallback(monkeypatch):
    class FakeRpc:
        async def get_asset(self, mint):
            assert mint == WSOL
            return {"token_info": {"price_info": {"price_per_token": 150}}}

    monkeypatch.setattr("app.market_data.streaming.quote_prices.time.time", lambda: 1000)
    prices = QuotePriceService(Settings(streaming_sol_usd_price=100), FakeRpc())
    asyncio.run(prices.refresh())
    assert prices.get(WSOL) == 150
    assert prices.current_source() == "helius_das"
    assert len(USD_MINTS) == 2
    assert prices.get("Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB") == 1

    monkeypatch.setattr("app.market_data.streaming.quote_prices.time.time", lambda: 2000)
    assert prices.get(WSOL) == 100
    assert prices.current_source() == "manual"


def test_helius_websocket_subscription_notification_and_secret_redaction():
    class FakeService:
        def __init__(self):
            self.statuses = []
            self.signatures = []

        def timestamp(self):
            return 123

        def pair_status(self, address, status, error=None):
            self.statuses.append((address, status, error))

        def record_event(self, address, timestamp):
            pass

        def schedule_signature(self, address, signature):
            self.signatures.append((address, signature))

    async def scenario():
        service = FakeService()
        socket = HeliusWebSocket(Settings(helius_api_key="secret"), service)
        socket.pending[1] = ("logsSubscribe", PAIR)
        await socket._message(None, {"id": 1, "result": 42})
        await socket._message(None, {"method": "logsNotification", "params": {
            "subscription": 42, "result": {"value": {"err": None, "signature": "signature"}},
        }})
        assert socket.health()["subscriptionCount"] == 1
        assert service.statuses == [(PAIR, "watching", None)]
        assert service.signatures == [(PAIR, "signature")]
        assert _redact("wss://host/?api-key=secret", "secret") == "wss://host/?api-key=[REDACTED]"

        socket.pending[2] = ("logsSubscribe", "another-pair")
        await socket._message(None, {"id": 2, "error": {"message": "bad key: secret"}})
        assert service.statuses[-1] == ("another-pair", "error", "bad key: [REDACTED]")
        assert "another-pair" in socket.retry_after

    asyncio.run(scenario())
