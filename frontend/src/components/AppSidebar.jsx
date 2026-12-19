import React, { useState } from 'react'
import Icon from './Icon.jsx'
import { Button, Card } from './ui.jsx'

export const PAGE_TITLES = {
  workspace: 'Workspace', volume: 'Volume Screener', watchlist: 'Watchlist',
  examples: 'Trade Examples', discovery: 'Discovery History', plan: 'Trading Plan',
  analysis: 'Analysis', trades: 'Trade History / Data',
}

const sections = [
  { name: 'Discovery', icon: 'workspace', pages: ['workspace', 'volume', 'watchlist'] },
  { name: 'Review', icon: 'examples', pages: ['examples', 'discovery'] },
  { name: 'Trading Plan', icon: 'plan', pages: ['plan'] },
  { name: 'Analytics', icon: 'analysis', pages: ['analysis', 'trades'] },
]

export default function AppSidebar({ view, collapsed, onToggle, onNavigate }) {
  const [open, setOpen] = useState(null)
  function pageLink(page, iconOnly = false) {
    return <a key={page} href={`#${page}`} aria-label={iconOnly ? PAGE_TITLES[page] : undefined}
      title={iconOnly ? PAGE_TITLES[page] : undefined}
      aria-current={view === page ? 'page' : undefined}
      onClick={event => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
        event.preventDefault()
        setOpen(null)
        onNavigate(page)
      }}><Icon name={page} />{!iconOnly && <span>{PAGE_TITLES[page]}</span>}</a>
  }
  return <Card as="aside" className="app-sidebar" data-collapsed={collapsed || undefined}>
    <div className="sidebar-header">
      {!collapsed && <div className="brand"><Icon name="brand" size={20} /><span>ChainIdeas</span></div>}
      <Button variant="ghost" size="icon" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        onClick={() => { setOpen(null); onToggle() }}><Icon name={collapsed ? 'expand' : 'collapse'} size={15} /></Button>
    </div>
    <nav aria-label="Main navigation">
      {sections.map(({ name, icon, pages }) => <div key={name} className="sidebar-section"
        onMouseEnter={() => { if (collapsed) setOpen(name) }}
        onMouseLeave={() => { if (collapsed) setOpen(previous => previous === name ? null : previous) }}
        onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(null) }}
        onKeyDown={event => {
          if (event.key === 'Escape' && open === name) {
            event.currentTarget.querySelector('button')?.focus()
            setOpen(null)
          }
        }}>
        {pages.length === 1 ? pageLink(pages[0], collapsed) : <>
          {collapsed ? <button type="button" className="sidebar-section-trigger" aria-label={name} title={name}
            aria-expanded={open === name} data-active={pages.includes(view) || undefined}
            onFocus={() => setOpen(name)} onClick={() => setOpen(name)}><Icon name={icon} size={18} /></button>
            : <h2>{name}</h2>}
          {(!collapsed || open === name) && <div className="sidebar-links" data-flyout={collapsed || undefined}>
            {pages.map(page => pageLink(page))}
          </div>}
        </>}
      </div>)}
    </nav>
  </Card>
}
