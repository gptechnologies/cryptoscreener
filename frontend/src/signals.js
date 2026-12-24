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

export function signalRows(trending, qualified, now, hidden = {}) {
  const pools = new Map()
  for (const [scope, pairs] of [['trending', trending], ['unpinned', qualified]]) {
    for (const pair of pairs) {
      if (pair.intake_pending || !pair.pair_address || (scope === 'unpinned' && pair.pinned_at)) continue
      const key = pairKey(pair)
      const entry = hidden[scope]?.[key]
      if (entry && (entry.until === null || entry.until > now)) continue
      const previous = pools.get(key)
      if (!previous || pair.market_updated_at > (previous.market_updated_at || 0)) pools.set(key, pair)
    }
  }

  let covered = 0
  const above = []
  const surging = []
  for (const pair of pools.values()) {
    if (!(pair.price_usd > 0) || (!pair.preview && quoteState(pair, now, 60) !== 'current')) continue
    if (pair.vwap_5m > 0 && (pair.preview || (pair.vwap_end && now - pair.vwap_end <= 90000))) {
      covered++
      if (pair.price_usd > pair.vwap_5m) {
        above.push({ ...pair, distance: (pair.price_usd / pair.vwap_5m - 1) * 100 })
      }
    }
    if (!(pair.prior_high_5m > 0 && pair.price_usd > pair.prior_high_5m
        && pair.price_change_5m > 0 && pair.volume_m5 >= 1000)) continue
    const ratio = volumeRatio(pair)
    if (ratio >= 2) surging.push({ ...pair, ratio })
  }
  above.sort((a, b) => b.distance - a.distance)
  surging.sort((a, b) => b.ratio - a.ratio || b.volume_m5 - a.volume_m5)
  return { above, surging, covered, total: pools.size }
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
