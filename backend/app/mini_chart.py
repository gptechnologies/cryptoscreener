"""Local five-minute previews. No provider calls or writes on the read path."""
from collections import defaultdict

from .discovery_history import history_reader

MINUTE = 60_000
STEP = 5 * MINUTE
COUNT = 24


def archive_bars(db, pair, minutes, bars, source, requested):
    width = minutes * MINUTE
    start = (pair.get('pair_created_at') or 0) // width * width
    rows = [(pair.get('chain', 'solana'), pair['pair_address'], minutes, b.timestamp_ms,
             b.open_usd, b.high_usd, b.low_usd, b.close_usd, b.volume_usd, source, requested)
            for b in bars if b.timestamp_ms >= start and b.timestamp_ms % width == 0
            and b.timestamp_ms + width <= requested and b.low_usd > 0]
    if rows:
        with db.transaction():
            db.conn.executemany("""INSERT OR REPLACE INTO chart_candles VALUES (?,?,?,?,?,?,?,?,?,?,?)""", rows)


def mini_chart(path, chain, pool):
    key = (chain, pool)
    candles, minutes = {}, {}
    with history_reader(path) as conn:
        conn.execute('BEGIN')
        # Bounded indexed reads, even for long-lived watchlist pools.
        for table, size in [('chart_candles', 5), ('chart_candles', 1), ('watchlist_candles', 1)]:
            where = f' AND minutes={size}' if table == 'chart_candles' else ''
            rows = conn.execute(f"""SELECT candle_at,open_usd,high_usd,low_usd,close_usd,volume_usd,retrieved_at
                FROM {table} WHERE chain=? AND pool_address=?{where}
                ORDER BY candle_at DESC LIMIT ?""", (*key, COUNT * 5 // size))
            for t, o, h, l, c, v, seen in rows:
                if l <= 0:
                    continue
                if size == 5:
                    candles[t] = [t, o, h, l, c, v, False]
                elif t not in minutes or minutes[t][-1] < seen:
                    minutes[t] = (o, h, l, c, v, seen)
        samples = conn.execute("""SELECT sampled_at, price_usd FROM pool_samples
            WHERE pair_id=(SELECT id FROM pairs WHERE chain=? AND pair_address=?)
            ORDER BY sampled_at DESC LIMIT ?""", (*key, COUNT * 300)).fetchall()
    for t in {stamp // STEP * STEP for stamp in minutes}:
        group = [minutes.get(t + i * MINUTE) for i in range(5)]
        if t not in candles and all(group):
            candles[t] = [t, group[0][0], max(b[1] for b in group), min(b[2] for b in group),
                          group[-1][3], sum(b[4] for b in group), False]
    # Use sampled prices only for buckets without complete provider bars.
    groups = defaultdict(list)
    for stamp, price in reversed(samples):
        groups[stamp // STEP * STEP].append((stamp, price))
    for t, points in groups.items():
        if t not in candles:
            prices = [p for _, p in points]
            candles[t] = [t, prices[0], max(prices), min(prices), prices[-1], None, True]
    if not candles:
        return {'bars': [], 'asof': None}
    end = max(candles)
    bars = [candles[t] for t in sorted(candles) if t > end - COUNT * STEP]
    last = groups[end][-1][0] if bars[-1][-1] else end + STEP
    return {'bars': bars, 'asof': last}
