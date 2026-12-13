from __future__ import annotations

import asyncio
import json
import logging
import random

import websockets

from .subscriptions import SubscriptionBook


logger = logging.getLogger(__name__)


def _redact(message: str, api_key: str) -> str:
    return message.replace(api_key, "[REDACTED]") if api_key else message


class HeliusWebSocket:
    def __init__(self, settings, service):
        self.settings = settings
        self.service = service
        self.book = SubscriptionBook()
        self.request_id = 0
        self.pending: dict[int, tuple[str, str]] = {}
        self.retry_after: dict[str, float] = {}
        self.connected_at = None
        self.disconnected_at = None
        self.reconnected_at = None
        self.reconnect_count = 0
        self.last_event_at = None

    async def run(self):
        delay = 1.0
        while True:
            try:
                async with websockets.connect(
                    self.settings.helius_ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=5,
                    max_size=8 * 1024 * 1024,
                ) as socket:
                    timestamp = self.service.timestamp()
                    if self.connected_at is not None:
                        self.reconnected_at = timestamp
                        self.reconnect_count += 1
                    self.connected_at = timestamp
                    self.book.clear()
                    self.pending.clear()
                    self.retry_after.clear()
                    self.service.connection_changed(True)
                    delay = 1.0
                    while True:
                        await self._sync(socket)
                        try:
                            raw = await asyncio.wait_for(socket.recv(), timeout=0.5)
                        except asyncio.TimeoutError:
                            continue
                        await self._message(socket, json.loads(raw))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.disconnected_at = self.service.timestamp()
                error = _redact(str(exc), self.settings.helius_api_key)
                self.service.connection_changed(False, error)
                logger.warning("HELIUS_STREAM_DISCONNECTED error=%s retry_seconds=%.1f", error, delay)
                await asyncio.sleep(delay + random.random() * min(1.0, delay / 4))
                delay = min(delay * 2, 30)

    async def _send(self, socket, method: str, params: list, pair_address: str):
        self.request_id += 1
        self.pending[self.request_id] = (method, pair_address)
        await socket.send(json.dumps({
            "jsonrpc": "2.0", "id": self.request_id, "method": method, "params": params,
        }))

    async def _sync(self, socket):
        desired = self.service.subscribable_addresses()
        pending_pairs = {pair for _, pair in self.pending.values()}
        for address in sorted(desired - set(self.book.by_pair) - pending_pairs):
            if asyncio.get_running_loop().time() < self.retry_after.get(address, 0):
                continue
            await self._send(socket, "logsSubscribe", [
                {"mentions": [address]}, {"commitment": self.settings.streaming_commitment},
            ], address)
            self.service.pair_status(address, "subscribing")
        for address in sorted(set(self.book.by_pair) - desired):
            subscription_id = self.book.remove_pair(address)
            if subscription_id is not None:
                await self._send(socket, "logsUnsubscribe", [subscription_id], address)

    async def _message(self, socket, payload: dict):
        if "id" in payload:
            request_id = payload.get("id")
            pending = self.pending.pop(request_id, None)
            if not pending:
                return
            method, address = pending
            if payload.get("error"):
                error = str(payload["error"].get("message", "subscription failed"))
                error = _redact(error, self.settings.helius_api_key)
                if method == "logsSubscribe":
                    self.retry_after[address] = asyncio.get_running_loop().time() + 30
                self.service.pair_status(address, "error", error)
                return
            if method == "logsSubscribe":
                self.retry_after.pop(address, None)
                self.book.add(address, int(payload["result"]))
                self.service.pair_status(address, "watching")
            return
        if payload.get("method") != "logsNotification":
            return
        params = payload.get("params") or {}
        address = self.book.by_subscription.get(params.get("subscription"))
        value = ((params.get("result") or {}).get("value") or {})
        if not address or value.get("err") is not None or not value.get("signature"):
            return
        self.last_event_at = self.service.timestamp()
        self.service.record_event(address, self.last_event_at)
        self.service.schedule_signature(address, value["signature"])

    def health(self) -> dict:
        return {
            "connectedAt": self.connected_at,
            "disconnectedAt": self.disconnected_at,
            "reconnectedAt": self.reconnected_at,
            "reconnectCount": self.reconnect_count,
            "subscriptionCount": len(self.book.by_pair),
            "lastEventAt": self.last_event_at,
        }
