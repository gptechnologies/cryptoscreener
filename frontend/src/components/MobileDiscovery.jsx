import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { contractFor, filterRows, listRows, nextPage, pinTarget, scanners, swipeDirection } from '../mobileDiscovery.js'
import { columnsForScreener, compactChange, defaultSort, nextSort, quoteState, selectScreener } from '../screener.js'
import { useNow } from '../renderHooks.js'
import { pairKey, externalChart } from '../triage.js'
import { amount, shortAge } from './AppSidebar.jsx'
import { InlineChart } from './HoverChart.jsx'
import { useTriage } from './DiscoveryTools.jsx'
import { ColumnSortButton } from './ScreenerTable.jsx'
import ScreenerTitle from './ScreenerTitle.jsx'
import ChainSelector from './ChainSelector.jsx'
import Icon from './Icon.jsx'
import { Dialog } from './ui.jsx'
import './mobileDiscovery.css'

const phoneQuery = '(max-width: 700px), (pointer: coarse) and (max-width: 960px) and (max-height: 540px)'
export function usePhoneLayout() {
  const [phone, setPhone] = useState(() => window.matchMedia(phoneQuery).matches)
  useEffect(() => {
    const media = window.matchMedia(phoneQuery)
    const update = () => setPhone(media.matches)
    update()
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  return phone
}

function useSwipes(move) {
  const start = useRef(null)
  const dragged = useRef(false)
  return {
    onPointerDown(event) {
      if (!event.isPrimary || event.button !== 0) {
        start.current = null
        dragged.current = true
        return
      }
      const x = event.clientX
      dragged.current = false
      start.current = { id: event.pointerId, x, y: event.clientY, edge: x < 20 || x > window.innerWidth - 20 }
      const target = event.target.closest('button') || event.currentTarget
      target.setPointerCapture(event.pointerId)
    },
    onPointerMove(event) {
      const point = start.current
      if (point && Math.hypot(event.clientX - point.x, event.clientY - point.y) > 10) dragged.current = true
    },
    onPointerCancel() {
      start.current = null
      dragged.current = true
    },
    onPointerUp(event) {
      const point = start.current
      start.current = null
      if (!point || point.id !== event.pointerId) return
      const dx = event.clientX - point.x, dy = event.clientY - point.y
      if (Math.hypot(dx, dy) > 10) dragged.current = true
      const direction = swipeDirection(dx, dy)
      if (direction && !point.edge) move(direction)
    },
    onClickCapture(event) {
      if (event.detail && dragged.current) {
        event.preventDefault()
        event.stopPropagation()
      }
    },
  }
}

function metric(pair, label) {
  switch (label) {
    case '24H Vol': return amount(pair.volume_h24)
    case 'Mcap': return amount(pair.market_cap)
    case 'Liq.': return amount(pair.liquidity_usd)
    case '5M Vol': return amount(pair.volume_m5)
    case '5M %': return compactChange(pair.price_change_5m)
    case 'vs VWAP': return pair.distance < .05 ? '<0.1%' : compactChange(pair.distance)
    case 'RVOL': return pair.ratio.toFixed(1) + '×'
  }
}

const symbol = pair => pair.symbol || pair.token || pair.name || 'Unknown'
const rowHeight = 55

// Render only the visible rows and a buffer, even for very large snapshots.
function PhoneList({ scanner, rows, now, staleAfter, loading, offline, query, copied,
  scroll, onCopy, onChart, onMove, sort, onSort }) {
  const list = useRef(null)
  const [top, setTop] = useState(scroll.current[scanner.scope] || 0)
  const gestures = useSwipes(onMove)
  const columns = columnsForScreener(scanner.scope)
  useLayoutEffect(() => {
    list.current.scrollTop = scroll.current[scanner.scope] || 0
  }, [scroll, scanner])
  const first = Math.max(0, Math.floor(top / rowHeight) - 6)
  const empty = loading ? 'Connecting to scanner…' : offline ? 'Feed offline. Retrying…'
    : query ? 'No matching pairs.' : scanner.scope === 'pinned' ? 'Pin a pair from its chart to see it here.'
    : scanner.scope === 'watchlist' ? 'Add a pair to your Watchlist from its chart.' : 'Waiting for matching pairs.'
  return <section className="phone-list" aria-label={scanner.title} {...gestures}>
    <div className="phone-grid phone-head">
      {['Token', ...scanner.metrics].map(label => {
        const column = columns.find(item => item.label === label)
        return onSort && column ? <ColumnSortButton key={label} column={column} sort={sort} onSort={onSort} />
          : <span key={label}>{label}</span>
      })}
      <span>Chart</span>
    </div>
    <div className="phone-scroll" ref={list} onScroll={event => {
      const offset = Math.max(0, event.currentTarget.scrollTop)
      scroll.current[scanner.scope] = offset
      setTop(offset)
    }}>
      {!rows.length && <p className="phone-empty">{empty}</p>}
      <div style={{ height: rows.length * rowHeight, paddingTop: first * rowHeight }}>
        {rows.slice(first, first + 36).map(pair => {
          const key = pairKey(pair)
          const token = symbol(pair)
          const address = contractFor(pair)
          const state = pair.preview ? 'current' : quoteState(pair, now, staleAfter)
          const age = shortAge(pair, now)
          const note = pair.intake_pending ? 'Pending' : state === 'current' ? age
            : state === 'unavailable' ? 'No quote' : state === 'waiting' ? 'Waiting' : 'Stale'
          return <div className="phone-grid phone-row" key={key} style={{ height: rowHeight }}
            data-stale={state !== 'current' || undefined}>
            <button className="phone-token" aria-label={address ? 'Copy contract address for ' + token : token + ' · No contract address'}
              disabled={!address} onClick={() => onCopy(pair)}>
              <strong>{copied === key ? 'Copied' : token}</strong><small>{note}</small>
            </button>
            {scanner.metrics.map(label => {
              const value = metric(pair, label)
              const tone = value.startsWith('+') ? 'up' : value.startsWith('-') ? 'down' : ''
              return <span key={label} className={tone} aria-label={label + ' ' + value}>{value}</span>
            })}
            <button aria-label={'Chart and actions for ' + token} className="phone-chart"
              disabled={pair.intake_pending || !pair.pair_address} onClick={() => onChart(pair)}>
              <Icon name="analysis" size={20} />
            </button>
          </div>
        })}
      </div>
    </div>
  </section>
}

function PairSheet({ pair, api, preview, qualified, watchlist, pending, onPin, onPreviewWatch, close, offline }) {
  const triage = useTriage()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const target = pinTarget(pair, qualified)
  const watched = watchlist.some(row => pairKey(row) === pairKey(pair))
  async function save(action) {
    if (busy || pending) return
    setBusy(true)
    setError('')
    try {
      let saved
      if (action === 'pin') saved = await onPin(target)
      else if (preview) { onPreviewWatch(pair); saved = true }
      else saved = await triage.watch(pair)
      if (saved) close()
      else setError('Could not confirm the change. Check the list before retrying.')
    } finally { setBusy(false) }
  }
  const disabled = busy || !!pending || offline
  return <Dialog className="phone-sheet" title={symbol(pair) + ' · 5M'} onClose={close}>
    <InlineChart api={api} preview={preview} pair={pair} />
    <dl>{['Mcap', 'Liq.', '5M Vol', '5M %'].map(label => <div key={label}>
      <dt>{label}</dt><dd>{metric(pair, label)}</dd></div>)}</dl>
    <div className="phone-actions">
      {target && <button disabled={disabled} onClick={() => save('pin')}>
        <Icon name="star" />{target.pinned_at ? 'Unpin' : 'Pin'}</button>}
      <button disabled={disabled || watched || !pair.id || pair.identity_verified === 0} onClick={() => save('watch')}>
        <Icon name="watchlist" />{watched ? 'On Watchlist' : 'Add to Watchlist'}</button>
    </div>
    <a className="phone-link" href={externalChart(pair)} target="_blank" rel="noreferrer">
      Open DEX Screener <Icon name="external" /></a>
    {error && <p role="alert">{error}</p>}
  </Dialog>
}

export default function MobileDiscovery(props) {
  const { qualified, trending, watchlist, hiddenRows, chains, feed, offline, refreshedAt, preview } = props
  const now = useNow()
  const { hidden } = useTriage()
  const [{ page, direction }, navigate] = useState({ page: 0, direction: 0 })
  const [panel, setPanel] = useState(null)
  const [sorts, setSorts] = useState({})
  const [queries, setQueries] = useState({})
  const [paused, setPaused] = useState({})
  const [copied, setCopied] = useState(null)
  const scroll = useRef({})
  const copyTimer = useRef(null)
  const scanner = scanners[page]
  const { scope, title } = scanner
  const query = queries[scope] || ''
  const frozen = paused[scope]
  const disconnected = offline || (!preview && now - refreshedAt > 15000)
  const state = disconnected ? 'OFFLINE' : feed.label.replace(/^SCANNER /, '').replace('PREVIEW DATA', 'PREVIEW')
  const signal = scope === 'above' || scope === 'surging'
  const sampleTime = signal ? now : refreshedAt
  const rows = useMemo(() => frozen?.rows || listRows(scope, {
    qualified, trending, watchlist, hidden, hiddenRows, now: sampleTime, offline: disconnected,
  }), [scope, qualified, trending, watchlist, hidden, hiddenRows, sampleTime, disconnected, frozen])
  const customSort = sorts[scope]
  const defaults = defaultSort(scope)
  const staleAfter = scope === 'trending' ? props.trendingStale : props.staleAfter
  const visible = useMemo(() => customSort
    ? selectScreener(rows, { scope, query, sort: customSort, now: frozen?.now ?? sampleTime, staleAfterSeconds: staleAfter, pageSize: null }).visiblePairs
    : filterRows(rows, query), [rows, query, customSort, scope, frozen, sampleTime, staleAfter])
  function changeSort(key) {
    const next = key && nextSort(customSort || defaults, key)
    const reset = !next || (next.key === defaults.key && next.direction === defaults.direction)
    scroll.current[scope] = 0
    setSorts(current => ({ ...current, [scope]: reset ? null : next }))
  }
  const close = () => setPanel(null)
  const move = delta => navigate(current => ({ page: nextPage(current.page, delta), direction: delta }))
  useEffect(() => () => clearTimeout(copyTimer.current), [])
  async function copy(pair) {
    const address = contractFor(pair)
    if (!address) return
    try {
      await props.copyContract(address)
      clearTimeout(copyTimer.current)
      setCopied(pairKey(pair))
      copyTimer.current = setTimeout(() => setCopied(null), 1300)
    } catch { setPanel({ address }) }
  }
  function search(value) {
    scroll.current[scope] = 0
    setQueries(current => ({ ...current, [scope]: value }))
  }
  function pause() {
    setPaused(current => ({ ...current, [scope]: frozen ? null : { rows, now } }))
    close()
  }

  return <main className="phone-discovery" style={{ '--page-offset': (direction * 30) + 'px' }}>
    <header className="phone-top">
      <button className="phone-jump" onClick={() => setPanel('lists')}>Discovery <Icon name="chevron" /></button>
      <span className="phone-chain">{chains.length === 1 ? chains[0] : chains.length + ' chains'}</span>
      <button className="phone-feed" data-live={state === 'LIVE'} onClick={() => setPanel('tools')}>{state}</button>
      <button aria-label="Search and settings" onClick={() => setPanel('tools')}><Icon name="filters" size={20} /></button>
    </header>
    <nav className="phone-nav" aria-label="Scanners">
      <button aria-label="Previous scanner" onClick={() => move(-1)}><Icon name="collapse" size={23} /></button>
      <ScreenerTitle key={scope} phone scope={scope} title={title} health={props.health} onNavigate={() => setPanel('lists')}>
        <span className="phone-dots" aria-hidden="true">{scanners.map((item, i) =>
          <i key={item.scope} data-active={page === i} />)}</span>
      </ScreenerTitle>
      <button aria-label="Next scanner" onClick={() => move(1)}><Icon name="expand" size={23} /></button>
    </nav>
    {(query || frozen || customSort) && <div className="phone-filters">
      {customSort && <button onClick={() => changeSort(null)}>Reset sort</button>}
      {query && <button onClick={() => search('')}>Clear “{query}” ×</button>}
      {frozen && <button onClick={pause}>Paused · Resume</button>}
    </div>}
    <PhoneList key={`${scope}/${query}/${customSort?.key}/${customSort?.direction}`} scanner={scanner} scroll={scroll} rows={visible}
      sort={customSort || defaults} onSort={signal || scope === 'unpinned' || scope === 'trending' ? changeSort : null}
      now={frozen?.now ?? now} staleAfter={staleAfter}
      loading={props.loading} offline={disconnected} query={query} copied={copied}
      onCopy={copy} onChart={pair => setPanel({ pair })} onMove={move} />
    <span className="phone-feedback" role="status">{copied && 'Contract address copied'}</span>
    {panel === 'lists' && <Dialog className="phone-sheet" title="Discovery" onClose={close}>
      {scanners.map((item, i) => <button className="phone-option" key={item.scope}
        aria-current={page === i ? 'page' : undefined} onClick={() => { navigate({ page: i, direction: 0 }); close() }}>
        {item.title}{i === page && <Icon name="check" />}</button>)}
    </Dialog>}
    {panel === 'tools' && <Dialog className="phone-sheet" title="Search and settings" onClose={close}>
      <form onSubmit={event => { event.preventDefault(); close() }}>
        <label>Search {title}<input type="search" placeholder="Token, name or address" value={query}
          onChange={event => search(event.target.value)} /></label>
        <button type="submit">Show {visible.length} {visible.length === 1 ? 'pair' : 'pairs'}</button>
      </form>
      <button className="phone-option" onClick={pause}>{frozen ? 'Resume' : 'Pause'} this list</button>
      <button className="phone-option" aria-pressed={props.sound} onClick={props.onSound}>
        Sound {props.sound ? 'on' : 'off'} <Icon name={props.sound ? 'sound' : 'mute'} /></button>
      <p>Chain changes apply to all devices.</p>
      <ChainSelector chains={chains} options={props.chainOptions} pending={props.chainsPending}
        error={props.chainError} disabled={disconnected || props.loading} onChange={props.onChains} />
      <p>{disconnected ? 'Connection lost. Retrying automatically.' : feed.detail}</p>
    </Dialog>}
    {panel?.pair && <PairSheet {...props} offline={disconnected} pair={panel.pair} close={close} />}
    {panel?.address && <Dialog className="phone-sheet" title="Copy manually" onClose={close}>
      <p>Automatic copy failed. Select the contract address to copy it.</p>
      <textarea readOnly value={panel.address} aria-label="Contract address" onFocus={e => e.target.select()} />
    </Dialog>}
  </main>
}
