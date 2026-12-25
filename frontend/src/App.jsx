import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import MobileDiscovery, { usePhoneLayout } from './components/MobileDiscovery.jsx'
import Icon from './components/Icon.jsx'
import HoverChart, { chartTarget } from './components/HoverChart.jsx'
import PairTimeline from './components/PairTimeline.jsx'
import ChainSelector from './components/ChainSelector.jsx'
import LiquidityAuditReport from './components/LiquidityAuditReport.jsx'
import ScannerWorkspace from './components/ScannerWorkspace.jsx'
import TradeExamples from './components/TradeExamples.jsx'
import { DiscoveryTools, TriageToolbar, useTriage } from './components/DiscoveryTools.jsx'
import { inWatchlist, matchingAlert, pairKey as triagePairKey } from './triage.js'
import SignalScreeners from './components/SignalScreeners.jsx'
import AppSidebar, { TopNavigation, PAGE_TITLES } from './components/AppSidebar.jsx'
import TradingPlan from './components/TradingPlan.jsx'
import TradeLedger from './components/TradeLedger.jsx'
import TradeAnalysis from './components/TradeAnalysis.jsx'
import { pairName, tradeRequest } from './tradeExamples.js'
import { DEFAULT_WORKSPACE_LAYOUT, loadWorkspaceLayout, saveWorkspaceLayout } from './workspaceLayout.js'
import VolumeAnalytics from './components/VolumeAnalytics.jsx'
import { useRowSelection, AddedTimeCheckbox, RowActionsMenu, SelectPageCheckbox, ClearSelectedButton, ExpandableTokenCell, CLEAR_SCOPE_NAMES } from './components/RowInteraction.jsx'
import {
  Badge,
  Button,
  Card,
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from './components/ui.jsx'

import { selectScreener, quoteState, observationAge, feedStatus, FEED_STATUS_HINTS, SCREENER_COLUMNS, columnsForScreener, defaultSort, readPanelSort, belongsToPanel, matchesQuery, compactChange, fullChange, venueName } from './screener.js'

import { compact, discoveryTime, dateTime } from './formatting.js'
import { reconcileRows } from './rendering.js'
import { useNow, useStableCallback } from './renderHooks.js'

const API = (import.meta.env.VITE_API_BASE_URL || window.location.origin).replace(/\/$/, '')
const STREAM_WS = `${API.replace(/^http/, 'ws')}/ws/streaming`
const PAGE_SIZE = 50
const EMPTY_ROWS = []
const watchlistReasons = { trending: 'Trending 24H match', survival: 'Passed the one-hour liquidity check ($5K minimum)',
  exceptional_volume: '$1M+ 24h volume', first_1m_volume: 'First 1m volume ≥ $50K',
  first_5m_volume: 'First 5m volume ≥ $100K', first_1h_volume: 'First 1h volume ≥ $1M', manual: 'Added manually' }
const SIDEBAR_KEY = 'chainIdeasSidebarCollapsed'

function readPage() {
  const [page, id, pool] = window.location.hash.slice(1).split('/')
  return { view: Object.hasOwn(PAGE_TITLES, page) ? page : 'workspace',
    historyTarget: page === 'discovery' && /^[a-z0-9-]{1,64}$/.test(id || '') && /^[A-Za-z0-9_.:~-]{1,200}$/.test(pool || '') ? { chain: id, pool } : null,
    tradeTarget: page === 'examples' && /^[1-9][0-9]*$/.test(id) ? Number(id) : null }
}

// Illustrative quotes and candles are confined to ?preview=1.
const previewQualified = [
  { symbol: 'INTENTS', market_cap: 12300, volume_h24: 0, liquidity_usd: 0, price_change_5m: 33.9, price_change_1h: 43.5, token_address: '9yydsdUByfN3zJdUj1qErDpoZsP2iKvZwvpLQmbUsDZA' },
  { symbol: 'PWG', market_cap: 11900, volume_h24: 0, liquidity_usd: .69, price_change_5m: 30.2, price_change_1h: 61.4, token_address: 'Gp5QrFxhzMTL8z6C19QWF7CYUFkVQuHziijA9tFbDzMJ' },
  { symbol: 'PaidMini', market_cap: 2700, volume_h24: 45, liquidity_usd: 2700, price_change_5m: -3.2, price_change_1h: -93.9, token_address: '6afphVoe6tSjS9FPLyFJsy8kk26bY18QdD8JoCB5pump' },
  { symbol: 'OGDOGE', market_cap: 71600, volume_h24: 68700, liquidity_usd: 24, price_change_5m: 4.9, price_change_1h: 680, token_address: 'HMa3SBtSNA39rDmzAeYfrAvKkrjY7cVXTZX3vem4JU9' },
  { symbol: 'BUNNY', market_cap: 27700, volume_h24: 24300, liquidity_usd: 44500, price_change_5m: 41.9, price_change_1h: 41.9, token_address: '6xaNLoAaTmhnjAhed2ueCcLpnGwjt7fw6xssb1mGaov8' },
  { symbol: 'QUBITS', market_cap: 14300, volume_h24: 59700, liquidity_usd: 22800, price_change_5m: 55.3, price_change_1h: 55.3, token_address: 'D5Gqp1DRGGAnkRoYfeR4roRfmi5Wiat7AxHpWbRy355J' },
].map((pair, index) => ({ ...pair, id: index + 1, preview: true, chain: 'solana',
  dex_id: ['meteora', 'pumpswap', 'pumpfun', 'raydium', 'pumpswap', 'meteora'][index],
  pair_address: pair.token_address,
  market_updated_at: Date.now() - index * 1000,
  qualified_at: Date.now() - index * 25000, pair_created_at: Date.now() - (index + 1) * 600000,
  qualification_trigger: '1m', qualification_volume: 6500 + index * 1000,
}))

const previewStreaming = previewQualified.slice(0, 4).map((pair, index) => ({
  id: pair.id,
  pairAddress: pair.token_address,
  tokenAddress: pair.token_address,
  symbol: pair.symbol,
  qualifiedAt: Date.now() - (index + 1) * 25_000,
  pairCreatedAt: Date.now() - (index + 2) * 60_000,
  volume1m: [12400, 950, 2410, 8250][index],
  volume5m: [38100, 4120, 6200, 19400][index],
  volume1h: [38100, 4120, 6200, 19400][index],
  coverage1m: 1,
  coverage5m: 0.42 + index * 0.08,
  coverage1h: 0.035 + index * 0.01,
  change1m: [2.1, -0.8, 4.2, 1.1][index],
  change5m: [4.8, 1.3, 7.5, -2.1][index],
  change1h: [4.8, 1.3, 7.5, -2.1][index],
  streamStatus: 'live',
}))

function money(value) { return value == null ? '—' : `$${compact(value)}` }
const fullCurrency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 8 })
const narrowCurrency = new Intl.NumberFormat('en-US', { notation: 'compact', maximumSignificantDigits: 2 })

function workspaceMoney(value) {
  const number = Number(value)
  const magnitude = Math.abs(number)
  if (!Number.isFinite(number) || magnitude < 1e12) return money(value)
  if (magnitude < 1e15) return `$${(number / 1e12).toFixed(1)}T`
  return `$${number.toExponential(1)}`
}

function moneyDetails(value, quoteDetail) {
  if (value == null || !Number.isFinite(Number(value))) return quoteDetail
  return `${fullCurrency.format(Number(value))} · ${quoteDetail}`
}

function age(value, now) {
  if (!value) return '—'
  return duration(now - value)
}

function duration(ms) {
  if (ms == null) return '—'
  const seconds = Math.max(0, Math.floor(ms / 1000))
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`
}

function workspaceAge(value, now, fullAge) {
  const days = Math.floor((now - value) / 86_400_000)
  if (!value || days < 1) return fullAge
  if (days >= 365) return `${Math.floor(days / 365)}y ${Math.floor(days % 365 / 30)}mo`
  return `${days}d ${Math.floor((now - value) / 3_600_000) % 24}h`
}

function percent(value) {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  return `${Number(value) > 0 ? '+' : ''}${Number(value).toFixed(1)}%`
}

function qualifiedRow(pair, now) {
  if ('time' in pair) return pair
  return {
    time: dateTime(pair.watchlist_added_at ?? pair.admitted_at ?? pair.qualified_at ?? pair.first_seen_at), token: pair.symbol || '—',
    age: pair.intake_pending ? '—' : age(pair.pair_created_at || pair.first_seen_at, now),
    trigger: pair.qualification_trigger?.toUpperCase() || '—', triggerVolume: money(pair.qualification_volume),
    id: pair.id,
    mcap: money(pair.market_cap), vol: money(pair.volume_h24),
    liq: money(pair.liquidity_usd), change: percent(pair.price_change_5m),
    hourChange: percent(pair.price_change_1h), txns: pair.txns_m5 == null ? '—' : compact(pair.txns_m5),
    contract: pair.token_address,
    pairUrl: pair.dexscreener_url || `https://dexscreener.com/${pair.chain || 'solana'}/${pair.pair_address}`,
  }
}

async function copyContract(value) {
  if (!value) throw new Error('No contract address')
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(value)
      return
    }
  } catch {}

  const fallback = document.createElement('textarea')
  fallback.value = value
  fallback.setAttribute('readonly', '')
  fallback.style.position = 'fixed'
  fallback.style.opacity = '0'
  document.body.appendChild(fallback)
  try {
    fallback.select()
    if (!document.execCommand('copy')) throw new Error('Clipboard unavailable')
  } finally { fallback.remove() }
}

function CopyButton({ value }) {
  const [copied, setCopied] = useState(false)
  if (!value) return <span>—</span>
  async function copy() {
    try {
      await copyContract(value)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1200)
    } catch { setCopied(false) }
  }
  return <button className="contract" onClick={copy} title={value} aria-label={`Copy address ${value}`}>{copied ? 'COPIED' : 'COPY'}</button>
}

function CopyTokenButton({ token, contract }) {
  const [copied, setCopied] = useState(false)
  if (!contract) return <span className="token" tabIndex={0}>{token}</span>
  async function copy() {
    try {
      await copyContract(contract)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1200)
    } catch { setCopied(false) }
  }
  return <button className="token token-copy" onClick={copy} aria-label={`Copy contract address for ${token}`}>{copied ? 'COPIED' : token}</button>
}

function TokenVenue({ dexId, className = 'token-venue' }) {
  const venue = venueName(dexId)
  return venue ? <span className={className} title={venue}>{venue}</span> : null
}

function TrendingTag({ pair }) {
  if (!pair.first_trending_at) return null
  return <span className="trending-tag" title={`First seen ${dateTime(pair.first_trending_at)} · Last seen ${dateTime(pair.last_trending_at)} (New York time)`}>Trending 24H</span>
}

function CompactTokenMetadata({ pair, verification }) {
  if (pair.intake_pending) return <div className="workspace-token-meta">{verification}</div>
  const verificationMark = { verified: '✓', pending: '…', below_thresholds: '↓', unavailable: '?' }[pair.candle_verification]
  const trendingTitle = `Trending 24H · First seen ${dateTime(pair.first_trending_at)} · Last seen ${dateTime(pair.last_trending_at)} (New York time)`

  return <div className="workspace-token-meta">
    <TokenVenue dexId={pair.dex_id} className="workspace-venue" />
    {pair.first_trending_at > 0 && <span className="workspace-trending" title={trendingTitle}>
      <span aria-hidden="true">↗</span><span className="sr-only">Trending 24H</span>
    </span>}
    {verification && <span className="workspace-verification" data-state={pair.candle_verification} title={verification}>
      <span aria-hidden="true">{verificationMark}</span><span className="sr-only">{verification}</span>
    </span>}
  </div>
}

function TokenCell({ token, contract, dexId, addedAt, pair, selection, expanded, detailsId, onExpand, pendingAction, onAddExample }) {
  return <ExpandableTokenCell className="token-cell" token={token} expanded={expanded} detailsId={detailsId} onExpand={onExpand}>
    <div className="token-summary" {...chartTarget(pair)}>
      <AddedTimeCheckbox addedAt={addedAt} checked={selection.selected.has(pair.id)} onChange={() => selection.toggle(pair.id)} token={token} disabled={Boolean(pendingAction)} />
      <div className="token-identity"><CopyTokenButton token={token} contract={contract} /><TokenVenue dexId={dexId} />{pair && <TrendingTag pair={pair} />}{onAddExample && <RowActionsMenu id={pair.id} token={token} disabled={Boolean(pendingAction)} onAddExample={onAddExample} />}</div>
    </div>
  </ExpandableTokenCell>
}

function BasicPairDetails({ pair, streaming = false, now, id, columnCount }) {
  const token = pair.symbol || pair.token || pair.name || pair.pair_address || '—'
  const tokenAddress = pair.token_address || pair.tokenAddress || pair.contract
  const poolAddress = pair.pair_address || pair.pairAddress
  const facts = streaming ? [
    ['Added · New York time', dateTime(pair.qualifiedAt)],
    ['Pair age', age(pair.pairCreatedAt || pair.firstSeenAt, now)],
    ['Stream status', (pair.streamStatus || 'waiting').replaceAll('_', ' ')],
    ['Last trade · New York time', dateTime(pair.lastTradeAt)],
    ...['1m', '5m', '1h'].map(window => [`${window.toUpperCase()} window coverage`, pair[`coverage${window}`] == null ? '—' : `${Math.round(pair[`coverage${window}`] * 100)}%`]),
  ] : [
    ['Chain', pair.chain],
    ['Exchange', venueName(pair.dex_id) || '—'],
  ]
  return <TableRow className="screener-details-row"><TableCell colSpan={columnCount}>
    <section id={id} className="screener-details" aria-label={`Details for ${token}`}>
      <strong className="detail-token-name">{token}{pair.name && pair.name !== token ? ` · ${pair.name}` : ''}</strong>
      {!streaming && <PairTimeline api={API} pair={pair} watchlistReasons={watchlistReasons} />}
      <dl className="pair-facts">{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      {(pair.last_error || pair.error) && <p>{pair.last_error || pair.error}</p>}
      <dl className="pair-addresses">
        {[['Token address', tokenAddress], ['Pool address', poolAddress]].map(([label, value]) => <div key={label}><dt>{label}</dt><dd><span>{value || '—'}</span>{value && <CopyButton value={value} />}</dd></div>)}
      </dl>
      {poolAddress && <a className="dex-link" href={pair.dexscreener_url || `https://dexscreener.com/${pair.chain || 'solana'}/${poolAddress}`} target="_blank" rel="noreferrer">OPEN DEXSCREENER ↗</a>}
    </section>
  </TableCell></TableRow>
}

function Pager({ page, total, hasNext, busy, onPrevious, onNext }) {
  return <nav className="table-pagination" aria-label="Table pages">
    <Button variant="stone" size="sm" disabled={busy || page <= 1} onClick={onPrevious}>PREVIOUS</Button>
    <span>PAGE {page} · {total.toLocaleString()} {total === 1 ? 'PAIR' : 'PAIRS'}</span>
    <Button variant="stone" size="sm" disabled={busy || !hasNext} onClick={onNext}>NEXT</Button>
  </nav>
}

const historyColumns = [
  SCREENER_COLUMNS[0],
  { key: 'discovered_at', label: 'Discovered (ET)', title: 'First sighting in New York time' },
  ...SCREENER_COLUMNS.slice(1).map(column => column.key === 'pair_age' ? { ...column, title: 'Pool age at discovery' } : column),
]

const previewHistory = previewQualified.map(pair => ({
  ...pair, discovered_at: pair.qualified_at, initial_quote_at: pair.market_updated_at,
  pair_age: pair.qualified_at - pair.pair_created_at,
}))

function ColumnSortButton({ column, sort, onSort }) {
  return <button type="button" className="sort-button" title={column.title} onClick={() => onSort(column.key)} aria-label={`Sort by ${column.label}`}>
    <span>{column.label}</span><span className="sort-arrow"><Icon size={10}
      name={sort.key === column.key ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'sort'} /></span>
  </button>
}

function DiscoveryHistoryTable({ preview, active, onAddExample, target }) {
  const [{ query, sort, page }, setControls] = useState(() => ({ ...initialPanelState('discovery'), query: target?.pool || '' }))
  const [revision, setRevision] = useState(0)
  const [response, setResponse] = useState(null)
  const [expanded, setExpanded] = useState(target ? `${target.chain}/${target.pool}` : null)
  const scroll = useRef(null)
  const term = query.trim()
  const params = new URLSearchParams({ q: term, sort: sort.key, direction: sort.direction, page, limit: PAGE_SIZE }).toString()
  useEffect(() => {
    try { localStorage.setItem('scannerSort:discovery', JSON.stringify(sort)) } catch {}
  }, [sort])

  useEffect(() => {
    if (preview || !active) return
    let current = true
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 10000)
    const debounce = window.setTimeout(async () => {
      try {
        const result = await fetch(`${API}/api/discovery-history?${params}`, { signal: controller.signal, cache: 'no-store' })
        if (!result.ok) throw new Error('History unavailable')
        const data = await result.json()
        if (current) setResponse({ params, revision, ...data })
      } catch {
        if (current) setResponse({ params, revision, error: true })
      } finally {
        window.clearTimeout(timeout)
      }
    }, term ? 180 : 0)
    return () => {
      current = false
      controller.abort()
      window.clearTimeout(timeout)
      window.clearTimeout(debounce)
    }
  }, [active, params, preview, revision, term])

  const sample = useMemo(() => {
    if (!preview) return null
    const rows = previewHistory.filter(row => matchesQuery(row, term) ||
      [row.chain, row.dex_id].some(value => value.toLowerCase().includes(term.toLowerCase())))
    const result = selectScreener(rows, { scope: 'discovery', sort, page, pageSize: PAGE_SIZE })
    return { pairs: result.visiblePairs, page: result.currentPage, total: result.total }
  }, [preview, term, page, sort])
  const result = preview ? sample : response?.params === params && response.revision === revision ? response : null
  const pairs = result?.pairs || EMPTY_ROWS
  const currentPage = result?.page ?? page
  function update(values) {
    setExpanded(null)
    if (scroll.current) scroll.current.scrollTop = 0
    setControls(previous => ({ ...previous, page: 1, ...values }))
  }
  function changeSort(key) {
    const ascending = sort.key === key ? sort.direction === 'desc' : key === 'symbol' || key === 'pair_age'
    update({ sort: { key, direction: ascending ? 'asc' : 'desc' } })
  }

  return <Card className="table-panel candidate-panel history-panel" as="section" aria-labelledby="history-title">
    <div className="table-title-strip table-title-strip--actions">
      <h2 id="history-title">Discovery History</h2>
      <label className="screener-search"><span className="sr-only">Search discovery history</span>
        <input type="search" value={query} maxLength={256} onChange={event => update({ query: event.target.value })}
          placeholder="Token, name, address, chain or DEX" />
      </label>
      {!preview && <div className="screener-heading-actions">
        <Button variant="stone" size="sm" onClick={() => setRevision(value => value + 1)}>Refresh</Button>
        <a className="dex-link" href={`${API}/api/discovery-history.csv`} download>Export history CSV</a>
      </div>}
    </div>
    <div className="table-scroll" ref={scroll} aria-busy={!result} tabIndex={0} onKeyDown={focusFirstPair}><Table className="screener-table">
      <TableCaption>Historical discoveries. Market metrics are from the first recorded quote. Age is the pool age at discovery.</TableCaption>
      <TableHeader><TableRow>{historyColumns.map(column =>
        <TableHead key={column.key} className={column.className || 'screener-metric'}
          aria-sort={sort.key === column.key ? (sort.direction === 'asc' ? 'ascending' : 'descending') : undefined}>
          <ColumnSortButton column={column} sort={sort} onSort={changeSort} />
        </TableHead>
      )}</TableRow></TableHeader>
      <TableBody>{pairs.map(pair => {
        const key = `${pair.chain}/${pair.pair_address}`
        const token = pair.symbol || pair.name || pair.pair_address
        const detailsId = `history-details-${key}`
        return <React.Fragment key={key}><TableRow className="screener-summary-row">
          <ExpandableTokenCell className="screener-token" token={token} expanded={expanded === key} detailsId={detailsId}
            onExpand={() => setExpanded(expanded === key ? null : key)}>
            <div className="history-identity" {...chartTarget(pair)}>
              <span className="timeline-chevron" title={expanded === key ? 'Collapse timeline' : 'Show pair timeline'}><Icon name="chevron" size={15} /></span>
              <div className="token-identity"><CopyTokenButton token={token} contract={pair.token_address} />
              <span className="token-venue">{[pair.chain.toUpperCase(), venueName(pair.dex_id)].filter(Boolean).join(' · ')}</span>
              {onAddExample && <RowActionsMenu id={key} token={token} pair={pair} scope="discovery"
                onDetails={() => setExpanded(expanded === key ? null : key)} onAddExample={() => onAddExample(pair, 'discovery')} />}
              </div>
            </div>
          </ExpandableTokenCell>
          <TableCell>{discoveryTime(pair.discovered_at)}</TableCell>
          <TableCell title="Pool age at discovery">{duration(pair.pair_age)}</TableCell>
          {[pair.volume_h24, pair.market_cap, pair.liquidity_usd].map((value, index) =>
            <TableCell key={index} title={moneyDetails(value, 'First recorded quote')}>{money(value)}</TableCell>)}
          {[pair.price_change_5m, pair.price_change_1h].map((value, index) =>
            <TableCell key={index} title="First recorded quote" className={value > 0 ? 'up' : value < 0 ? 'down' : ''}>{fullChange(value)}</TableCell>)}
        </TableRow>{expanded === key && <BasicPairDetails pair={pair} id={detailsId} columnCount={historyColumns.length} />}</React.Fragment>
      })}</TableBody>
    </Table>{!pairs.length && <div className="table-empty" role="status">{!result ? 'Loading discovery history…'
      : result.error ? 'Could not load discovery history. Use Refresh to retry.'
      : term ? 'No matching discoveries.' : 'No discoveries recorded yet.'}</div>}</div>
    {result?.pairs && <Pager page={currentPage} total={result.total} hasNext={currentPage * PAGE_SIZE < result.total}
      onPrevious={() => update({ page: currentPage - 1 })} onNext={() => update({ page: currentPage + 1 })} />}
  </Card>
}

function CompactValue({ short, compact, full }) {
  return <span className="compact-value" tabIndex={0} aria-label={full} title={full}>
    <span className="compact-value-text">{short}</span>
    {compact && <span className="compact-value-narrow" aria-hidden="true">{short.replace(/^\+|%$/g, '')}</span>}
    <span className="full-value-tooltip" aria-hidden="true">{full}</span>
  </span>
}

function QualifiedMoneyCell({ value, formatted, compact, quoteClass, quoteDetail, children }) {
  return <TableCell className={`screener-metric ${quoteClass}`} title={compact ? moneyDetails(value, quoteDetail) : quoteDetail}>
    {compact ? <>
      <span className="workspace-money">{workspaceMoney(value)}</span>
      <span className="compact-value-narrow">{value == null || !Number.isFinite(Number(value)) ? '—' : narrowCurrency.format(Number(value))}</span>
    </> : formatted}
    {children}
  </TableCell>
}

const candleVerificationLabels = {
  pending: 'Pending verification',
  below_thresholds: 'Below first-candle thresholds',
  unavailable: 'Candle data unavailable',
  verified: 'Verified',
}

function QualifiedDetails({ pair, row, id, columnCount, now, watchlist }) {
  const auditPairId = watchlist ? pair.pool_id : pair.id
  const isSolana = !pair.intake_pending && auditPairId != null && (pair.chain || 'solana') === 'solana'
  const venue = venueName(pair.dex_id) || 'Unknown platform'
  return <TableRow className="screener-details-row"><TableCell colSpan={columnCount}>
    <section id={id} className="screener-details" aria-label={`Details for ${row.token}`}>
      <div className={`screener-details-content${isSolana ? ' has-audit' : ''}${watchlist ? ' has-volume-analytics' : ''}`}>
        <div className="pair-details-overview">
          <strong className="detail-token-name">{row.token}{pair.name && pair.name !== row.token ? ` · ${pair.name}` : ''}</strong>
          <dl className="pair-facts">
            <div><dt className="sr-only">Chain and exchange</dt><dd>{(pair.chain || 'solana').toUpperCase()} · {venue}</dd></div>
            <div><dt>Added · New York time</dt><dd>{row.time}</dd></div>
            {pair.first_trending_at > 0 && <div><dt>Trending 24H · first / last seen</dt><dd>{dateTime(pair.first_trending_at)} / {dateTime(pair.last_trending_at)}</dd></div>}
            {watchlist && <div><dt>Watchlist entry</dt><dd>{watchlistReasons[pair.watchlist_reason] || '—'}</dd></div>}
            {watchlist && pair.observation && <div><dt>Observation</dt><dd className="watchlist-observation">{pair.observation}</dd></div>}
            {watchlist && <div><dt>Rolling 1h volume</dt><dd>{money(pair.volume_h1)}</dd></div>}
            {pair.survival_status === 'missed' && <div><dt>One-hour survival check</dt><dd>Missed the quote window</dd></div>}
            <div><dt>First-candle verification</dt><dd>{candleVerificationLabels[pair.candle_verification]
              || (pair.qualification_trigger ? 'Verified' : '—')}{pair.qualification_trigger && ` · ${row.trigger} · ${row.triggerVolume}`}</dd></div>
            <div><dt>Quote fetched · New York time</dt><dd>{pair.preview ? 'Preview' : dateTime(pair.market_updated_at)}</dd></div>
          </dl>
          <dl className="pair-addresses">
            <div><dt>Token address</dt><dd><span>{row.contract || '—'}</span>{row.contract && <CopyButton value={row.contract} />}</dd></div>
            <div><dt>{pair.intake_pending ? 'DexScreener listing ID' : 'Pool address'}</dt><dd><span>{pair.pair_address || '—'}</span>{pair.pair_address && !pair.intake_pending && <CopyButton value={pair.pair_address} />}</dd></div>
          </dl>
        </div>
        {isSolana && <LiquidityAuditReport pairId={auditPairId} revision={pair.liquidity_audit_revision}
          api={API} now={now} formatTime={dateTime} preview={pair.preview} />}
        {watchlist && <VolumeAnalytics data={pair.volume_analytics} now={now} preview={pair.preview}
          available={(pair.chain || 'solana') === 'solana'} formatTime={dateTime} />}
      </div>
      {(row.contract || pair.intake_pending) && <div className="detail-actions">
        <a className="dex-link" href={row.pairUrl} target="_blank" rel="noreferrer">OPEN DEXSCREENER ↗</a>
      </div>}
    </section>
  </TableCell></TableRow>
}

function initialPanelState(scope) {
  let sort = defaultSort(scope)
  try { sort = readPanelSort(localStorage, scope) } catch {}
  return { query: '', page: 1, sort }
}

const QualifiedScreeners = React.memo(function QualifiedScreeners({ pairs, sortAt, loading, pendingAction, actionError, onClear, onDelete, onPin, onAddExample, onNotice, staleAfterSeconds, selectionKey, watchlist = false, trending = false, compact = false, moveHandle }) {
  const scopes = trending ? ['trending'] : watchlist ? ['watchlist'] : compact ? ['unpinned'] : ['unpinned', 'pinned']
  const [panels, setPanels] = useState(() => Object.fromEntries(scopes.map(scope => [scope, initialPanelState(scope)])))
  const [expanded, setExpanded] = useState(() => new Set())
  const [notice, setNotice] = useState('')
  const [rowActionFocus, setRowActionFocus] = useState(null)
  const workspace = useRef(null)
  const panelsRef = useRef(panels)
  panelsRef.current = panels
  const pinnedCount = useMemo(() => pairs.filter(pair => Boolean(pair.pinned_at)).length, [pairs])
  useEffect(() => {
    const ids = new Set(pairs.map(pair => pair.id))
    setExpanded(previous => [...previous].some(id => !ids.has(id)) ? new Set([...previous].filter(id => ids.has(id))) : previous)
  }, [pairs])
  useEffect(() => {
    if (!rowActionFocus || pendingAction) return
    const { scope, trigger, nextIds } = rowActionFocus
    const active = document.activeElement
    if (active === trigger || active === document.body) {
      const source = workspace.current?.querySelector(`[data-screener="${scope}"]`)
      const panel = source?.hidden ? workspace.current?.querySelector('[data-screener="unpinned"]') : source
      const buttons = source && !source.hidden ? [...source.querySelectorAll('.row-menu-trigger')] : []
      const nextButton = buttons.includes(trigger) ? trigger
        : nextIds.map(id => buttons.find(button => button.dataset.poolId === id)).find(Boolean)
      const target = nextButton || buttons[0] || panel?.querySelector('h2')
      target?.focus({ preventScroll: true })
    }
    setRowActionFocus(null)
  }, [pendingAction, rowActionFocus])
  const updatePanel = useStableCallback(function updatePanel(scope, update) {
    setPanels(previous => ({ ...previous, [scope]: { ...previous[scope], ...update } }))
  })
  const toggleExpanded = useCallback((id) => {
    setExpanded(previous => {
      const next = new Set(previous)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }, [])
  function focusAfterAction(trigger, scope) {
    if (!trigger) return null
    const buttons = [...trigger.closest('[data-screener]').querySelectorAll('.row-menu-trigger')]
    const index = buttons.indexOf(trigger)
    const nextIds = buttons.map((button, position) => ({ id: button.dataset.poolId, offset: position - index }))
      .filter(({ offset }) => offset !== 0)
      .sort((left, right) => Math.abs(left.offset) - Math.abs(right.offset) || right.offset - left.offset)
      .map(({ id }) => id)
    return { scope, trigger, nextIds }
  }
  const movePair = useStableCallback(async function movePair(pair, trigger, scope) {
    const focus = focusAfterAction(trigger, scope)
    const result = await onPin(pair)
    if (focus) setRowActionFocus(focus)
    if (!result) return
    const destination = result.pinned_at ? 'pinned' : 'unpinned'
    const name = pair.symbol || pair.token || 'Pool'
    const destinationPanel = panelsRef.current[destination]
    const hiddenBySearch = destinationPanel && !matchesQuery(pair, destinationPanel.query)
    announce(`${name} ${destination === 'pinned' ? 'pinned to Pinned Screener' : 'returned to New Pair Volume'}.${compact ? ' Open Discovery → Volume Screener to see pinned pools.' : hiddenBySearch ? ' Hidden by that panel’s current search.' : ''}`)
  })
  const removePair = useStableCallback(async function removePair(pair, trigger, scope) {
    const focus = focusAfterAction(trigger, scope)
    const result = await onDelete(pair)
    if (focus) setRowActionFocus(focus)
    if (result) announce(`${pair.symbol || pair.token || 'Pool'} removed from ${watchlist ? 'the Watchlist' : 'the screener'}.`)
  })
  function announce(message) {
    setNotice(message)
    onNotice?.(message)
  }
  return <div className="screener-workspace" ref={workspace}>
    {actionError && <div className="table-action-error" role="alert">{actionError}</div>}
    {!onNotice && <div className="screener-notice" role="status" aria-live="polite">{notice}</div>}
    <div className="qualified-screeners">
      {scopes.map(scope => <QualifiedTable key={scope} scope={scope} hidden={scope === 'pinned' && pinnedCount === 0}
        compact={compact} ageInToken={!compact && !watchlist && !trending && pinnedCount > 0} moveHandle={moveHandle}
        selectionKey={selectionKey}
        pairs={pairs} sortAt={sortAt} state={panels[scope]} onStateChange={updatePanel} expanded={expanded} onExpand={toggleExpanded}
        loading={loading} pendingAction={pendingAction} onClear={onClear} onDelete={onDelete && removePair}
        onPin={onPin && movePair} onAddExample={onAddExample}
        staleAfterSeconds={staleAfterSeconds} />)}
    </div>
  </div>
})

function focusFirstPair(event) {
  if (event.target !== event.currentTarget || !['ArrowDown', 'ArrowUp'].includes(event.key)) return
  const rows = event.currentTarget.querySelectorAll('[data-keyboard-row]')
  if (!rows.length) return
  event.preventDefault()
  rows[event.key === 'ArrowUp' ? rows.length - 1 : 0].focus()
}

const QualifiedTable = React.memo(function QualifiedTable({ scope, hidden, compact, ageInToken, pairs, sortAt, state, onStateChange, expanded, onExpand, loading, pendingAction, onClear, onDelete, onPin, onAddExample, staleAfterSeconds, selectionKey, moveHandle }) {
  const titleId = useId()
  const { query, sort } = state
  const triage = useTriage()
  const [paused, setPaused] = useState(null)
  const [held, setHeld] = useState(null)
  const pointer = useRef(false)
  const focused = useRef(false)
  const pauseButton = useRef(null)
  const panel = useRef(null)
  const context = `${selectionKey}/${query}/${sort.key}/${sort.direction}`
  useEffect(() => {
    if (hidden) { setHeld(null); pointer.current = false; focused.current = false }
  }, [hidden])
  useEffect(() => {
    try { localStorage.setItem(`scannerSort:${scope}`, JSON.stringify(sort)) } catch {}
  }, [scope, sort])
  const watchlist = scope === 'watchlist'
  const columns = columnsForScreener(scope).filter(column => !ageInToken || column.key !== 'pair_age')
  const title = watchlist ? 'Tracked Pools' : CLEAR_SCOPE_NAMES[scope]
  const description = scope === 'trending' ? 'Pairs under 24 hours old from Trending 24H with over $100K in 24-hour volume.'
    : scope === 'unpinned' ? 'New pairs from the volume filters, including pairs awaiting their first quote.' : undefined
  const validIds = useMemo(() => pairs.filter(pair => !pair.intake_pending && belongsToPanel(pair, scope)).map(pair => pair.id), [pairs, scope])
  const selection = useRowSelection(`${selectionKey}:${query}`, validIds)
  const defaults = defaultSort(scope)
  const scroll = useRef(null)
  const savedScroll = useRef(0)
  // The age clock updates labels, while snapshot and control changes drive sorting.
  const { visiblePairs: livePairs } = useMemo(
    () => selectScreener(pairs, { scope, query, pageSize: null, sort, now: Date.now(), staleAfterSeconds }),
    [pairs, scope, query, sort, staleAfterSeconds, sortAt])
  const frozen = paused?.context === context ? paused : held?.context === context ? held : null
  const hiddenPairs = triage?.hidden[scope] || {}
  const available = new Set(validIds)
  const byId = held && paused?.context !== context ? new Map(livePairs.map(pair => [pair.id, pair])) : null
  const ordered = byId && frozen ? frozen.rows.map(pair => byId.get(pair.id) || pair) : frozen?.rows || livePairs
  const visiblePairs = ordered.filter(pair => {
    const entry = hiddenPairs[triagePairKey(pair)]
    return !entry || (entry.until !== null && entry.until <= (triage?.time || Date.now()))
  })
  const total = visiblePairs.length
  const matchingIds = visiblePairs.filter(pair => available.has(pair.id)).map(pair => pair.id)
  function hold() {
    setHeld(previous => previous?.context === context ? previous : { context, rows: livePairs, time: sortAt })
  }
  function release() {
    if (!focused.current && !pointer.current) setHeld(null)
  }
  const pausedHere = paused?.context === context
  function togglePause() {
    if (pausedHere) {
      setPaused(null)
      setHeld(null)
    } else setPaused({ context, rows: frozen?.rows || livePairs, time: frozen?.time || sortAt })
  }
  useEffect(() => { if (!hidden && scroll.current) scroll.current.scrollTop = savedScroll.current }, [hidden])
  const customSort = sort.key !== defaults.key || sort.direction !== defaults.direction
  function updateControls(update) {
    savedScroll.current = 0
    setHeld(null)
    setPaused(null)
    if (scroll.current) scroll.current.scrollTop = 0
    onStateChange(scope, update)
  }
  function changeSort(key) {
    updateControls({ sort: { key, direction: sort.key === key ? (sort.direction === 'desc' ? 'asc' : 'desc') : key === 'symbol' || key === 'pair_age' ? 'asc' : 'desc' } })
  }
  const sortByAge = useStableCallback(() => changeSort('pair_age'))
  const nextAgeOrder = sort.key === 'pair_age' && sort.direction === 'asc' ? 'oldest' : 'newest'
  return <Card className="table-panel qualified-panel" as="section" ref={panel} hidden={hidden} data-screener={scope} aria-labelledby={titleId} onBlur={event => {
    if (event.relatedTarget?.closest('.row-action-menu') || panel.current?.contains(event.relatedTarget)) return
    focused.current = false
    release()
  }}>
    <div className="table-title-strip table-title-strip--actions">
      <div className="screener-heading">
        {moveHandle}
        <h2 id={titleId} tabIndex={-1} title={description}>{title}</h2>
      </div>
      <div className="screener-search">
        <input type="search" aria-label={`Search ${title}`} value={query}
          onChange={event => updateControls({ query: event.target.value })} placeholder={compact ? 'Search' : 'Token, name or address'} title="Search token, name or address" />
        {query && <button type="button" className="search-clear" aria-label={`Clear ${title} search`} onClick={() => updateControls({ query: '' })}>×</button>}
      </div>
      <div className="screener-heading-actions">
        <Button variant="stone" size="sm" ref={pauseButton} aria-pressed={Boolean(pausedHere)} onClick={togglePause}>
          {pausedHere ? 'Resume' : 'Pause'}
        </Button>
        {!!Object.keys(hiddenPairs).length && <Button variant="stone" size="sm" onClick={() => triage.showHidden(scope)}>Hidden ({Object.keys(hiddenPairs).length})</Button>}
        {customSort && <Button variant="stone" size="sm" className="reset-sort-button" title="Reset sort" aria-label="Reset sort" onClick={() => updateControls({ sort: defaults })}><Icon name="reset" size={12} /><span>Reset sort</span></Button>}
        <ClearSelectedButton selection={selection} scope={scope} onClear={onClear} pendingAction={pendingAction} label="Clear selected" />
      </div>
    </div>
    {pausedHere && <div className="triage-paused" role="status">Paused · latest quote {dateTime(Math.max(0, ...paused.rows.map(pair => pair.market_updated_at || 0)) || null)}</div>}
    <div className="table-scroll" tabIndex={0} role="region" aria-label={`${title} rows`} ref={scroll}
      onKeyDown={focusFirstPair}
      onPointerOver={event => {
        if (event.target.closest('.screener-summary-row') && !pointer.current) { pointer.current = true; hold() }
      }}
      onPointerLeave={() => { pointer.current = false; release() }}
      onFocus={event => {
        if (event.target.closest('.screener-summary-row, .row-action-menu')) {
          if (!focused.current) { focused.current = true; hold() }
        }
      }}
      onBlur={event => {
        if (event.relatedTarget?.closest('.row-action-menu') || scroll.current?.contains(event.relatedTarget)) return
        focused.current = false
        release()
      }}
      onScroll={event => { if (!hidden) savedScroll.current = event.currentTarget.scrollTop }}><Table className="screener-table">
      <TableCaption>{title}. Amounts are in USD. For metric sorts, current readings precede older readings; missing values are last.</TableCaption>
      <TableHeader><TableRow>
        <TableHead scope="col" className="screener-selection">
          <div className="selection-heading">
            <SelectPageCheckbox ids={matchingIds} selection={selection} title={title} disabled={Boolean(pendingAction)} allMatches />
            <span>Time</span>
          </div>
        </TableHead>
        {columns.map(column => <TableHead scope="col" key={column.key} className={column.className || 'screener-metric'} aria-sort={sort.key === column.key ? (sort.direction === 'asc' ? 'ascending' : 'descending') : undefined}>
          <ColumnSortButton column={column} sort={sort} onSort={changeSort} />
        </TableHead>)}
      </TableRow></TableHeader>
      <TableBody>{visiblePairs.map(pair => <QualifiedPairRow key={pair.id} pair={pair}
        scope={scope} title={title} compact={compact} ageInToken={ageInToken} watchlist={watchlist}
        selected={selection.selected.has(pair.id)} isExpanded={expanded.has(pair.id)}
        onSelect={selection.toggle} onExpand={onExpand} onDelete={onDelete} onPin={onPin} onAddExample={onAddExample}
        pendingAction={Boolean(pendingAction || (!pair.intake_pending && !available.has(pair.id)))}
        pausedAt={pausedHere ? paused.time : null}
        highlighted={Boolean(!watchlist && triage?.rules.some(rule => rule.highlight && matchingAlert(rule, pair, sortAt, staleAfterSeconds)))}
        staleAfterSeconds={staleAfterSeconds}
        nextAgeOrder={nextAgeOrder} ageSorted={sort.key === 'pair_age'} ageDirection={sort.direction}
        onAgeSort={sortByAge} columnCount={columns.length + 1} />)}</TableBody>
    </Table>{!total && <div className="table-empty">{loading ? 'Loading saved pools…' : query.trim() ? 'No matching pools.' : watchlist ? 'Waiting for a pair to reach $1M in 24h volume.' : scope === 'trending' ? 'Waiting for trending pairs under 24 hours old with over $100K in 24h volume.' : scope === 'unpinned' && pairs.length ? 'All saved pools are pinned.' : 'Waiting for pools to meet the scanner filters.'}{query.trim() && <Button variant="stone" size="sm" onClick={() => updateControls({ query: '' })}>Clear search</Button>}</div>}</div>
  </Card>
})

const QualifiedPairRow = React.memo(function QualifiedPairRow({ pair, scope, title, compact, ageInToken, watchlist,
  selected, isExpanded, onSelect, onExpand, onDelete, onPin, onAddExample, pendingAction,
  staleAfterSeconds, nextAgeOrder, ageSorted, ageDirection, onAgeSort, columnCount, pausedAt, highlighted }) {
  const liveNow = useNow()
  const now = pausedAt ?? liveNow
  const row = qualifiedRow(pair, now)
  const freshness = pair.preview ? 'current' : quoteState(pair, now, staleAfterSeconds)
  const quoteDetail = pair.preview ? 'Illustrative preview quote.'
    : `${freshness.toUpperCase()} · ${pair.market_updated_at ? `Quote fetched ${observationAge(pair.market_updated_at, now)} (${dateTime(pair.market_updated_at)})` : 'Awaiting first quote'}. DexScreener may return cached values.`
  const quoteClass = freshness === 'current' ? '' : 'quote-aged'
  const quoteLabel = pair.preview ? 'Preview' : freshness === 'waiting' ? 'Waiting'
    : `${freshness === 'stale' ? 'Stale · ' : freshness === 'unavailable' ? 'Unavailable · ' : ''}${observationAge(pair.market_updated_at, now)}`
  const compactQuoteLabel = { waiting: 'Waiting', stale: 'Stale', unavailable: 'Unavailable' }[freshness]
  const detailsId = useId()
  const addedAt = pair.watchlist_added_at ?? pair.admitted_at ?? pair.qualified_at ?? pair.first_seen_at
  const tableAddedAt = (scope === 'pinned' ? pair.pinned_at : null) ?? addedAt
  const verification = pair.intake_pending ? 'Awaiting first quote' : candleVerificationLabels[pair.candle_verification]
  return <React.Fragment key={pair.id}>
    <TableRow data-selected={selected || undefined} data-alert-match={highlighted || undefined} className={`screener-summary-row ${pair.pinned_at ? 'signal-pinned ' : ''}${addedAt && now - addedAt < 10000 ? 'signal-new' : ''}`}>
      <TableCell className="screener-selection">
        <AddedTimeCheckbox token={row.token} addedAt={tableAddedAt} checked={selected}
          onChange={() => onSelect(pair.id)} disabled={Boolean(pendingAction || pair.intake_pending)} />
      </TableCell>
      <ExpandableTokenCell className="screener-token" token={row.token} expanded={isExpanded} detailsId={detailsId} onExpand={() => onExpand(pair.id)}>
        <div className="token-summary" {...chartTarget(pair)}>
          <div className="token-identity">
            <div className="token-heading">
              <div className="token-name-slot">
                <CopyTokenButton token={row.token} contract={row.contract} />
              </div>
            </div>
            {compact ? <CompactTokenMetadata pair={pair} verification={verification} /> : <>
              <TokenVenue dexId={pair.dex_id} />
              <TrendingTag pair={pair} />
              {verification && <small className="row-verification" data-state={pair.candle_verification}>{verification}</small>}
            </>}
            <RowActionsMenu id={pair.id} token={row.token} pair={pair} scope={scope}
              onDetails={() => onExpand(pair.id)}
              disabled={pendingAction || (pair.intake_pending && !onAddExample)} pinned={Boolean(pair.pinned_at)}
              onPin={!pair.intake_pending && onPin && (trigger => onPin(pair, trigger, scope))}
              onRemove={!pair.intake_pending && onDelete && (trigger => onDelete(pair, trigger, scope))}
              onAddExample={onAddExample && (() => onAddExample(pair, scope === 'unpinned' ? 'volume' : scope === 'trending' ? 'discovery' : scope))} />
          </div>
        </div>
        {ageInToken && <button className="pair-age" title={`Pair age: ${row.age} · Sort ${nextAgeOrder} first`} aria-label={`Sort ${title} by age, ${nextAgeOrder} first`} data-sorted={ageSorted || undefined} onClick={() => onAgeSort()}>{row.age}{ageSorted && <span aria-hidden="true"> {ageDirection === 'asc' ? '↑' : '↓'}</span>}</button>}
      </ExpandableTokenCell>
      {!ageInToken && <TableCell className="screener-age" title={`Pair age: ${row.age}`}>
        {compact ? workspaceAge(pair.pair_created_at || pair.first_seen_at, now, row.age) : row.age}
      </TableCell>}
      <QualifiedMoneyCell value={pair.volume_h24} formatted={row.vol} compact={compact} quoteClass={quoteClass} quoteDetail={quoteDetail} />
      <QualifiedMoneyCell value={pair.market_cap} formatted={row.mcap} compact={compact} quoteClass={quoteClass}
        quoteDetail={compact && compactQuoteLabel ? `${quoteLabel} · ${quoteDetail}` : quoteDetail}>
        {(!compact || compactQuoteLabel) && <small className={`freshness-note ${freshness !== 'current' ? 'freshness-note--old' : ''}`}>{compact ? compactQuoteLabel : quoteLabel}</small>}
      </QualifiedMoneyCell>
      <QualifiedMoneyCell value={pair.liquidity_usd} formatted={row.liq} compact={compact} quoteClass={quoteClass} quoteDetail={quoteDetail} />
      {!['unpinned', 'trending'].includes(scope) && [pair.price_change_5m, pair.price_change_1h].map((value, index) => <TableCell key={index}
        title={quoteDetail} className={`screener-metric ${quoteClass} ${value > 0 ? 'up' : value < 0 ? 'down' : ''}`}>
        <CompactValue short={compactChange(value)} compact={compact} full={fullChange(value)} />
      </TableCell>)}
    </TableRow>
    {isExpanded && <QualifiedDetails pair={pair} row={row} id={detailsId} columnCount={columnCount} now={now} watchlist={watchlist} />}
  </React.Fragment>

})

function CoverageValue({ value, coverage }) {
  const coveragePercent = Number.isFinite(Number(coverage)) ? Math.round(Number(coverage) * 100) : null
  return <TableCell title={coveragePercent == null ? '' : `${coveragePercent}% native window coverage`}>{money(value)}</TableCell>
}

const StreamingRow = React.memo(function StreamingRow({ pair, now, selection, expanded, onExpand, pendingAction, onAddExample }) {
  const state = (pair.streamStatus || 'waiting').replaceAll('_', ' ').toUpperCase()
  const detailsId = `streaming-pool-details-${pair.id}`
  return <><TableRow className="screener-summary-row" data-selected={selection.selected.has(pair.id) || undefined}>
    <TokenCell token={pair.symbol || '—'} contract={pair.tokenAddress} dexId={pair.dex} addedAt={pair.qualifiedAt} pair={pair} selection={selection} expanded={expanded} detailsId={detailsId} onExpand={onExpand} pendingAction={pendingAction}
      onAddExample={onAddExample && (() => onAddExample({ ...pair, chain: 'solana', pair_address: pair.pairAddress }, 'streaming'))} />
    <TableCell>{dateTime(pair.qualifiedAt)}</TableCell>
    <TableCell>{age(pair.pairCreatedAt || pair.firstSeenAt, now)}</TableCell>
    <CoverageValue value={pair.volume1m} coverage={pair.coverage1m} />
    <CoverageValue value={pair.volume5m} coverage={pair.coverage5m} />
    <CoverageValue value={pair.volume1h} coverage={pair.coverage1h} />
    <TableCell className={Number(pair.change1m) > 0 ? 'up' : Number(pair.change1m) < 0 ? 'down' : ''}>{percent(pair.change1m)}</TableCell>
    <TableCell className={Number(pair.change5m) > 0 ? 'up' : Number(pair.change5m) < 0 ? 'down' : ''}>{percent(pair.change5m)}</TableCell>
    <TableCell className={Number(pair.change1h) > 0 ? 'up' : Number(pair.change1h) < 0 ? 'down' : ''}>{percent(pair.change1h)}</TableCell>
    <TableCell><span className={`stream-state stream-state--${pair.streamStatus || 'waiting'}`} title={pair.error || ''}>{state}</span></TableCell>
  </TableRow>{expanded && <BasicPairDetails pair={pair} streaming now={now} id={detailsId} columnCount={10} />}</>
})

function StreamingTable({ pairsByAddress, loading, pendingAction, onClear, selectionKey, onAddExample }) {
  const now = useNow()
  const [query, setQuery] = useState('')
  const allPairs = Object.values(pairsByAddress)
  const term = query.trim().toLowerCase()
  const pairs = allPairs.filter(pair => [pair.symbol, pair.name, pair.pairAddress, pair.tokenAddress]
    .some(value => value?.toLowerCase().includes(term))).sort((a, b) => (b.qualifiedAt || 0) - (a.qualifiedAt || 0))
  const selection = useRowSelection(`${selectionKey}:${term}`, allPairs.map(pair => pair.id))
  const [expanded, setExpanded] = useState(() => new Set())
  function toggleExpanded(id) { setExpanded(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next }) }
  return <Card className="table-panel qualified-panel streaming-panel" as="section">
    <div className="table-title-strip table-title-strip--actions"><h2>Live Volume Stream</h2>
      <label className="trade-field"><span className="sr-only">Search Streaming</span>
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Token, name or address" />
      </label><ClearSelectedButton selection={selection} scope="streaming" onClear={onClear} pendingAction={pendingAction} /></div>
    <div className="table-scroll"><Table>
      <TableCaption>Helius streaming volume screener · indicative SOL/USD</TableCaption>
      <TableHeader><TableRow><TableHead><div className="token-column-heading"><SelectPageCheckbox ids={pairs.map(pair => pair.id)} selection={selection} title="Streaming" disabled={Boolean(pendingAction)} /><span>TOKEN</span></div></TableHead><TableHead>DATE / TIME ADDED</TableHead><TableHead>AGE</TableHead><TableHead>1M VOL</TableHead><TableHead>5M VOL</TableHead><TableHead>1H VOL</TableHead><TableHead>1M %</TableHead><TableHead>5M %</TableHead><TableHead>1HR %</TableHead><TableHead>STREAM</TableHead></TableRow></TableHeader>
      <TableBody>{pairs.map(pair => <StreamingRow key={pair.pairAddress} pair={pair} now={now} selection={selection} expanded={expanded.has(pair.id)} onExpand={() => toggleExpanded(pair.id)} pendingAction={pendingAction} onAddExample={onAddExample} />)}</TableBody>
    </Table>{!pairs.length && <div className="table-empty">{loading ? 'Connecting to streaming service…' : term ? 'No matching pools.' : 'No qualified pairs are registered for streaming yet.'}</div>}</div>
  </Card>
}

function ScannerStatusBadge({ label, variant, expanded, onClick }) {
  const [dismissed, setDismissed] = useState(false)
  return <button type="button" className="scanner-status-hint feed-details" data-dismissed={dismissed || undefined}
    aria-label={`${label} · Scanner details`} aria-describedby="scanner-status-tooltip" aria-expanded={expanded}
    aria-controls="scanner-details" onClick={onClick} onPointerEnter={() => setDismissed(false)}
    onFocus={() => setDismissed(false)} onKeyDown={event => { if (event.key === 'Escape') setDismissed(true) }}>
    <Badge variant={variant} className="static-state">
      <i aria-hidden="true" />{label.charAt(0) + label.slice(1).toLowerCase()}
    </Badge>
    <span id="scanner-status-tooltip" className="scanner-status-tooltip" role="tooltip">
      {FEED_STATUS_HINTS[label]}
    </span>
  </button>
}

function DiscoveryViewStatus({ label, view, serverTime }) {
  const { state, rows, next_retry_at: retryAt, last_error: error, intake_error: intakeError } = view
  const retrying = (state === 'blocked' || state === 'error') && retryAt > serverTime
  return <div className="scanner-summary">
    <span>{label} · {state.toUpperCase()} · {rows} rows</span>
    {error && <span>{error}</span>}
    {retrying && <span>{state === 'blocked' && view.probe_during_cooldown ? 'Open tab rechecked automatically · Next reload allowed' : 'Next retry'} {dateTime(retryAt)} ET</span>}
    {intakeError && <span>{intakeError}</span>}
  </div>
}

const LatestFetches = React.memo(function LatestFetches({ preview, quoteAt, candleAt }) {
  const now = useNow()
  return <div className="latest-fetches" title="Latest successful fetches across the scanner. Each pool has its own update time.">
    <span>Latest quote fetch <strong>{preview ? 'Preview' : quoteAt ? observationAge(quoteAt, now) : 'Waiting'}</strong></span>
    <span>Latest candle fetch <strong>{preview ? 'Preview' : candleAt ? observationAge(candleAt, now) : 'Waiting'}</strong></span>
  </div>
})

export default function App() {
  const preview = new URLSearchParams(window.location.search).get('preview') === '1'
  const [watchedChains, setWatchedChains] = useState(() => {
    if (preview) {
      try {
        const saved = JSON.parse(localStorage.getItem('scannerPreviewWatchedChains'))
        if (Array.isArray(saved) && saved.every(chain => typeof chain === 'string')) return saved
      } catch {}
    }
    return ['solana']
  })
  const [chainsPending, setChainsPending] = useState(false)
  const [chainError, setChainError] = useState('')
  const chainMutationPending = useRef(false)
  const chainRefreshEpoch = useRef(0)
  const watchedKey = [...watchedChains].sort().join(',')
  const [layout, setLayout] = useState(() => loadWorkspaceLayout(DEFAULT_WORKSPACE_LAYOUT))
  useEffect(() => saveWorkspaceLayout(layout), [layout])
  const [showDetails, setShowDetails] = useState(false)
  const [{ view, tradeTarget, historyTarget }, setPage] = useState(readPage)
  const [visited, setVisited] = useState(() => new Set(['workspace', readPage().view]))
  const [collapsed, setCollapsed] = useState(() => {
    try {
      const saved = localStorage.getItem(SIDEBAR_KEY)
      if (saved !== null) return saved === 'true'
    } catch {}
    return window.innerWidth < 900
  })
  useEffect(() => {
    try { localStorage.setItem(SIDEBAR_KEY, String(collapsed)) } catch {}
  }, [collapsed])
  const phone = usePhoneLayout()
  const showWorkspace = view === 'workspace'
  const [exampleSource, setExampleSource] = useState(null)
  const [reviewTarget, setReviewTarget] = useState(null)
  const [ledgerFilters, setLedgerFilters] = useState(null)
  const [tradeNotice, setTradeNotice] = useState(null)
  const pageTitle = useRef(null)

  useEffect(() => {
    function onHashChange() {
      setPage(readPage())
      setTradeNotice(null)
      setActionError('')
      setActionNotice('')
      window.requestAnimationFrame(() => pageTitle.current?.focus({ preventScroll: true }))
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])
  useEffect(() => {
    setVisited(previous => previous.has(view) ? previous : new Set([...previous, view]))
  }, [view])

  function navigate(destination, exampleId) {
    const hash = destination === 'workspace' ? '' : `#${destination}${exampleId ? `/${exampleId}` : ''}`
    if (hash !== window.location.hash) {
      window.location.hash = hash
    }
  }
  const addTradeExample = useStableCallback(async (pair, source) => {
    setTradeNotice({ message: `Saving ${pairName(pair)}…` })
    try {
      const { created, example } = await tradeRequest(API, '', {
        method: 'POST', data: { chain: pair.chain, pair_address: pair.pair_address, source },
      })
      setTradeNotice({ message: created ? `${pairName(example)} saved to Trade Examples.`
        : `${pairName(example)} is already saved.`, id: example.id, sourceView: view })
    } catch (error) {
      setTradeNotice({ message: error.message, error: true })
    }
  })
  const [qualifiedPairs, setQualifiedPairs] = useState(preview ? previewQualified.map((pair, index) => ({ ...pair, id: index + 1 })) : [])
  const [trendingPairs, setTrendingPairs] = useState(() => preview ? previewQualified.slice(2).map((pair, index) => ({
    ...pair, price_usd: .001, vwap_5m: [.00095, .0011, .0008, .00087][index], vwap_end: Date.now(),
    vwap_span_ms: 300000, vwap_source: 'Preview', prior_high_5m: .0009, volume_m5: [22500, 5400, 12000, 17500][index], volume_h1: 49000,
    volume_h24: 250000 + 35000 * index, first_trending_at: pair.qualified_at,
  })) : [])
  const [hiddenTrending, setHiddenTrending] = useState(() => new Set())
  const [watchlistPairs, setWatchlistPairs] = useState(() => preview ? previewQualified.slice(0, 2).map((pair, index) => ({
    ...pair, watchlist_added_at: pair.qualified_at, watchlist_reason: 'manual', source_pair_id: pair.id, volume_h24: 1240000 + index * 326500, liquidity_usd: 45700 + index * 300,
    first_trending_at: index ? null : pair.qualified_at, last_trending_at: index ? null : pair.qualified_at,
    volume_h1: 125000,
  })) : null)
  const [streamingPairs, setStreamingPairs] = useState(() => preview
    ? Object.fromEntries(previewStreaming.map(pair => [pair.pairAddress, pair]))
    : {})
  const [streamStatus, setStreamStatus] = useState(preview ? { enabled: true, status: 'connected' } : null)
  const [health, setHealth] = useState(null)
  // Keep freshness-sensitive sorting on the existing snapshot cadence even when
  // every JSON row is unchanged and can retain its identity.
  const [sortAt, setSortAt] = useState(Date.now)
  const [loading, setLoading] = useState(!preview)
  const [offline, setOffline] = useState(false)
  const [pendingAction, setPendingAction] = useState(null)
  const mutationPending = useRef(false)
  const [actionError, setActionError] = useState('')
  const [actionNotice, setActionNotice] = useState('')
  const qualifiedRefreshEpoch = useRef(0)
  const [soundEnabled, setSoundEnabled] = useState(() => {
    try { return JSON.parse(localStorage.getItem('scannerSoundEnabled') || 'false') } catch { return false }
  })
  const alertAudio = useRef(null)
  const audioUnlocked = useRef(false)
  const audioUnlocking = useRef(false)
  const priorQualified = useRef(null)
  const soundRef = useRef(soundEnabled)
  soundRef.current = soundEnabled

  useEffect(() => {
    function unlockSound() {
      if (soundRef.current) unlockAudio()
    }
    window.addEventListener('pointerdown', unlockSound)
    return () => window.removeEventListener('pointerdown', unlockSound)
  }, [])

  function unlockAudio() {
    if (audioUnlocked.current || audioUnlocking.current) return
    alertAudio.current ||= new Audio(`${import.meta.env.BASE_URL}sounds/qualified.wav`)
    const audio = alertAudio.current
    audio.preload = 'auto'
    audio.muted = true
    audioUnlocking.current = true
    audio.play().then(() => {
      audio.pause()
      audio.currentTime = 0
      audio.muted = false
      audioUnlocked.current = true
      audioUnlocking.current = false
    }).catch(() => {
      audio.muted = false
      audioUnlocking.current = false
    })
  }

  function playAlert() {
    if (!alertAudio.current) return
    alertAudio.current.currentTime = 0
    alertAudio.current.play().catch(() => {})
  }

  function toggleSound() {
    if (!soundEnabled) unlockAudio()
    setSoundEnabled(value => {
      localStorage.setItem('scannerSoundEnabled', JSON.stringify(!value))
      return !value
    })
  }

  async function changeChains(chains) {
    if (chainMutationPending.current) return
    chainMutationPending.current = true
    chainRefreshEpoch.current += 1
    qualifiedRefreshEpoch.current += 1
    setChainsPending(true)
    setChainError('')
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 10000)
    try {
      let result = { watched_chains: chains }
      if (preview) {
        try { localStorage.setItem('scannerPreviewWatchedChains', JSON.stringify(chains)) } catch {}
      } else {
        const response = await fetch(`${API}/api/chains`, {
          method: 'PATCH', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ watched_chains: chains }), signal: controller.signal,
        })
        if (!response.ok) throw new Error('Could not save chains')
        result = await response.json()
        setHealth(status => ({ ...status, ...result }))
      }
      setWatchedChains(result.watched_chains)
      priorQualified.current = null
    } catch {
      setChainError('Could not confirm chain selection. Reconnecting; please check before retrying.')
    } finally {
      window.clearTimeout(timeout)
      chainRefreshEpoch.current += 1
      chainMutationPending.current = false
      setChainsPending(false)
      window.dispatchEvent(new Event('scanner:refresh'))
    }
  }

  useEffect(() => {
    if (preview) return undefined
    let active = true
    let running = false
    let pending = false
    let controller
    let debounce
    async function refresh() {
      if (running) { pending = true; return }
      running = true
      const refreshEpoch = qualifiedRefreshEpoch.current
      const chainsEpoch = chainRefreshEpoch.current
      try {
        controller = new AbortController()
        const timeout = window.setTimeout(() => controller.abort(), 10000)
        let snapshot
        try {
          const response = await fetch(`${API}/api/snapshot?include_watchlist=true`, { cache: 'no-store', signal: controller.signal })
          if (!response.ok) throw new Error('Scanner API unavailable')
          snapshot = await response.json()
        } finally { window.clearTimeout(timeout) }
        const qualified = { pairs: snapshot.qualified }
        const status = snapshot.health
        if (active) {
          const ids = new Set(qualified.pairs.filter(pair => pair.candle_verification === 'verified'
            || pair.qualification_trigger).map(pair => pair.id))
          if (!mutationPending.current && refreshEpoch === qualifiedRefreshEpoch.current) {
            if (priorQualified.current && soundRef.current && [...ids].some(id => !priorQualified.current.has(id))) playAlert()
            priorQualified.current = ids
            setSortAt(Date.now())
            setQualifiedPairs(current => reconcileRows(current, qualified.pairs.concat(snapshot.pending_sightings || EMPTY_ROWS)))
            setTrendingPairs(current => reconcileRows(current, snapshot.trending || EMPTY_ROWS))
            if (snapshot.watchlist) setWatchlistPairs(current => reconcileRows(current, snapshot.watchlist))
          }
          if (!chainMutationPending.current && chainsEpoch === chainRefreshEpoch.current) {
            setHealth(status)
            if (Array.isArray(status.watched_chains)) {
              setWatchedChains(current => [...current].sort().join(',') === [...status.watched_chains].sort().join(',') ? current : status.watched_chains)
            }
          }
          setOffline(false)
        }
      } catch {
        if (active) setOffline(true)
      } finally {
        running = false
        if (active) setLoading(false)
        if (pending && active) { pending = false; refresh() }
      }
    }
    refresh()
    const events = new EventSource(`${API}/api/events`)
    let healthRunning = false
    let healthController
    async function refreshHealth() {
      if (healthRunning) return
      healthRunning = true
      const chainsEpoch = chainRefreshEpoch.current
      healthController = new AbortController()
      const timeout = window.setTimeout(() => healthController.abort(), 10000)
      try {
        const response = await fetch(`${API}/health`, { cache: 'no-store', signal: healthController.signal })
        if (response.ok) {
          const status = await response.json()
          if (active && !chainMutationPending.current && chainsEpoch === chainRefreshEpoch.current) {
            setHealth(status)
            if (Array.isArray(status.watched_chains)) setWatchedChains(current =>
              [...current].sort().join(',') === [...status.watched_chains].sort().join(',') ? current : status.watched_chains)
          }
        }
      } catch {} finally { window.clearTimeout(timeout); healthRunning = false }
    }
    events.onmessage = event => {
      let message
      try { message = JSON.parse(event.data) } catch { return }
      if (message.type === 'heartbeat') return
      const topics = message.topics || []
      if (topics.includes('chains_updated')) priorQualified.current = null
      if (topics.includes('health')) refreshHealth()
      const analyticsUpdated = topics.includes('watchlist_analytics_updated')
      if (message.type !== 'snapshot' && !analyticsUpdated && !topics.some(topic => topic.startsWith('qualified'))) return
      if (message.type === 'snapshot' && running) return
      if (debounce) return
      debounce = window.setTimeout(() => { debounce = null; refresh() }, 500)
    }
    const onVisible = () => { if (!document.hidden) refresh() }
    document.addEventListener('visibilitychange', onVisible)
    const onOffline = () => setOffline(true)
    window.addEventListener('offline', onOffline)
    window.addEventListener('pageshow', onVisible)
    window.addEventListener('online', refresh)
    window.addEventListener('scanner:refresh', refresh)
    const fallback = window.setInterval(refresh, 5000)
    return () => {
      active = false
      events.close()
      controller?.abort()
      healthController?.abort()
      window.clearTimeout(debounce)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('offline', onOffline)
      window.removeEventListener('pageshow', onVisible)
      window.removeEventListener('online', refresh)
      window.removeEventListener('scanner:refresh', refresh)
      window.clearInterval(fallback)
    }
  }, [preview])

  async function mutateQualified(action, path, method, body, applyResult) {
    if (mutationPending.current) return
    mutationPending.current = true
    qualifiedRefreshEpoch.current += 1
    setPendingAction(action)
    setActionError('')
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 15000)
    try {
      let result = action.kind === 'clear' ? { deleted_ids: body.ids, skipped_ids: [] }
        : { pinned_at: body?.pinned ? Date.now() : null }
      if (!preview) {
        const response = await fetch(`${API}${path}`, {
          method, signal: controller.signal,
          ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
        })
        if (response.status === 404) {
          // Another client removed this pool. Reconcile instead of resurrecting it.
          const setRows = action.kind === 'watchlist-delete' ? setWatchlistPairs : setQualifiedPairs
          setRows(rows => rows.filter(pair => pair.id !== action.id))
          setActionError('This pool was removed by another client. The screener has been refreshed.')
          return
        }
        if (!response.ok) throw new Error('Request failed')
        result = await response.json()
      }
      await applyResult(result, controller.signal)
      return result
    } catch {
      setActionError(`Could not confirm ${action.label}. Refreshing from the server; check the row before retrying.`)
    } finally {
      window.clearTimeout(timeout)
      qualifiedRefreshEpoch.current += 1
      mutationPending.current = false
      setPendingAction(null)
      window.dispatchEvent(new Event('scanner:refresh'))
    }
  }

  const pinQualified = useStableCallback(function pinQualified(pair) {
    return mutateQualified({ kind: 'pin', id: pair.id, label: `pin change for ${pair.symbol || pair.token}` },
      `/api/qualified/${pair.id}`, 'PATCH', { pinned: !pair.pinned_at }, result => {
        setQualifiedPairs(rows => rows.map(row => row.id === pair.id ? { ...row, pinned_at: result.pinned_at } : row))
      })
  })

  const deleteQualified = useStableCallback(function deleteQualified(pair) {
    if (mutationPending.current) return
    const address = pair.pair_address || pair.contract || ''
    if (!window.confirm(`Delete ${pair.symbol || pair.token} (pool ${address.slice(0, 6)}…${address.slice(-6)})? This permanently removes its saved metrics and prevents this exact pool from being added again. This cannot be undone.`)) return
    return mutateQualified({ kind: 'delete', id: pair.id, label: `deletion of ${pair.symbol || pair.token}` },
      `/api/qualified/${pair.id}`, 'DELETE', null, () => {
        setQualifiedPairs(rows => rows.filter(row => row.id !== pair.id))
      })
  })

  const deleteWatchlist = useStableCallback(function deleteWatchlist(pair) {
    if (mutationPending.current || !window.confirm(`Remove ${pair.symbol} from the Watchlist? This pool will not be added to the Watchlist again automatically.`)) return
    return mutateQualified({ kind: 'watchlist-delete', id: pair.id, label: `removal of ${pair.symbol} from the Watchlist` },
      `/api/watchlist/${pair.id}`, 'DELETE', null, () => {
        setWatchlistPairs(rows => rows.filter(row => row.id !== pair.id))
      })
  })

  const clearSelected = useStableCallback(function clearSelected(scope, ids) {
    if (mutationPending.current || !ids.length) return
    const name = CLEAR_SCOPE_NAMES[scope]
    setActionNotice('')
    return mutateQualified({ kind: 'clear', scope, label: `removing selected rows from ${name}` },
      '/api/rows', 'DELETE', { scope, ids }, result => {
        const removed = new Set(result.deleted_ids)
        if (scope === 'watchlist') {
          setWatchlistPairs(rows => rows.filter(row => !removed.has(row.id)))
        } else {
          setQualifiedPairs(rows => rows.filter(row => !removed.has(row.id)))
          setStreamingPairs(rows => Object.fromEntries(Object.entries(rows).filter(([, row]) => !removed.has(row.id))))
        }
        setActionNotice(`${result.deleted_ids.length} selected ${result.deleted_ids.length === 1 ? 'row' : 'rows'} removed from ${name}.${result.skipped_ids.length ? ` ${result.skipped_ids.length} no longer belonged to this table; refreshing.` : ''}`)
      })
  })

  const streamingEnabled = health?.streaming?.enabled
  useEffect(() => {
    if (preview) return undefined
    if (streamingEnabled !== true) {
      if (streamingEnabled === false) setStreamStatus({ enabled: false, status: 'disabled' })
      return undefined
    }
    let active = true
    let socket
    let retry
    let retryDelay = 1000
    let sequence = 0

    async function loadSnapshot() {
      const refreshEpoch = qualifiedRefreshEpoch.current
      const response = await fetch(`${API}/api/streaming`, { cache: 'no-store' })
      if (!response.ok) throw new Error('Streaming snapshot unavailable')
      const snapshot = await response.json()
      if (!active) return
      if (!mutationPending.current && refreshEpoch === qualifiedRefreshEpoch.current) {
        setStreamingPairs(Object.fromEntries(snapshot.pairs.map(pair => [pair.pairAddress, pair])))
        setStreamStatus(snapshot.stream)
        sequence = Math.max(sequence, snapshot.sequence || 0)
      }
      return snapshot
    }

    function connect() {
      if (!active) return
      socket = new WebSocket(STREAM_WS)
      socket.onopen = () => { retryDelay = 1000 }
      socket.onmessage = async event => {
        const message = JSON.parse(event.data)
        if (message.sequence && sequence && message.sequence > sequence + 1) {
          try { await loadSnapshot() } catch {}
          return
        }
        sequence = Math.max(sequence, message.sequence || 0)
        if (message.type === 'stream_status') setStreamStatus(message.stream)
        if (message.type === 'pair_added' && message.pair) {
          setStreamingPairs(rows => ({ ...rows, [message.pair.pairAddress]: message.pair }))
        }
        if (message.type === 'pair_removed') {
          setStreamingPairs(rows => {
            const next = { ...rows }
            delete next[message.pairAddress]
            return next
          })
        }
        if (message.type === 'streaming_patch') {
          setStreamingPairs(rows => {
            const next = { ...rows }
            for (const [address, changes] of Object.entries(message.updates || {})) {
              if (next[address]) next[address] = { ...next[address], ...changes }
            }
            return next
          })
        }
      }
      socket.onclose = () => {
        if (!active) return
        setStreamStatus(status => ({ ...(status || {}), status: 'disconnected' }))
        retry = window.setTimeout(startStream, retryDelay)
        retryDelay = Math.min(retryDelay * 2, 30000)
      }
    }

    async function startStream() {
      try {
        const snapshot = await loadSnapshot()
        if (active && snapshot?.stream?.enabled) connect()
      } catch {
        if (active) {
          setStreamStatus({ status: 'unavailable' })
          retry = window.setTimeout(startStream, retryDelay)
          retryDelay = Math.min(retryDelay * 2, 30000)
        }
      }
    }
    const refreshStream = () => { loadSnapshot().catch(() => {}) }
    window.addEventListener('scanner:refresh', refreshStream)
    startStream()
    return () => {
      active = false
      window.removeEventListener('scanner:refresh', refreshStream)
      window.clearTimeout(retry)
      socket?.close()
    }
  }, [preview, streamingEnabled])

  const feed = !watchedChains.length ? { label: 'NO CHAINS SELECTED', detail: 'Select a chain to resume watching.' }
    : feedStatus(health, { offline, preview })
  const watchedQualified = useMemo(() => qualifiedPairs.filter(pair => watchedChains.includes(pair.chain || 'solana')), [qualifiedPairs, watchedKey])
  const tracked = (watchlistPairs ?? EMPTY_ROWS).filter(pair => watchedChains.includes(pair.chain))
  const watchlistEntries = tracked.filter(pair => inWatchlist(pair.watchlist_reason))
  const visibleTrending = trendingPairs.filter(pair => watchedChains.includes(pair.chain) && !hiddenTrending.has(pair.id) && pair.pair_created_at > sortAt - 86400000)
  const trendingStale = health?.trending_stale_after_seconds ?? health?.market_stale_after_seconds ?? 180
  const clearTrending = async (_scope, ids) => {
    setHiddenTrending(current => new Set([...current, ...ids]))
    return { deleted_ids: ids, skipped_ids: [] }
  }
  const watchedStreaming = watchedChains.includes('solana') ? streamingPairs : {}
  const qualifiedTableProps = {
    sortAt,
    pendingAction, onClear: clearSelected, selectionKey: watchedKey,
    onAddExample: preview ? undefined : addTradeExample,
    staleAfterSeconds: health?.market_stale_after_seconds ?? 180,
  }

  const statusVariant = offline ? 'destructive' : preview ? 'outline' : health?.status === 'ok' ? 'success' : 'default'

  return <DiscoveryTools api={API} rows={watchedQualified} staleAfterSeconds={qualifiedTableProps.staleAfterSeconds}
    offline={offline} preview={preview} onSearchResult={target => {
      setReviewTarget(target)
      setExampleSource(null)
      navigate('examples', target.id)
    }}>
    {phone && showWorkspace ? <MobileDiscovery key={watchedKey} api={API} preview={preview}
      qualified={watchedQualified} trending={visibleTrending} watchlist={watchlistEntries}
      staleAfter={qualifiedTableProps.staleAfterSeconds} trendingStale={trendingStale}
      feed={feed} offline={offline} loading={loading} refreshedAt={sortAt}
      chains={watchedChains} chainOptions={health?.available_chains} chainsPending={chainsPending}
      chainError={chainError} onChains={changeChains} sound={soundEnabled} onSound={toggleSound}
      copyContract={copyContract} onPin={pinQualified} pending={pendingAction}
      onPreviewWatch={pair => setWatchlistPairs(rows => [{ ...pair, watchlist_reason: 'manual',
        source_pair_id: pair.id, watchlist_added_at: Date.now() }, ...rows])} /> : <>
    <HoverChart api={API} preview={preview} />
    <div className="app-frame" data-collapsed={collapsed || undefined}>
    <AppSidebar key={watchedKey} collapsed={collapsed} onToggle={() => setCollapsed(previous => !previous)}
      rows={watchlistEntries} loading={watchlistPairs === null && !offline} onClear={clearSelected}
      pendingAction={pendingAction} staleAfterSeconds={qualifiedTableProps.staleAfterSeconds}>
        <TriageToolbar />
        <ChainSelector chains={watchedChains} options={health?.available_chains} pending={chainsPending} disabled={!preview && !health} error={chainError} onChange={changeChains} />
        <Button variant="stone" size="sm" onClick={toggleSound} aria-pressed={soundEnabled}><Icon name={soundEnabled ? 'sound' : 'mute'} size={14} /> Sound {soundEnabled ? 'on' : 'off'}</Button>
        {showWorkspace && <Button variant="ghost" size="sm" className="rail-reset" onClick={() => setLayout(DEFAULT_WORKSPACE_LAYOUT)}><Icon name="reset" size={13} />Reset layout</Button>}
    </AppSidebar>
    <div className={`app-shell${showWorkspace ? ' app-shell--workspace' : ''}`} data-text-size="auto">
    <Card className="topbar" as="header">
      <h1 ref={pageTitle} className="page-title" tabIndex={-1}>{PAGE_TITLES[view]}</h1>
      <TopNavigation view={view}
        onNavigate={destination => { setReviewTarget(null); setExampleSource(null); if (destination === 'trades') setLedgerFilters(null); navigate(destination) }} />
      <div className="header-status">
        <LatestFetches preview={preview} quoteAt={health?.last_market_success} candleAt={health?.last_chart_success} />
        <ScannerStatusBadge label={feed.label} variant={statusVariant} expanded={showDetails}
          onClick={() => setShowDetails(value => !value)} />
      </div>
    </Card>
    <section id="scanner-details" aria-label="Scanner details" hidden={!showDetails}>
    <div className="scanner-summary">
      <span>LIQ ≥ $5K · FIRST CANDLE: 1M ≥ {money(health?.thresholds?.['1m'] ?? 5000)} · 5M ≥ {money(health?.thresholds?.['5m'] ?? 10000)} · 1H ≥ {money(health?.thresholds?.['1h'] ?? 100000)}</span>
      <span>{health?.candidate_count ?? 0} CHECKING · {health?.screening_count ?? 0} SCREENING · {health?.screener_count ?? qualifiedPairs.length} SAVED · {health?.qualified_count ?? qualifiedPairs.length} VERIFIED · MARKET {Number(health?.market_refresh_seconds ?? 10).toFixed(health?.market_refresh_seconds % 1 ? 1 : 0)}S</span>
      {Object.entries(health?.discovery_views || {}).map(([window, state]) => state.url && <a key={window} href={state.url} target="_blank" rel="noreferrer">{window.toUpperCase()} DISCOVERY ↗</a>)}
    </div>
    {health?.providers && <div className="scanner-summary" title={health.providers.coverage}>
      <span>{health.discovery_source === 'helius' ? 'SOLANA · HELIUS' : health.discovery_source === 'jupiter' ? 'SOLANA · JUPITER API' : `${watchedChains.map(chain => chain.toUpperCase()).join(' + ') || 'PAUSED'} · PLAYWRIGHT`} DISCOVERY · {(health.candle_source || 'GeckoTerminal').toUpperCase()} CANDLES · DEXSCREENER QUOTES</span>
      {health.discovery_source === 'jupiter' && <span>{health.providers.coverage}</span>}
      {health.discovery_source === 'helius' ? <span title={health.providers.credit_note}>HELIUS TODAY {Number(health.providers.helius_credits_today).toLocaleString()} / {Number(health.providers.helius_daily_limit).toLocaleString()} · MONTH {Number(health.providers.helius_credits_month).toLocaleString()} / {Number(health.providers.helius_monthly_limit).toLocaleString()}</span> : <span>{health.discovery_diagnostics?.observations?.pending || 0} PENDING</span>}
      <span>CANDLES ≤ {Number(Number(health.providers.candle_requests_per_minute || 0).toFixed(1))}/MIN</span>
    </div>}
    {health?.discovery_source === 'jupiter' && health.providers?.mint_queue && <div className="scanner-summary">
      <span>PUMPPORTAL · {health.providers.migrations.state.toUpperCase()} · {health.providers.migrations.received ?? 0} MIGRATIONS SINCE START</span>
      <span>{health.providers.mint_queue.pending} MINTS TRACKED · {health.providers.mint_queue.due} DUE · {health.providers.mint_queue.overdue_seconds}S MAX DELAY</span>
      <span>DEX LAST 60S · {health.providers.dex_requests.total}/{health.providers.dex_requests.total_limit ?? 240} · {health.providers.dex_requests.monitoring} PRICES · {health.providers.dex_requests.discovery} DISCOVERY · {health.providers.dex_requests.metadata} METADATA</span>
      <span>SINCE START · {health.providers.dex_requests.rate_limits} DEX RATE LIMITS · {health.providers.dex_requests.cache_hits} POOL CACHE HITS · {health.providers.closed_candle_reuse} CANDLES REUSED</span>
    </div>}
    {Object.entries(health?.discovery_views || {}).map(([view, state]) => <DiscoveryViewStatus key={view}
      label={view === 'combined' ? 'Discovery' : `${view.toUpperCase()} discovery`} view={state} serverTime={health.server_time} />)}
    {health?.trending_discovery && <DiscoveryViewStatus label="Trending 24H" view={health.trending_discovery} serverTime={health.server_time} />}
    {health?.providers?.last_gap_at > 0 && <div className="scanner-summary">A discovery interruption occurred. Recent pools are backfilled where available; missed creations cannot be guaranteed recovered.</div>}
    {(offline || health?.last_error) && <div className="feed-warning" role="status"><p><strong>{feed.label}.</strong> {feed.detail}</p>{!offline && Object.keys(health?.errors || {}).length > 0 && <details><summary>Details</summary><ul>{Object.entries(health.errors).map(([key, message]) => <li key={key}>{message}</li>)}</ul></details>}</div>}
    {(!!health?.market_unavailable_count || !!health?.unverified_count) && <div className="scanner-summary">{health?.market_unavailable_count || 0} saved pools have no current API quote · {health?.unverified_count || 0} pools could not be verified from available first-candle history.</div>}
    {!!health?.candidate_backlog && feed.label !== 'CANDLES DELAYED' && <div className="feed-warning">{health.candidate_backlog} candidates queued more than 30 seconds. Feed limits can delay qualification.</div>}
    </section>
    {!watchedChains.length && <p className="chain-paused" role="status">No chains selected. Choose a chain in the sidebar to resume watching. Your saved pools are preserved.</p>}
    {!['volume', 'watchlist'].includes(view) && actionError && <div className="table-action-error" role="alert">{actionError}</div>}
    <div className="screener-notice" role="status">{actionNotice}</div>
    {tradeNotice && <div className="trade-save-notice" role={tradeNotice.error ? 'alert' : 'status'}>
      <span>{tradeNotice.message}</span>
      {tradeNotice.id && <button type="button" onClick={() => { setReviewTarget(null); setExampleSource(tradeNotice.sourceView); navigate('examples', tradeNotice.id) }}>Open example</button>}
      <button type="button" aria-label="Dismiss message" onClick={() => setTradeNotice(null)}>×</button>
    </div>}
    {(showWorkspace || visited.has('workspace')) && <main className="tables-layout view-workspace" hidden={!showWorkspace}>
      <ScannerWorkspace layout={layout} onLayoutChange={setLayout} panels={[
        { id: 'volume', title: CLEAR_SCOPE_NAMES.unpinned, render: moveHandle => <div className="volume-stack"><QualifiedScreeners {...qualifiedTableProps}
          compact onNotice={setActionNotice} moveHandle={moveHandle} pairs={watchedQualified}
          loading={loading} onDelete={deleteQualified} onPin={pinQualified} />
          <QualifiedScreeners {...qualifiedTableProps} trending compact onNotice={setActionNotice} pairs={visibleTrending}
            onClear={clearTrending} staleAfterSeconds={trendingStale} loading={loading} /></div> },
        { id: 'watchlist', title: 'Signal screeners', render: moveHandle => <SignalScreeners
          moveHandle={moveHandle} trending={visibleTrending} qualified={watchedQualified}
          loading={loading} offline={offline} pendingAction={pendingAction} /> },
      ]} />
    </main>}
    {(view === 'volume' || visited.has('volume')) && <main className="tables-layout view-volume" hidden={view !== 'volume'}>
      <QualifiedScreeners {...qualifiedTableProps} actionError={actionError}
        pairs={watchedQualified} loading={loading} onDelete={deleteQualified} onPin={pinQualified} />
      <QualifiedScreeners {...qualifiedTableProps} trending pairs={visibleTrending} onClear={clearTrending} staleAfterSeconds={trendingStale} loading={loading} />
      {streamStatus?.enabled && <StreamingTable pendingAction={pendingAction} onClear={clearSelected}
        selectionKey={watchedKey} pairsByAddress={watchedStreaming} loading={loading && !streamStatus}
        onAddExample={preview ? undefined : addTradeExample} />}
    </main>}
    {(view === 'watchlist' || visited.has('watchlist')) && <main className="tables-layout view-watchlist" hidden={view !== 'watchlist'}>
      <QualifiedScreeners {...qualifiedTableProps} actionError={actionError} watchlist
        pairs={watchlistPairs ?? EMPTY_ROWS} loading={watchlistPairs === null && !offline} onDelete={deleteWatchlist} />
    </main>}
    {(view === 'discovery' || visited.has('discovery')) && <main className="tables-layout view-discovery" hidden={view !== 'discovery'}>
      <div className="discovery-section"><DiscoveryHistoryTable key={historyTarget ? `${historyTarget.chain}/${historyTarget.pool}` : 'all'} target={historyTarget} preview={preview} active={view === 'discovery'}
        onAddExample={preview ? undefined : addTradeExample} /></div>
    </main>}
    {view === 'examples' && <main className="tables-layout view-examples">
      {exampleSource && <div><Button variant="stone" size="sm" onClick={() => navigate(exampleSource)}>
        ← {PAGE_TITLES[exampleSource]}
      </Button></div>}
      <TradeExamples key={`${tradeTarget ?? 'library'}/${reviewTarget?.commentId ?? ''}`}
        api={API} initialId={tradeTarget} initialLocation={reviewTarget?.id === tradeTarget ? reviewTarget : null} preview={preview} />
    </main>}
    {view === 'plan' && <main className="tables-layout trading-page"><TradingPlan api={API} preview={preview} /></main>}
    {view === 'trades' && <main className="tables-layout trading-page"><TradeLedger api={API} preview={preview} initialFilters={ledgerFilters} /></main>}
    {view === 'analysis' && <main className="tables-layout trading-page"><TradeAnalysis api={API} preview={preview}
      onOpenTrades={filters => { setLedgerFilters(filters); navigate('trades') }} /></main>}
    </div>
  </div>
    </>}
  </DiscoveryTools>
}
