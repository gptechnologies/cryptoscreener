"""Hosted DEX request pacing and bounded reuse of recent pool metadata."""
import asyncio
from collections import OrderedDict, defaultdict, deque
import math
from time import monotonic


class QuoteBudget:
    # Share monitoring capacity so either table can use the other's idle slots.
    # The market scheduler assigns the 100/60 split when both are busy.
    rates = {'monitoring': 160, 'discovery': 40, 'metadata': 20}

    def __init__(self):
        self.locks = defaultdict(asyncio.Lock)
        self.sent = {key: deque() for key in self.rates}
        self.limited = 0

    def prune(self, now):
        for times in self.sent.values():
            while times and times[0] <= now - 60:
                times.popleft()

    def delay(self, lane, now):
        self.prune(now)
        times = self.sent[lane]
        limit = self.rates[lane]
        if not times:
            return 0
        return max(0, times[-1] + 60/limit - now,
                   times[0] + 60 - now if len(times) >= limit else 0)

    async def wait(self, lane, limiter, check_cooldown):
        # Never hold the global limiter while waiting for a lane to refill.
        async with self.locks[lane]:
            check_cooldown()
            while (delay := self.delay(lane, monotonic())) > 0:
                await asyncio.sleep(delay)
            await limiter.wait()
            check_cooldown()
            self.sent[lane].append(monotonic())

    def usage(self):
        self.prune(monotonic())
        counts = {name: len(times) for name, times in self.sent.items()}
        return dict(counts, total=sum(counts.values()), limits=self.rates, rate_limits=self.limited)


class PoolCache:
    """Short-lived intake data. A live price request always goes to the provider."""
    def __init__(self):
        self.rows = OrderedDict()
        self.hits = 0

    def remember(self, pool, valid_pool):
        address = pool.get('pairAddress')
        if pool.get('chainId') != 'solana' or not valid_pool('solana', address):
            return
        self.rows.pop(address, None)
        try:
            if not (valid_pool('solana', pool['baseToken']['address'])
                    and valid_pool('solana', pool['quoteToken']['address'])
                    and isinstance(pool['dexId'], str) and pool['dexId']
                    and type(pool['pairCreatedAt']) is int and pool['pairCreatedAt'] > 0
                    and not isinstance(pool['priceUsd'], bool)
                    and 0 < float(pool['priceUsd']) < math.inf
                    and all(type(v) in (int, float) and 0 <= v < math.inf
                            for v in (pool['liquidity']['usd'], pool['volume']['m5'],
                                      pool['volume']['h1'], pool['volume']['h24']))):
                return
        except (KeyError, TypeError, ValueError, OverflowError):
            return
        self.rows[address] = (monotonic() + 10, pool)
        if len(self.rows) > 2048:
            self.rows.popitem(last=False)

    def fresh(self, address):
        return address in self.rows and self.rows[address][0] > monotonic()

    def get(self, address):
        expires, row = self.rows.get(address, (0, None))
        if expires > monotonic():
            self.hits += 1
            return row
        self.rows.pop(address, None)
        return None
