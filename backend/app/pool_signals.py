"""Rolling signals from timestamped DEX Screener pool observations."""

import math

MINUTE = 60_000
WINDOW = 5 * MINUTE
MAX_GAP = 75_000


def quote_window(samples, created_at):
    """Ascending (time, USD price, 24h USD turnover). Include one point before the edge."""
    result = {}
    if len(samples) < 2:
        return result
    end = samples[-1][0]
    start = end - WINDOW
    first = samples[0][0]
    full = first <= start
    # A new pool can use its available history when observed near launch.
    if not full and not (created_at and start < created_at <= first and first - created_at <= 45_000):
        return result
    if any(b[0] - a[0] > MAX_GAP for a, b in zip(samples, samples[1:])):
        return result
    if full:
        # Exclude the current observation and a possible older boundary point.
        previous = [price for stamp, price, _ in samples[:-1] if stamp >= start]
        if previous:
            result['prior_high_5m'] = max(previous)
    # Until the pool turns 24h old, h24 is cumulative. Differencing overlapping
    # m5 volumes would count the same trades repeatedly and drop older trades.
    if not created_at or not 0 <= end - created_at < 24 * 60 * MINUTE:
        return result
    dollars = units = 0.0
    for (t0, p0, v0), (t1, p1, v1) in zip(samples, samples[1:]):
        if v0 is None or v1 is None or v1 < v0 or t1 <= t0:
            return result
        fraction = min(1, (t1 - start) / (t1 - t0))
        turnover = (v1 - v0) * fraction
        # Midpoint price over just the portion inside the window.
        typical = p1 + (p0 - p1) * fraction / 2
        dollars += turnover
        units += turnover / typical
    if units > 0 and math.isfinite(units) and math.isfinite(dollars):
        result.update(vwap_5m=dollars / units, vwap_source='DEX samples', vwap_end=end,
                      vwap_span_ms=min(WINDOW, end - first))
    return result


def window_metrics(conn, pair):
    stamp = pair.get('market_updated_at')
    if not stamp or not pair.get('price_usd'):
        return {}
    rows = conn.execute("""SELECT sampled_at,price_usd,volume_h24 FROM pool_samples
        WHERE pair_id=? AND sampled_at BETWEEN ? AND ? ORDER BY sampled_at DESC""",
        (pair['id'], stamp - WINDOW - MAX_GAP, stamp))
    samples = []
    for row in rows:
        samples.append(tuple(row))
        if row[0] <= stamp - WINDOW:
            break
    if not samples or samples[0][0] != stamp:
        return {}
    samples.reverse()
    return quote_window(samples, pair.get('pair_created_at'))


def attach_signals(conn, qualified, trending):
    """Compute once per pool, regardless of which table supplied it."""
    computed = {}
    for pair in [*trending, *qualified]:
        if pair['id'] not in computed:
            metrics = window_metrics(conn, pair)
            if 'vwap_5m' not in metrics:
                # A recent complete candle window can cover the sampling warm-up.
                candle = conn.execute("""SELECT json_extract(payload,'$.vwap_5m'),
                    json_extract(payload,'$.latest_candle_at'), json_extract(payload,'$.vwap_5m_minutes')
                    FROM watchlist_volume_analytics WHERE chain=? AND pool_address=?""",
                    (pair['chain'], pair['pair_address'])).fetchone()
                if candle and candle[0] and candle[1] and candle[2]:
                    metrics.update(vwap_5m=candle[0], vwap_source='1m candles',
                                   vwap_end=candle[1] + MINUTE, vwap_span_ms=candle[2] * MINUTE)
            computed[pair['id']] = metrics
        pair.update(computed[pair['id']])
