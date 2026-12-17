"""Allocate shared quote capacity to active tables and build same-chain batches."""

from collections import Counter, defaultdict
from math import ceil

from .db import MARKET_BATCH_SIZE


def refresh_intervals(rows, requests_per_second, target, *, watch_share=.8):
    # A partial batch consumes a request too. Attribute each chain's batch
    # cost in proportion to the Watchlist and screener pools sharing it.
    priorities = {}
    for row in rows:
        key = row['chain'], row['pair_address']
        priorities[key] = priorities.get(key, False) or bool(row['watchlist_priority'])
    counts = Counter(chain for chain, _ in priorities)
    watched = Counter(chain for (chain, _), priority in priorities.items() if priority)
    demand = {True: 0.0, False: 0.0}
    for chain, count in counts.items():
        cost = ceil(count / MARKET_BATCH_SIZE) / target
        share = cost * watched[chain] / count
        demand[True] += share
        demand[False] += cost - share
    intervals = {}
    for priority, weight in ((True, watch_share), (False, round(1-watch_share, 8))):
        capacity = max(requests_per_second * weight, requests_per_second - demand[not priority])
        intervals[priority] = max(target, target * demand[priority] / capacity)
    return intervals


def due_batches(rows, intervals, last_sent, inflight, timestamp):
    by_chain = defaultdict(lambda: defaultdict(list))
    for row in rows:
        key = row['chain'], row['pair_address']
        if key in inflight:
            continue
        interval = intervals[bool(row['watchlist_priority'])]
        due = max(row['next_market_refresh_at'] or 0, last_sent.get((*key, bool(row.get('watchlist_only'))), 0) + interval * 1000)
        if due <= timestamp:
            by_chain[key[0]][key[1]].append((due, row))
    groups = []
    for addresses in by_chain.values():
        pools = sorted(addresses.values(), key=lambda items: min(
            (due, not row['watchlist_priority']) for due, row in items))
        for offset in range(0, len(pools), MARKET_BATCH_SIZE):
            group = pools[offset:offset + MARKET_BATCH_SIZE]
            groups.append((min(due for due, _ in group[0]), [row for pool in group for _, row in pool]))
    groups.sort(key=lambda item: item[0])
    return [group for _, group in groups]
