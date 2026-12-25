export const inWatchlist = reason => reason === 'manual' || reason === 'survival'
import { quoteState } from './screener.js'

export const pairKey = pair => `${pair.chain ?? 'solana'}/${pair.pair_address}`
export const externalChart = pair => `https://dexscreener.com/${encodeURIComponent(pair.chain ?? 'solana')}/${encodeURIComponent(pair.pair_address)}`
export const rowEditor = target => target?.closest?.('input, textarea, select, [contenteditable]')
export const ALERT_FIELDS = {
  volume_m5: '5m volume', volume_h1: '1h volume', volume_h24: '24h volume',
  market_cap: 'Market cap', liquidity_usd: 'Liquidity', price_change_5m: '5m change %',
}
export const DEFAULT_KEYS = { watch: 'w', save: 's', chart: 'd', copy: 'c', hide: 'Delete' }
export const SHORTCUTS = { watch: 'Add to Watchlist', save: 'Save to Trade Examples', chart: 'Open DEX Screener', copy: 'Copy pool address', hide: 'Dismiss from view' }

export function preference(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback } catch { return fallback }
}

export function writePreference(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch {}
}

export function matchingAlert(rule, pair, now, staleAfterSeconds) {
  if (!rule.enabled || quoteState(pair, now, staleAfterSeconds) !== 'current') return null
  const value = pair[rule.field]
  if (!Number.isFinite(value)) return null
  return rule.comparison === 'below' ? value <= rule.value : value >= rule.value
}

export function alertTransitions(rules, pairs, previous, now, staleAfterSeconds) {
  const next = new Map()
  const hits = []
  for (const pair of pairs) {
    const timestamp = pair.market_updated_at
    for (const rule of rules) {
      if (!rule.enabled) continue
      const key = `${rule.id}/${pairKey(pair)}`
      const old = previous.get(key)
      const matches = matchingAlert(rule, pair, now, staleAfterSeconds)
      if (matches === null || (old && timestamp <= old.timestamp)) {
        if (old) next.set(key, old)
        continue
      }
      let fired = old?.fired ?? 0
      if (matches && old?.matches === false && now - fired >= 60_000) {
        hits.push({ pair, rule })
        fired = now
      }
      next.set(key, { matches, timestamp, fired })
    }
  }
  return { next, hits }
}
