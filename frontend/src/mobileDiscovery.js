import { matchesQuery, selectScreener } from './screener.js'
import { signalRows } from './signals.js'
import { pairKey } from './triage.js'

export const scanners = [
  { scope: 'unpinned', title: 'New Pair Volume', metrics: ['24H Vol', 'Mcap', 'Liq.'] },
  { scope: 'trending', title: '24H Trending Pairs', metrics: ['24H Vol', 'Mcap', 'Liq.'] },
  { scope: 'above', title: 'Above 5M VWAP', metrics: ['5M Vol', '5M %', 'vs VWAP'] },
  { scope: 'surging', title: '5M Highs + Volume', metrics: ['5M Vol', '5M %', 'RVOL'] },
  { scope: 'pinned', title: 'Pinned', metrics: ['24H Vol', 'Liq.', '5M %'] },
  { scope: 'watchlist', title: 'Watchlist', metrics: ['24H Vol', 'Liq.', '5M %'] },
]

export const nextPage = (page, delta) => (page + delta + scanners.length) % scanners.length

export function swipeDirection(dx, dy) {
  if (Math.abs(dx) < 42 || Math.abs(dx) < 1.5 * Math.abs(dy)) return 0
  return dx < 0 ? 1 : -1
}

export function contractFor(pair) {
  return pair.token_address?.trim() || null
}

export function listRows(scope, { qualified, trending, watchlist, hidden, hiddenRows, now, offline }) {
  if (scope === 'above' || scope === 'surging') {
    return offline ? [] : signalRows(trending, qualified, now, hidden)[scope].filter(pair => !hiddenRows?.[scope]?.has(pair.id))
  }
  const pairs = scope === 'watchlist' ? watchlist : scope === 'trending' ? trending : qualified
  const { visiblePairs } = selectScreener(pairs, { scope, now, pageSize: null })
  const excluded = hidden?.[scope]
  if (!excluded) return visiblePairs
  return visiblePairs.filter(pair => {
    const entry = excluded[pairKey(pair)]
    return !entry || (entry.until !== null && entry.until <= now)
  })
}

export function filterRows(rows, query) {
  return query.trim() ? rows.filter(row => matchesQuery(row, query)) : rows
}

// A Watchlist entry has its own id. Pin requests must address the active pool.
export function pinTarget(selected, qualified) {
  return qualified.find(pair => !pair.intake_pending && pairKey(pair) === pairKey(selected))
}
