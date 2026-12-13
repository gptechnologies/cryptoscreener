import React, { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { auditPercent, auditUsd } from '../screener.js'

const indicators = [
  { key: 'withdrawable', label: 'Liquidity Withdrawable', path: 'M12 2.5C9 6.6 4.5 10 4.5 14.8a7.5 7.5 0 0 0 15 0C19.5 10 15 6.6 12 2.5Z M8 15.3a4 4 0 0 0 6.1 3.4' },
  { key: 'creator', label: 'Creator-Controlled Withdrawable', path: 'M16 6.5a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z M3.5 21v-1.5a8.5 8.5 0 0 1 17 0V21Z' },
  { key: 'largest_owner', label: 'Largest Withdrawable LP Owner', path: 'm12 3-9 5 9 5 9-5-9-5Z M3 12l9 5 9-5 M3 16l9 5 9-5' },
  { key: 'next_unlock', label: 'Next Liquidity Unlock', path: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z M12 6.5V12l3.5 2.5' },
]

const statusText = {
  pending: 'Audit pending',
  auditing: 'Audit in progress',
  unknown: 'Audit incomplete or unverified',
  unsupported: 'Unsupported Solana program',
  error: 'Audit unavailable',
}
const unverifiedText = {
  withdrawable: 'Withdrawal exposure unverified',
  creator: 'Creator control unverified',
  largest_owner: 'Largest owner unverified',
  next_unlock: 'Unlock schedule unverified',
}
const exposureText = { green: 'Low exposure', yellow: 'Moderate exposure', red: 'High exposure' }

function formatSol(raw) {
  const value = Number(raw) / 1e9
  return `${value.toLocaleString(undefined, { maximumSignificantDigits: 5 })} SOL`
}

function metricText(key, metric, status) {
  if (!metric) return statusText[status] || (status === 'complete' ? unverifiedText[key] : 'No audit snapshot')
  if (key === 'next_unlock') {
    if (metric.kind === 'none') return 'No scheduled unlock'
    const unit = metric.hours >= 24 ? 'day' : 'hour'
    const duration = unit === 'day' ? metric.hours / 24 : metric.hours
    const formatted = new Intl.NumberFormat(undefined, { style: 'unit', unit, unitDisplay: 'long', maximumFractionDigits: 1 }).format(duration)
    const pct = metric.pct == null ? '' : `${auditPercent(metric.pct)} · `
    return `${pct}${formatted} from audit`
  }
  if (key === 'largest_owner') {
    return metric.pct === 0 ? 'No withdrawable LP'
      : `${auditPercent(metric.pct)} of withdrawable LP · ${auditPercent(metric.pool_pct)} of pool reserves`
  }
  const sol = metric.sol_raw == null ? '' : ` · ${formatSol(metric.sol_raw)}`
  const usd = metric.usd == null ? '' : ` · ${auditUsd(metric.usd)}`
  return `${auditPercent(metric.pct)} of pool reserves${usd}${sol}${key === 'creator' ? ' · direct pool creator holdings' : ''}`
}

export default React.memo(function LiquidityAuditIndicators({ metrics, status }) {
  const [active, setActive] = useState(null)
  const tooltip = useRef(null)

  useLayoutEffect(() => {
    if (!active) return undefined
    const anchor = active.anchor.getBoundingClientRect()
    const box = tooltip.current.getBoundingClientRect()
    const left = Math.max(8, Math.min(anchor.left + (anchor.width - box.width) / 2, window.innerWidth - box.width - 8))
    const top = anchor.top >= box.height + 15 ? anchor.top - box.height - 8 : anchor.bottom + 8
    Object.assign(tooltip.current.style, { left: `${left}px`, top: `${top}px` })
    const dismiss = () => setActive(null)
    window.addEventListener('scroll', dismiss, true)
    window.addEventListener('resize', dismiss)
    return () => {
      window.removeEventListener('scroll', dismiss, true)
      window.removeEventListener('resize', dismiss)
    }
  }, [active, metrics, status])

  return <span className="liquidity-indicators" role="group" aria-label="Liquidity audit indicators">
    {indicators.map(({ key, label, path }) => {
      const metric = metrics?.[key]
      const color = metric?.color || 'grey'
      const value = metricText(key, metric, status)
      const exposure = exposureText[color]
      const open = active?.key === key
      const show = event => {
        if (!open) setActive({ key, anchor: event.currentTarget })
      }
      const hide = () => setActive(current => current?.key === key ? null : current)
      return <React.Fragment key={key}>
        <button type="button" className="liquidity-indicator" data-color={color}
          aria-label={`${label} · ${value}${exposure ? ` · ${exposure} at audit` : ''}`}
          onPointerEnter={show} onPointerLeave={hide} onFocus={show} onBlur={hide} onClick={show}
          onKeyDown={event => { if (event.key === 'Escape') hide() }}>
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor"
            strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={path} /></svg>
        </button>
        {open && createPortal(<span ref={tooltip} className="liquidity-indicator-tooltip" data-color={color} aria-hidden="true">
          <strong>{label}</strong>
          <span>{value}</span>
          {exposure && <small>{exposure} at audit</small>}
        </span>, document.body)}
      </React.Fragment>
    })}
  </span>
})
