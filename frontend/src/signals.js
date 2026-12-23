import { quoteState } from './screener.js'
import { pairKey } from './triage.js'

const minute = 60000

export function volumeRatio(pair) {
  const { volume_m5: recent, volume_h1: hour, market_updated_at: at, pair_created_at: created } = pair
  const earlierMinutes = Math.min(60, (at - created) / minute) - 5
  if (!created || !(earlierMinutes >= 5) || !Number.isFinite(recent) || !Number.isFinite(hour)
      || recent < 0 || hour <= recent) return null
  return recent * (earlierMinutes / 5) / (hour - recent)
}

export function signalRows(trending, qualified, tracked, now, staleSeconds, trendingStale = staleSeconds) {
  const trends = new Set(trending)
  const current = pair => pair.preview || quoteState(pair, now, trends.has(pair) ? trendingStale : staleSeconds) === 'current'
  const covered = trending.filter(pair => current(pair) && pair.price_usd > 0 && pair.vwap > 0
    && (pair.preview || (pair.vwap_at && now - pair.vwap_at - minute <= 3 * minute)))
  const above = covered.filter(pair => pair.price_usd > pair.vwap)
    .map(pair => ({ ...pair, distance: (pair.price_usd / pair.vwap - 1) * 100 }))
    .sort((a, b) => b.distance - a.distance)

  const pools = new Map()
  for (const pair of [...tracked, ...qualified, ...trending]) {
    if (!current(pair) || pair.intake_pending || pair.watchlist_added_at && !pair.source_pair_id) continue
    pools.set(pairKey(pair), pair)
  }
  const surging = []
  for (const pair of pools.values()) {
    const ratio = volumeRatio(pair)
    if (ratio >= 2) surging.push({ ...pair, ratio })
  }
  surging.sort((a, b) => b.ratio - a.ratio || b.volume_m5 - a.volume_m5)
  return { above, surging, covered: covered.length }
}

export function selectWatchRows(ids, selected, anchor, id, range, toggle) {
  if (range && ids.includes(anchor)) {
    const start = ids.indexOf(anchor)
    const end = ids.indexOf(id)
    return ids.slice(Math.min(start, end), Math.max(start, end) + 1)
  }
  if (!toggle) return [id]
  return selected.includes(id) ? selected.filter(value => value !== id) : [...selected, id]
}
