export const SCREENER_COLUMNS = [
  { key: 'symbol', label: 'Token', className: 'screener-token' },
  { key: 'pair_age', label: 'Age', className: 'screener-age', title: 'Pair age · ascending: newest first; descending: oldest first' },
  { key: 'volume_h24', label: '24H Vol', title: 'Total 24-hour volume' },
  { key: 'market_cap', label: 'Mcap' },
  { key: 'liquidity_usd', label: 'Liq.' },
  { key: 'price_change_5m', label: '5M %', title: '5-minute price change reported by Dexscreener' },
  { key: 'price_change_1h', label: '1HR %', title: '1-hour price change reported by Dexscreener' },
]

const volumeColumns = SCREENER_COLUMNS.filter(column => !column.key.startsWith('price_change_'))

const signalColumns = [
  ...SCREENER_COLUMNS.filter(column => ['symbol', 'pair_age'].includes(column.key)),
  { key: 'volume_m5', label: '5M Vol', title: 'Total 5-minute volume' },
  ...SCREENER_COLUMNS.filter(column => ['liquidity_usd', 'price_change_5m'].includes(column.key)),
]
const aboveColumns = [...signalColumns, { key: 'distance', label: 'vs VWAP', title: 'Percentage above estimated 5-minute VWAP' }]
const surgingColumns = [...signalColumns, { key: 'ratio', label: 'RVOL', title: '5-minute volume relative to the preceding pace' }]

export function columnsForScreener(scope) {
  if (scope === 'above') return aboveColumns
  if (scope === 'surging') return surgingColumns
  return ['unpinned', 'trending'].includes(scope) ? volumeColumns : SCREENER_COLUMNS
}

const tokenCollator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true })

const venueNames = {
  pumpfun: 'Pump.fun', 'pump-fun': 'Pump.fun', pumpswap: 'PumpSwap',
  meteora: 'Meteora', raydium: 'Raydium', orca: 'Orca', fluxbeam: 'FluxBeam',
}

export function venueName(dexId) {
  const value = typeof dexId === 'string' ? dexId.trim() : ''
  if (!value || value === '—' || value === '-') return ''
  return venueNames[value.toLowerCase()] || value
}

export function defaultSort(scope = 'unpinned') {
  if (scope === 'above') return { key: 'distance', direction: 'desc' }
  if (scope === 'surging') return { key: 'ratio', direction: 'desc' }
  if (scope === 'discovery') return { key: 'discovered_at', direction: 'desc' }
  return { key: scope === 'watchlist' ? 'watchlist_added_at' : scope === 'pinned' ? 'pinned_at' : 'qualified_at', direction: 'desc' }
}

export function nextSort(sort, key) {
  const ascending = sort.key === key ? sort.direction === 'desc' : key === 'symbol' || key === 'pair_age'
  return { key, direction: ascending ? 'asc' : 'desc' }
}

export function validSort(sort, scope = 'unpinned') {
  const visibleMetric = columnsForScreener(scope).some(column => column.key === sort?.key)
  return (visibleMetric || sort?.key === defaultSort(scope).key) && ['asc', 'desc'].includes(sort?.direction)
    ? { key: sort.key, direction: sort.direction } : defaultSort(scope)
}

export function readPanelSort(storage, scope) {
  try {
    const saved = storage.getItem(`scannerSort:${scope}`)
    const legacy = scope === 'unpinned' ? storage.getItem('scannerSort') : null
    return validSort(JSON.parse(saved ?? legacy), scope)
  } catch { return defaultSort(scope) }
}

export function belongsToPanel(pair, scope) {
  return ['watchlist', 'trending', 'above', 'surging'].includes(scope) || Boolean(pair.pinned_at) === (scope === 'pinned')
}

export function matchesQuery(pair, query) {
  const term = query.trim()
  const text = term.toLowerCase()
  return !term || [pair.symbol, pair.token, pair.name].some(value => value?.toLowerCase().includes(text)) ||
    [pair.token_address, pair.pair_address, pair.contract].some(value => value?.includes(term))
}

function numeric(value) {
  return value == null || value === '' || !Number.isFinite(Number(value)) ? null : Number(value)
}

export function observationAge(updatedAt, now, hourUnit = 'h') {
  if (!updatedAt) return 'Unknown age'
  const seconds = Math.max(0, Math.floor((now - updatedAt) / 1000))
  if (seconds < 60) return `${seconds}s ago`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}${hourUnit} ago`
  return `${Math.floor(seconds / 86400)}d ago`
}

export function auditPercent(value) {
  if (value > 0 && value < .01) return '<0.01%'
  if (value < 100 && value > 99.99) return '>99.99%'
  return `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })}%`
}

export function auditUsd(value) {
  if (value === 0) return '$0'
  if (value < .01) return '<$0.01 est.'
  const amount = value.toLocaleString(undefined, {
    style: 'currency', currency: 'USD', minimumFractionDigits: 0, maximumFractionDigits: 2,
  })
  return `${amount} est.`
}

function sortValue(pair, key, now, staleAfterSeconds) {
  if (key === 'pair_age' && 'pair_age' in pair) return { value: pair.pair_age, rank: pair.pair_age == null ? 2 : 0 }
  if (key === 'symbol') {
    const value = pair.symbol || pair.token || ''
    return { value, rank: value ? 0 : 2 }
  }
  const raw = key === 'pair_age' ? (pair.intake_pending ? null : pair.pair_created_at || pair.first_seen_at)
    : key === 'qualified_at' ? pair.admitted_at ?? pair.qualified_at ?? pair.first_seen_at : pair[key]
  const value = numeric(raw)
  if (value == null) return { value: null, rank: 2 }
  if (key === 'pair_age') return { value: now - value, rank: 0 }
  if (key === 'qualified_at' || key === 'pinned_at' || key === 'watchlist_added_at') return { value, rank: 0 }
  const state = pair.preview ? 'current' : quoteState(pair, now, staleAfterSeconds)
  return { value, rank: state === 'current' ? 0 : 1 }
}

export function selectScreener(pairs, { query = '', scope = 'unpinned', page = 1, pageSize = 50,
  sort = defaultSort(scope), now = Date.now(), staleAfterSeconds = 180 } = {}) {
  const { key, direction } = validSort(sort, scope)
  const multiplier = direction === 'asc' ? 1 : -1
  const panelPairs = pairs.filter(pair => belongsToPanel(pair, scope))
  const matches = panelPairs.filter(pair => {
    return matchesQuery(pair, query)
  }).map(pair => ({ pair, ...sortValue(pair, key, now, staleAfterSeconds) }))
    .sort((a, b) => a.rank - b.rank ||
      (a.rank === 2 ? 0 : multiplier * (typeof a.value === 'string'
        ? tokenCollator.compare(a.value, b.value) : a.value - b.value)) ||
      (key === 'ratio' && b.pair.volume_m5 - a.pair.volume_m5) ||
      (b.pair.admitted_at ?? b.pair.qualified_at ?? 0) - (a.pair.admitted_at ?? a.pair.qualified_at ?? 0) ||
      (b.pair.id || 0) - (a.pair.id || 0))
    .map(item => item.pair)
  if (pageSize === null) return { poolCount: panelPairs.length, total: matches.length, visiblePairs: matches }
  const lastPage = Math.max(1, Math.ceil(matches.length / pageSize))
  const currentPage = Math.max(1, Math.min(page, lastPage))
  return {
    poolCount: panelPairs.length, total: matches.length, lastPage, currentPage,
    visiblePairs: matches.slice((currentPage - 1) * pageSize, currentPage * pageSize),
  }
}

export function quoteState(pair, now, staleAfterSeconds = 180) {
  if (pair.market_unavailable_since) return 'unavailable'
  if (!pair.market_updated_at) return 'waiting'
  return now - pair.market_updated_at > staleAfterSeconds * 1000 ? 'stale' : 'current'
}

export function fullChange(value) {
  const number = numeric(value)
  return number == null ? '—' : `${number > 0 ? '+' : ''}${number.toFixed(1)}%`
}

export function compactChange(value) {
  const number = numeric(value)
  if (number == null) return '—'
  if (Math.abs(number) < 1000) return fullChange(number)
  for (const [scale, unit] of [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']]) {
    if (Math.abs(number) >= scale) return `${number > 0 ? '+' : ''}${Number((number / scale).toFixed(1))}${unit}%`
  }
}

export const FEED_STATUS_HINTS = {
  'SCANNER STARTING': 'ChainIdeas is connecting to the scanner.',
  'SCANNER OFFLINE': 'The app lost its connection to the scanner. It will retry automatically.',
  'SCANNER LIVE': 'Discovery and data updates are running.',
  'DISCOVERY STARTING': 'Waiting for the discovery tabs to finish loading.',
  'DISCOVERY WAITING': 'Waiting for a fresh discovery read. Check Details for the status of each tab.',
  'DISCOVERY PARTIAL': 'One discovery tab is working. The other may still be loading or retrying.',
  'DISCOVERY BLOCKED': 'DexScreener refused a request or is showing a challenge. Check Details for the affected tabs and retry times.',
  'CANDLES DELAYED': 'The candle provider may still be indexing the pair or limiting requests.',
  'QUOTES DELAYED': 'DexScreener quotes may be slow, temporarily unavailable, or rate limited.',
  'FEED DEGRADED': 'Discovery is running, but some quotes, candle checks, or other updates are delayed.',
  'NO CHAINS SELECTED': 'Choose a chain to resume discovery and updates.',
  'PREVIEW DATA': 'This view shows sample data.',
}

export function feedStatus(health, { offline = false, preview = false } = {}) {
  if (preview) return { label: 'PREVIEW DATA', detail: 'Illustrative scanner data.' }
  if (offline) return { label: 'SCANNER OFFLINE', detail: 'Connection lost. Retrying automatically; displayed data may be stale.' }
  if (!health) return { label: 'SCANNER STARTING', detail: 'Connecting to the local scanner.' }
  const errors = health.errors || {}
  const keys = Object.keys(errors)
  const discoveryViews = Object.values(health.discovery_views || {})
  const workingViews = discoveryViews.filter(view => view.state === 'healthy' || view.state === 'empty').length
  if (workingViews > 0 && workingViews < discoveryViews.length) {
    return { label: 'DISCOVERY PARTIAL', detail: 'One filtered view is still scanning. Check the other view in Details.' }
  }
  const discoveryBlocked = discoveryViews.some(view => view.state === 'blocked')
  if (discoveryBlocked) return { label: 'DISCOVERY BLOCKED', detail: FEED_STATUS_HINTS['DISCOVERY BLOCKED'] }
  if (discoveryViews.length && discoveryViews.every(view => view.state === 'starting')) {
    return { label: 'DISCOVERY STARTING', detail: FEED_STATUS_HINTS['DISCOVERY STARTING'] }
  }
  if (health.discovery_status !== 'LIVE') return { label: 'DISCOVERY WAITING', detail: health.last_error || 'Waiting for a fresh discovery read. Check the discovery browser.' }
  if (health.status !== 'degraded') return { label: 'SCANNER LIVE', detail: 'Discovery and data checks are running.' }
  const candleKeys = new Set(['candidate_wait', 'candles', 'candle_limit', 'candle_budget'])
  if (keys.length && keys.every(key => candleKeys.has(key))) {
    const queued = Number(health.candidate_backlog) || 0
    const rpm = Number(health.providers?.candle_requests_per_minute)
    const rate = rpm > 0 ? ` Candle requests are currently limited to ${Number(rpm.toFixed(1))}/minute.` : ''
    return { label: 'CANDLES DELAYED', detail: `Discovery is live. ${queued ? `${queued} queued pools are waiting for candle checks.` : 'Some candle checks are waiting for provider indexing or request capacity.'}${rate} Checks retry automatically.` }
  }
  if (keys.length && keys.every(key => key === 'market_stale' || key === 'market')) {
    return { label: 'QUOTES DELAYED', detail: 'Discovery is live. Market quotes are delayed; check each row’s quote timestamp.' }
  }
  return { label: 'FEED DEGRADED', detail: 'Discovery is live, but some data checks are delayed or unavailable. See the details below.' }
}
