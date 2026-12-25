import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useStableCallback } from '../renderHooks.js'
import { dateTime } from '../formatting.js'
import { matchingAlert, pairKey } from '../triage.js'
import { selectScreener, columnsForScreener, defaultSort, nextSort, readPanelSort, belongsToPanel } from '../screener.js'
import { useTriage } from './DiscoveryTools.jsx'
import { useRowSelection, SelectPageCheckbox, ClearSelectedButton, CLEAR_SCOPE_NAMES } from './RowInteraction.jsx'
import { Button, Card, Table, TableBody, TableCaption, TableHead, TableHeader, TableRow } from './ui.jsx'
import Icon from './Icon.jsx'
import ScreenerTitle from './ScreenerTitle.jsx'

export function ColumnSortButton({ column, sort, onSort }) {
  return <button type="button" className="sort-button" title={column.title}
    data-direction={sort.key === column.key ? sort.direction : undefined} onClick={() => onSort(column.key)} aria-label={`Sort by ${column.label}`}>
    <span>{column.label}</span><span className="sort-arrow"><Icon size={10}
      name={sort.key === column.key ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'sort'} /></span>
  </button>
}

export function initialPanelState(scope) {
  let sort = defaultSort(scope)
  try { sort = readPanelSort(localStorage, scope) } catch {}
  return { query: '', page: 1, sort }
}

export function focusFirstPair(event) {
  if (event.target !== event.currentTarget || !['ArrowDown', 'ArrowUp'].includes(event.key)) return
  const rows = event.currentTarget.querySelectorAll('[data-keyboard-row]')
  if (!rows.length) return
  event.preventDefault()
  rows[event.key === 'ArrowUp' ? rows.length - 1 : 0].focus()
}

const ScreenerTable = React.memo(function ScreenerTable({ Row, scope, health, coverage, empty, dismissed, hidden, compact, ageInToken, pairs, sortAt, state, onStateChange, expanded, onExpand, loading, pendingAction, onClear, onDelete, onPin, onAddExample, staleAfterSeconds, selectionKey, moveHandle }) {
  const titleId = useId()
  const { query, sort } = state
  const triage = useTriage()
  const [paused, setPaused] = useState(null)
  const [held, setHeld] = useState(null)
  const pointer = useRef(false)
  const focused = useRef(false)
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
  const signal = scope === 'above' || scope === 'surging'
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
    if (dismissed?.has(pair.id) || (signal && byId && !byId.has(pair.id))) return false
    const entry = hiddenPairs[pairKey(pair)]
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
    updateControls({ sort: nextSort(sort, key) })
  }
  const sortByAge = useStableCallback(() => changeSort('pair_age'))
  const nextAgeOrder = sort.key === 'pair_age' && sort.direction === 'asc' ? 'oldest' : 'newest'
  return <Card className={`table-panel qualified-panel${signal ? ' signal-panel' : ''}`} as="section" ref={panel} hidden={hidden} data-screener={scope} aria-labelledby={titleId} onBlur={event => {
    if (event.relatedTarget?.closest('.row-action-menu') || panel.current?.contains(event.relatedTarget)) return
    focused.current = false
    release()
  }}>
    <div className="table-title-strip table-title-strip--actions">
      <div className="screener-heading">
        {moveHandle}
        <ScreenerTitle id={titleId} title={title} scope={scope} health={health} coverage={coverage} />
        {signal && <span className="table-row-count" title={coverage || "Matching pairs"}>{total}</span>}
      </div>
      <div className="screener-search">
        <input type="search" aria-label={`Search ${title}`} value={query}
          onChange={event => updateControls({ query: event.target.value })} placeholder={compact ? 'Search' : 'Token, name or address'} title="Search token, name or address" />
        {query && <button type="button" className="search-clear" aria-label={`Clear ${title} search`} onClick={() => updateControls({ query: '' })}>×</button>}
      </div>
      <div className="screener-heading-actions">
        <Button variant="stone" size="sm" aria-pressed={Boolean(pausedHere)} onClick={togglePause}>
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
            {!signal && <span>Time</span>}
          </div>
        </TableHead>
        {columns.map(column => <TableHead scope="col" key={column.key} className={column.className || 'screener-metric'} aria-sort={sort.key === column.key ? (sort.direction === 'asc' ? 'ascending' : 'descending') : undefined}>
          <ColumnSortButton column={column} sort={sort} onSort={changeSort} />
        </TableHead>)}
      </TableRow></TableHeader>
      <TableBody>{visiblePairs.map(pair => <Row key={pair.id} pair={pair}
        scope={scope} title={title} compact={compact} ageInToken={ageInToken} watchlist={watchlist}
        selected={selection.selected.has(pair.id)} isExpanded={expanded?.has(pair.id)}
        onSelect={selection.toggle} onExpand={onExpand} onDelete={onDelete} onPin={onPin} onAddExample={onAddExample}
        pendingAction={Boolean(pendingAction || (!pair.intake_pending && !available.has(pair.id)))}
        pausedAt={pausedHere ? paused.time : null}
        highlighted={Boolean(!watchlist && triage?.rules.some(rule => rule.highlight && matchingAlert(rule, pair, sortAt, staleAfterSeconds)))}
        staleAfterSeconds={staleAfterSeconds}
        nextAgeOrder={nextAgeOrder} ageSorted={sort.key === 'pair_age'} ageDirection={sort.direction}
        onAgeSort={sortByAge} columnCount={columns.length + 1} />)}</TableBody>
    </Table>
    {!total && <div className="table-empty">
      {query.trim() ? 'No matching pools.' : empty || (loading ? 'Loading saved pools…'
        : watchlist ? 'Waiting for a pair to reach $1M in 24h volume.'
        : scope === 'trending' ? 'Waiting for trending pairs under 24 hours old with over $100K in 24h volume.'
        : scope === 'unpinned' && pairs.length ? 'All saved pools are pinned.'
        : 'Waiting for pools to meet the scanner filters.')}
      {query.trim() && <Button variant="stone" size="sm" onClick={() => updateControls({ query: '' })}>Clear search</Button>}
    </div>}
    </div>
  </Card>
})

export default ScreenerTable
