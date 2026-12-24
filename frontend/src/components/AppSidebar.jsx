import { chartTarget } from './HoverChart.jsx'
import React, { useRef, useState } from 'react'
import Icon from './Icon.jsx'
import { Button, Card } from './ui.jsx'
import { RowActionsMenu } from './RowInteraction.jsx'
import { useNow } from '../renderHooks.js'
import { quoteState } from '../screener.js'
import { compact } from '../formatting.js'
import { selectWatchRows } from '../signals.js'

export const PAGE_TITLES = {
  workspace: 'Workspace', volume: 'Volume Screener', watchlist: 'Tracked Pools',
  examples: 'Trade Examples', discovery: 'Discovery History', plan: 'Trading Plan',
  analysis: 'Analysis', trades: 'Trade History / Data',
}

const sections = [
  { name: 'Discovery', pages: ['workspace', 'volume'] },
  { name: 'Review', pages: ['examples', 'discovery', 'watchlist'] },
]

export function TopNavigation({ view, onNavigate }) {
  const [open, setOpen] = useState(null)
  return <nav className="top-navigation" aria-label="Main navigation">
    {sections.map(({ name, pages }) => <div key={name} className="sidebar-section"
      onMouseEnter={() => setOpen(name)} onMouseLeave={() => setOpen(null)}
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(null) }}
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.currentTarget.querySelector('button').focus()
          setOpen(null)
        }
      }}>
      <Button type="button" size="sm" className="sidebar-section-trigger" aria-expanded={open === name}
        onClick={() => setOpen(name)}
        onKeyDown={e => { if (e.key === 'ArrowDown') { e.preventDefault(); setOpen(name) } }}>
        {name}<Icon name={open === name ? 'ascending' : 'chevron'} size={13} />
      </Button>
      {open === name && <div className="sidebar-links" data-flyout>
        {pages.map(page => <a key={page} href={`#${page}`} aria-current={view === page ? 'page' : undefined}
          onClick={event => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            event.preventDefault()
            setOpen(null)
            onNavigate(page)
          }}><Icon name={page} />{PAGE_TITLES[page]}</a>)}
      </div>}
    </div>)}
  </nav>
}

export function shortAge(pair, now) {
  const at = pair.pair_created_at || pair.first_seen_at
  if (!at) return '—'
  const minutes = Math.max(0, (now - at) / 60000)
  if (minutes < 1) return Math.floor(minutes * 60) + 's'
  if (minutes < 60) return Math.floor(minutes) + 'm'
  if (minutes < 1440) return Math.floor(minutes / 60) + 'h ' + Math.floor(minutes % 60) + 'm'
  return Math.floor(minutes / 1440) + 'd'
}

export const amount = value => value == null ? '—' : '$' + compact(value)

function WatchRows({ rows, onClear, pendingAction, staleAfterSeconds, loading }) {
  const now = useNow()
  const anchor = useRef(null)
  const [selection, setSelection] = useState([])
  const ids = rows.map(row => row.id)
  const selected = selection.filter(id => ids.includes(id))
  const remove = async values => {
    if (pendingAction || !values.length) return
    if (!window.confirm(`Remove ${values.length === 1 ? rows.find(p => p.id === values[0]).symbol : values.length + ' pairs'} from the Watchlist? Screener rows are kept.`)) return
    if (await onClear('watchlist', values)) setSelection([])
  }
  function choose(event, id) {
    event.currentTarget.focus({ preventScroll: true })
    setSelection(selectWatchRows(ids, selected, anchor.current, id, event.shiftKey, event.metaKey || event.ctrlKey))
    if (!event.shiftKey || !ids.includes(anchor.current)) anchor.current = id
  }
  return <>
    <div className="rail-heading">
      <h2>Watchlist</h2><span>{rows.length}</span>
      {!!selected.length && <Button size="sm" variant="ghost" disabled={!!pendingAction}
        onClick={() => remove(selected)}>Remove ({selected.length})</Button>}
    </div>
    <div className="rail-scroll" onKeyDown={event => {
      if (event.defaultPrevented || event.target.closest('[role="menu"]')) return
      if (event.key === 'Escape') setSelection([])
      if (['Delete', 'Backspace'].includes(event.key) && selected.length) {
        event.preventDefault()
        if (!event.repeat) remove(selected)
      }
    }}>
      <table className="compact-pools" aria-label="Watchlist">
        <thead><tr><th>Token</th><th>Age</th><th>24H Vol</th><th>Liq.</th></tr></thead>
        <tbody>{rows.map(pair => {
          const active = selected.includes(pair.id)
          const targets = active ? selected : [pair.id]
          const stale = !pair.preview && quoteState(pair, now, staleAfterSeconds) !== 'current'
          return <tr key={pair.id} tabIndex={0} className="screener-summary-row" aria-selected={active}
            title={[pair.symbol, pair.pair_address, stale && 'Quote out of date', 'Shift-click to select a range'].filter(Boolean).join(' · ')}
            onClick={event => { if (!event.target.closest('button, [role="menu"]')) choose(event, pair.id) }}
            onContextMenu={() => { if (!active) { anchor.current = pair.id; setSelection([pair.id]) } }}
            onKeyDown={event => {
              if (event.target === event.currentTarget && ['Enter', ' '].includes(event.key)) {
                event.preventDefault()
                choose(event, pair.id)
              }
            }}>
            <td {...chartTarget(pair)} title=""><strong>{pair.symbol}</strong><RowActionsMenu pair={pair} id={pair.id} token={pair.symbol}
              scope="rail" disabled={!!pendingAction} onRemove={() => remove(targets)}
              removeLabel={targets.length > 1 ? `Remove ${targets.length} selected` : 'Remove from Watchlist'} /></td>
            <td>{shortAge(pair, now)}</td>
            <td className={stale ? 'quote-aged' : ''}>{amount(pair.volume_h24)}</td>
            <td className={stale ? 'quote-aged' : ''}>{amount(pair.liquidity_usd)}</td>
          </tr>
        })}</tbody>
      </table>
      {!rows.length && <p className="rail-empty">{loading ? 'Loading pairs…' : 'Right-click a screener row and choose Add to Watchlist.'}</p>}
    </div>
  </>
}

export default function AppSidebar({ collapsed, onToggle, children, ...props }) {
  return <Card as="aside" className="app-sidebar" data-collapsed={collapsed || undefined}>
    <div className="sidebar-header">
      {!collapsed && <div className="brand"><Icon name="brand" size={20} /><span>ChainIdeas</span></div>}
      <Button variant="ghost" size="icon" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        onClick={onToggle}><Icon name={collapsed ? 'expand' : 'collapse'} size={15} /></Button>
    </div>
    {!collapsed && <><WatchRows {...props} /><div className="rail-controls">{children}</div></>}
  </Card>
}
