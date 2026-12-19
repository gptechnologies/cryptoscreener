import React, { useEffect, useState } from 'react'
import { dateBoundary, displayValue, formatTimestamp, outcomeClass, tradingRequest } from '../trading.js'
import { Button, Card, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui.jsx'

const DEFAULTS = { from: '', to: '', account: '', currency: '', strategy: '', basis: 'gross' }

function RealizedChart({ curve, currency, basis }) {
  const [active, setActive] = useState(null)
  let lo = 0
  let hi = 0
  const points = curve.map(point => {
    const total = Number(point.total)
    lo = Math.min(lo, total)
    hi = Math.max(hi, total)
    return { ...point, total, timestamp: Date.parse(point.time) }
  })
  const width = 850, height = 236, left = 76, right = 825, top = 17, bottom = 204
  const first = points[0].timestamp, last = points.at(-1).timestamp
  const start = first - Math.max(1000, (last - first) * .05)
  const x = timestamp => left + (timestamp - start) / (last - start) * (right - left)
  const y = value => lo === hi ? (top + bottom) / 2 : bottom - (value - lo) / (hi - lo) * (bottom - top)
  const path = `M${left} ${y(0)} ` + points.map(point => `H${x(point.timestamp)} V${y(point.total)}`).join(' ')
  const selected = points[active ?? points.length - 1] ?? points.at(-1)

  function inspect(event) {
    const svg = event.currentTarget
    const matrix = svg.getScreenCTM()
    if (!matrix) return
    const location = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse())
    const target = start + ((location.x - left) / (right - left)) * (last - start)
    let lower = 0
    let upper = points.length - 1
    while (lower < upper) {
      const middle = Math.floor((lower + upper) / 2)
      if (points[middle].timestamp < target) lower = middle + 1
      else upper = middle
    }
    if (lower > 0 && Math.abs(points[lower - 1].timestamp - target) < Math.abs(points[lower].timestamp - target)) lower -= 1
    setActive(lower)
  }

  function inspectByKey(event) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    event.preventDefault()
    const step = event.key === 'ArrowLeft' ? -1 : 1
    setActive(previous => Math.max(0, Math.min(points.length - 1, (previous ?? points.length - 1) + step)))
  }

  return <figure className="pnl-figure">
    <figcaption>
      <strong>Cumulative realized {basis} P&amp;L · {currency}</strong>
      <span className="pnl-readout">{formatTimestamp(selected.time)}
        <b className={outcomeClass(selected.total)}>{displayValue(selected.total, ` ${currency}`, true, true)}</b>
      </span>
    </figcaption>
    <svg viewBox={`0 0 ${width} ${height}`} role="img" tabIndex={0}
      aria-label={`Cumulative ${basis} P&L. Use the arrow keys to inspect trades. Selected ${formatTimestamp(selected.time)}, ${selected.total} ${currency}.`}
      onPointerMove={inspect} onPointerLeave={() => setActive(null)}
      onKeyDown={inspectByKey} onBlur={() => setActive(null)}>
      {[...new Set([hi, 0, lo])].map(value => <g key={value}>
        <line x1={left} x2={right} y1={y(value)} y2={y(value)} className="pnl-gridline" />
        <text x={left - 8} y={y(value) + 4} textAnchor="end">{displayValue(value)}</text>
      </g>)}
      <path d={path} className="pnl-series" />
      {active !== null && <line x1={x(selected.timestamp)} x2={x(selected.timestamp)} y1={top} y2={bottom} className="pnl-cursor" />}
      <circle cx={x(selected.timestamp)} cy={y(selected.total)} r="4.5" />
      <text x={left} y={height - 7}>{new Date(first).toLocaleDateString()}</text>
      {first !== last && <text x={right} y={height - 7} textAnchor="end">{new Date(last).toLocaleDateString()}</text>}
    </svg>
  </figure>
}

export default function TradeAnalysis({ api, preview, onOpenTrades }) {
  const [filters, setFilters] = useState(DEFAULTS)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(!preview)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    if (preview) return
    const abort = new AbortController()
    const { from, to, ...fields } = filters
    const params = new URLSearchParams({ ...fields, start: dateBoundary(from), end: dateBoundary(to, true) })
    setBusy(true)
    setError('')
    tradingRequest(api, `trade-analysis?${params}`, { signal: abort.signal }).then(data => {
      if (!abort.signal.aborted) setResult(data)
    }).catch(err => { if (!abort.signal.aborted) setError(err.message) })
      .finally(() => { if (!abort.signal.aborted) setBusy(false) })
    return () => abort.abort()
  }, [api, filters, preview, reload])

  function change(key, value) { setFilters(previous => ({ ...previous, [key]: value })) }
  if (preview) return <Card className="trading-panel"><p className="trade-muted">Open the live app to view trade performance.</p></Card>
  const summary = result?.metrics
  const currency = result?.currency
  const unit = currency ? ` ${currency}` : ''

  return <Card as="section" className="trading-panel analysis-panel" aria-busy={busy}>
    <div className="trading-toolbar trading-filters">
      <label className="trade-field">From<input type="date" value={filters.from} onChange={event => change('from', event.target.value)} /></label>
      <label className="trade-field">To<input type="date" value={filters.to} onChange={event => change('to', event.target.value)} /></label>
      {[['account', 'Account', result?.accounts], ['currency', 'Currency', result?.currencies], ['strategy', 'Strategy', result?.strategies]]
        .map(([key, label, options]) => <label className="trade-field" key={key}>{label}
          <select value={key === 'currency' ? filters.currency || currency || '' : filters[key]}
            onChange={event => change(key, event.target.value)}>
            {(key !== 'currency' || !options?.length) && <option value="">{key === 'currency' ? '—' : 'All'}</option>}
            {options?.map(option => <option key={option}>{option}</option>)}
          </select>
        </label>)}
      <label className="trade-field">P&L basis<select value={result?.basis ?? 'gross'} disabled={busy || !result?.net_available}
        onChange={event => change('basis', event.target.value)}>
        <option value="gross">Gross</option><option value="net">Net</option>
      </select></label>
      <Button variant="stone" size="sm" disabled={busy || Boolean(error)} onClick={() => onOpenTrades({
        from: filters.from, to: filters.to, account: filters.account, currency, strategy: filters.strategy, status: 'closed',
      })}>View trades</Button>
    </div>
    {error && <><p className="trade-error" role="alert">{error}</p><Button variant="stone" size="sm" onClick={() => setReload(value => value + 1)}>Retry</Button></>}
    {busy && <p role="status">Calculating performance…</p>}
    {!error && !busy && summary && <>
      {!summary.closed && <p className="trade-muted">No closed trades match these filters.</p>}
      {summary.closed > 0 && !result.net_available && <p className="trade-muted">Net P&L is available once costs are recorded for all matching trades.</p>}
      <dl className="analytics-metrics">{[
        ['Closed trades', summary.closed],
        [`Total ${result.basis} P&L`, displayValue(summary.total, unit, true, true), outcomeClass(summary.total)],
        ['Win rate', displayValue(summary.win_rate, '%', false, true)],
        ['Expectancy', displayValue(summary.expectancy, unit, true, true), outcomeClass(summary.expectancy)],
        ['Average R', displayValue(summary.average_r, 'R', true, true), outcomeClass(summary.average_r), `${summary.risk_count} of ${summary.closed} with initial risk`],
        ['Profit factor', displayValue(summary.profit_factor, '', false, true)],
        ['Average win', displayValue(summary.average_win, unit, true, true), 'up'],
        ['Average loss', displayValue(summary.average_loss, unit, false, true), 'down'],
      ].map(([label, value, appearance, coverage]) => <div key={label}>
        <dt>{label}</dt><dd className={appearance}>{value}</dd>{coverage && <small>{coverage}</small>}
      </div>)}</dl>
      {result.curve.length > 0 && <RealizedChart curve={result.curve} currency={currency} basis={result.basis} />}
      <section className="analytics-outcomes">
        <h2>Outcomes</h2>
        <div className="trading-toolbar"><span className="up">{summary.wins} wins</span>
          <span className="down">{summary.losses} losses</span><span>{summary.breakeven} breakeven</span></div>
      </section>
      <section>
        <h2>Results by setup</h2>
        {result.setups.length ? <div className="trading-scroll"><Table>
          <TableHeader><TableRow>{['Setup', 'Trades', 'P&L', 'Win rate', 'Average R', 'Risk coverage'].map(label =>
            <TableHead key={label} scope="col">{label}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{result.setups.map(setup => <TableRow key={setup.strategy}>
            <TableCell>{setup.strategy}</TableCell><TableCell>{setup.closed}</TableCell>
            <TableCell className={outcomeClass(setup.total)}>{displayValue(setup.total, unit, true, true)}</TableCell>
            <TableCell>{displayValue(setup.win_rate, '%', false, true)}</TableCell>
            <TableCell>{displayValue(setup.average_r, 'R', true, true)}</TableCell>
            <TableCell>{setup.risk_count} of {setup.closed}</TableCell>
          </TableRow>)}</TableBody>
        </Table></div> : <p className="trade-muted">No matching trades have a setup or strategy tag.</p>}
      </section>
    </>}
  </Card>
}
