"""Optional public PumpPortal migration notifications, without trade subscriptions."""
import asyncio
import json
import re

from websockets.asyncio.client import connect

from ..db import now_ms
from ..dexscreener import valid_pool


class MigrationFeed:
    def __init__(self, queue, wake):
        self.queue, self.wake = queue, wake
        self.connection = asyncio.Lock()
        self.status = dict(state='paused', received=0, last_received_at=None, reconnects=0)

    def receive(self, data):
        if not isinstance(data, dict) or data.get('txType') != 'migrate' or data.get('pool') != 'pump-amm':
            return
        mint, signature = data.get('mint'), data.get('signature')
        if not valid_pool('solana', mint) or not isinstance(signature, str) or not re.fullmatch(
                r'[1-9A-HJ-NP-Za-km-z]{64,88}', signature):
            return
        now = now_ms()
        if self.queue.offer({mint: now}, now, signature):
            self.status.update(received=self.status['received'] + 1, last_received_at=now)
            self.wake.set()

    async def run(self):
        # A quick pause/resume must wait for the old socket to close.
        async with self.connection:
            await self.listen()

    async def listen(self):
        backoff = 2
        try:
            while True:
                self.status['state'] = 'connecting'
                started = asyncio.get_running_loop().time()
                try:
                    async with connect('wss://pumpportal.fun/api/data', open_timeout=10, close_timeout=3,
                                       ping_interval=20, ping_timeout=20, max_size=65536) as ws:
                        await ws.send(json.dumps({'method': 'subscribeMigration'}))
                        ack = json.loads(await asyncio.wait_for(ws.recv(), 10))
                        if ack.get('message') != "Subscribed to 'migration' events.":
                            raise ValueError('Migration subscription not acknowledged')
                        self.status.pop('last_error', None)
                        self.status['state'] = 'connected'
                        async for message in ws:
                            try:
                                self.receive(json.loads(message))
                            except (ValueError, UnicodeError):
                                continue
                except Exception as exc:
                    self.status['last_error'] = type(exc).__name__
                self.status['state'] = 'reconnecting'
                self.status['reconnects'] += 1
                if asyncio.get_running_loop().time() - started > 60:
                    backoff = 2
                await asyncio.sleep(backoff)
                backoff = min(120, backoff * 2)
        finally:
            self.status['state'] = 'paused'
