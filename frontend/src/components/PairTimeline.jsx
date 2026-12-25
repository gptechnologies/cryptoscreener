import { inWatchlist } from '../triage.js'
import React, { useEffect, useState } from 'react'
import { dateTime, discoveryTime } from '../formatting.js'
import { Button } from './ui.jsx'

const sources = { '5m': '5m volume filter', '1h': '1h volume filter', combined: 'Combined volume filter', trending_24h: '24H Trending' }
const exits = {
  hour_liquidity_passed: 'Continued in Watchlist after the one-hour liquidity check',
  watchlist_dismissed: 'Previously removed from Watchlist',
  age_limit: 'Reached the one-hour pool age limit',
  age_limit_checks_unavailable: 'Age limit reached with checks still incomplete',
  promoted_to_watchlist: 'Moved to tracking after reaching $1M in 24h volume',
  quote_unavailable_age_24h: 'Quote unavailable at 24 hours or older',
  below_thresholds: 'First candles fell below the volume thresholds',
  failed_checks: 'Did not pass scanner checks',
  manual: 'Removed manually',
}
const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 })
const money = value => Number.isFinite(value) ? usd.format(value) : '—'
const readable = code => code?.replaceAll('_', ' ')

function describe({ kind, reason }, data, watchlistReasons) {
  const source = sources[reason] || readable(reason)
  const floor = /^liquidity_below_(\d+)$/.exec(reason)
  const exit = floor ? 'Liquidity fell below ' + money(Number(floor[1])) : exits[reason] || readable(reason)
  const volume = data.qualification_volume ?? data.candles[reason]
  switch (kind) {
    case 'created': return ['Pool created']
    case 'discovered': return ['First discovered', source]
    case 'seen': return ['Also found by', source]
    case 'quote': return ['First recorded quote']
    case 'admitted': return ['Entered New Pair Volume']
    case 'qualified': return ['Passed volume verification', [reason && reason + ' candle', volume != null && money(volume)].filter(Boolean).join(' · ')]
    case 'exited': return ['Left New Pair Volume', exit || 'Reason unavailable']
    case 'removed': return ['Removed from scanner', exit || 'Reason unavailable']
    case 'tracked': return [inWatchlist(reason) ? 'Added to Watchlist' : 'Added to Tracked Pools', watchlistReasons[reason] || readable(reason)]
    case 'untracked': return ['Tracking ended', exit || 'Reason unavailable']
    case 'pinned': return ['Pinned in Volume']
    case 'unpinned': return ['Unpinned in Volume']
    case 'last_trending': return ['Last seen in 24H Trending']
    case 'age_cutoff': return ['Reached 24H Trending age limit']
    default: return [readable(kind)]
  }
}

function previewTimeline(pair) {
  const at = pair.discovered_at
  return { events: [
    { at: pair.pair_created_at, kind: 'created' }, { at, kind: 'discovered', reason: '5m' },
    { at: at + 500, kind: 'quote' }, { at: at + 700, kind: 'admitted' },
    { at: at + 900, kind: 'qualified', reason: '1m' }, { at: at + 1200, kind: 'seen', reason: 'trending_24h' },
  ], locations: ['New Pair Volume', '24H Trending Pairs'], verification: 'QUALIFIED',
  candles: { '1m': pair.qualification_volume }, latest: pair }
}

export default function PairTimeline({ api, pair, watchlistReasons }) {
  const [data, setData] = useState(null)
  const [retry, setRetry] = useState(0)
  const { chain, pair_address: pool, preview } = pair
  useEffect(() => {
    if (preview) return
    const controller = new AbortController()
    let active = true
    const timer = setTimeout(() => controller.abort(), 10000)
    setData(null)
    fetch(`${api}/api/discovery-history/timeline?${new URLSearchParams({ chain, pool })}`,
      { cache: 'no-store', signal: controller.signal })
      .then(response => {
        if (!response.ok) throw new Error()
        return response.json()
      })
      .then(result => { if (active) setData(result) })
      .catch(() => { if (active) setData({ error: true }) })
      .finally(() => clearTimeout(timer))
    return () => { active = false; clearTimeout(timer); controller.abort() }
  }, [api, chain, pool, preview, retry])

  const history = preview ? previewTimeline(pair) : data
  if (!history) return <p role="status">Loading pair timeline…</p>
  if (history.error) return <p role="alert">Could not load pair timeline. <Button size="sm" variant="stone" onClick={() => setRetry(n => n + 1)}>Retry</Button></p>
  const { locations, events, latest, candles, verification, intake } = history
  const status = { pending: 'Awaiting verification', expired: 'Discovery expired', ignored: 'Excluded from scanner' }
  const check = { FAILED: 'First candles below volume thresholds', UNVERIFIED: 'First-candle history incomplete' }
  const pending = ['NEW', 'WATCHING_1M', 'WATCHING_5M', 'WATCHING_1H', 'SCREENING', 'ERROR'].includes(verification)
  const recorded = Object.entries(candles).filter(([, amount]) => amount != null)
  return <div className="pair-timeline">
    <div>
      <h3>Pair timeline <span>New York time</span></h3>
      <ol>{events.map((event, index) => {
        const [label, detail] = describe(event, history, watchlistReasons)
        return <li key={index} data-event={event.kind}>
          <time dateTime={new Date(event.at).toISOString()} title={discoveryTime(event.at)}>{dateTime(event.at)}</time>
          <div><strong>{label}</strong>{detail && <span>{detail}</span>}</div>
        </li>
      })}</ol>
      {!events.length && <p>No dated events were saved for this pair.</p>}
    </div>
    <div className="timeline-result">
      <h3>Scanner status</h3>
      <strong>{locations.join(' · ') || status[intake?.status] || (pending && !events.some(e => e.kind === 'exited') ? 'Under review' : 'History only')}</strong>
      {history.trending_block && <p>{history.trending_block === 'low_volume'
        ? '24H Trending requires more than $100K in 24h volume.' : 'Waiting for 24h volume to check Trending eligibility.'}</p>}
      {intake?.last_error && <p>{intake.last_error}</p>}
      {check[verification] && <p>{check[verification]}</p>}
      {recorded.length > 0 && <p>First candle volume · {recorded.map(([tf, amount]) => tf + ' ' + money(amount)).join(' · ')}</p>}
      <dl className="timeline-quotes">
        <div><dt>Market data</dt><dd>First quote</dd><dd>Last saved</dd></div>
        {[['Market cap', 'market_cap'], ['Liquidity', 'liquidity_usd'], ['24h volume', 'volume_h24']].map(([label, field]) =>
          <div key={field}><dt>{label}</dt><dd>{money(pair[field])}</dd><dd>{money(latest?.[field])}</dd></div>)}
      </dl>
      <p>{latest ? 'Last saved quote · ' + discoveryTime(latest.market_updated_at) : 'No later quote on record.'}</p>
    </div>
  </div>
}
