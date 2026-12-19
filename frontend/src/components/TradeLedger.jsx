import React, { useEffect, useMemo, useState } from 'react'
import { displayValue, formatTimestamp, localDay, outcomeClass, tradingRequest } from '../trading.js'
import TradeImport from './TradeImport.jsx'
import { Button, Card, Dialog, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui.jsx'

const PAGE_SIZE = 50
const REQUIRED = ['pair', 'side', 'quote_currency', 'quantity', 'entry', 'entry_time']
const FIELDS = [
  ['pair', 'Pair'], ['side', 'Side'], ['quote_currency', 'Quote currency'], ['quantity', 'Quantity'],
  ['entry', 'Entry price'], ['entry_time', 'Entry time'], ['exit', 'Exit price'], ['exit_time', 'Exit time'],
  ['tp', 'Take profit'], ['sl', 'Initial stop loss'], ['costs', 'Trading costs'],
  ['trade_ref', 'Trade reference'], ['account', 'Account'], ['strategy', 'Setup / strategy'],
  ['chain', 'Chain'], ['token_mint', 'Token mint'], ['pool_address', 'Pool address'],
  ['plan_revision_id', 'Plan revision ID'], ['example_id', 'Chart example ID'], ['notes', 'Notes'],
]
const COLUMNS = [
  ['pair', 'Pair'], ['side', 'Side'], ['status', 'Status'], ['entry_time', 'Entry time'], ['exit_time', 'Exit time'],
  ['quantity', 'Quantity', true], ['entry', 'Entry', true], ['exit', 'Exit', true], ['gross', 'Gross P&L', true],
  ['net', 'Net P&L', true], ['gross_r', 'Gross R', true],
]

function localInput(iso) {
  if (!iso) return ''
  const time = new Date(iso)
  const clock = [time.getHours(), time.getMinutes(), time.getSeconds()].map(num => String(num).padStart(2, '0')).join(':')
  return `${localDay(iso)}T${clock}`
}

function TradeEditor({ api, trade, onClose, onSave }) {
  const [draft, setDraft] = useState(() => Object.fromEntries(FIELDS.map(([key]) => [key,
    key.endsWith('_time') ? localInput(trade[key]) : trade[key] ?? (key === 'side' ? 'long' : '')])))
  const [busy, setBusy] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [error, setError] = useState('')
  function change(key, value) { setDraft(current => ({ ...current, [key]: value })) }

  async function submit(event) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      const data = { ...draft }
      for (const key of ['entry_time', 'exit_time']) {
        data[key] = !draft[key] ? '' : draft[key] === localInput(trade[key]) ? trade[key] : new Date(draft[key]).toISOString()
      }
      for (const key of ['plan_revision_id', 'example_id']) data[key] = draft[key] ? Number(draft[key]) : null
      await tradingRequest(api, trade.id ? `trades/${trade.id}` : 'trades', {
        method: trade.id ? 'PATCH' : 'POST',
        data: trade.id ? { ...data, version: trade.version } : data,
      })
      onSave('Trade saved.')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  async function remove() {
    setBusy(true)
    setError('')
    try {
      await tradingRequest(api, `trades/${trade.id}?version=${trade.version}`, { method: 'DELETE' })
      onSave('Trade deleted.')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  function field([key, label]) {
    const props = { value: draft[key], onChange: event => change(key, event.target.value), required: REQUIRED.includes(key),
      disabled: busy }
    const datetime = key.endsWith('_time')
    const reference = key.endsWith('_id')
    return <label className="trade-field" key={key}>{label}
      {key === 'side' ? <select {...props}><option value="long">Long</option><option value="short">Short</option></select>
        : key === 'notes' ? <textarea {...props} maxLength={10000} />
          : <input {...props} type={datetime ? 'datetime-local' : reference ? 'number' : 'text'}
            step={datetime ? '1' : reference ? '1' : undefined} min={reference ? '1' : undefined}
            inputMode={['quantity', 'entry', 'exit', 'sl', 'tp', 'costs'].includes(key) ? 'decimal' : undefined}
            placeholder={key === 'costs' ? 'Blank if unknown' : key === 'quote_currency' ? 'USD' : undefined}
            data-dialog-focus={key === 'pair' ? '' : undefined} />}
    </label>
  }

  return <Dialog title={trade.id ? 'Edit trade' : 'Add trade'} className="trading-dialog" onClose={() => { if (!busy) onClose() }}>
    <form onSubmit={submit}>
      <div className="trade-form-grid">{FIELDS.slice(0, 11).map(field)}</div>
      <details className="trading-metadata"><summary>Trade metadata</summary><div className="trade-form-grid">{FIELDS.slice(11).map(field)}</div></details>
      {trade.id && <dl className="trade-derived">{[
        ['Gross P&L', displayValue(trade.gross, ` ${trade.quote_currency}`, true)],
        ['Net P&L', displayValue(trade.net, ` ${trade.quote_currency}`, true)],
        ['Initial risk', displayValue(trade.risk, ` ${trade.quote_currency}`)],
        ['Planned reward', displayValue(trade.reward, ` ${trade.quote_currency}`)],
        ['Planned reward / risk', displayValue(trade.reward_risk)],
        ['Gross R', displayValue(trade.gross_r, 'R', true)],
        ['Net R', displayValue(trade.net_r, 'R', true)],
        ['Holding time', trade.holding_seconds == null ? 'N/A'
          : trade.holding_seconds < 60 ? displayValue(trade.holding_seconds, ' sec') : displayValue(trade.holding_seconds / 60, ' min')],
        ['Source', trade.source === 'csv' ? 'CSV' : 'Manual'],
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
      {error && <p className="trade-error" role="alert">{error}</p>}
      <div className="trading-toolbar">
        <Button variant="stone" type="submit" disabled={busy}>Save trade</Button>
        {trade.id && (confirmDelete ? <>
          <span>Delete this trade?</span>
          <Button variant="stone" size="sm" type="button" onClick={remove} disabled={busy}>Confirm delete</Button>
          <Button variant="stone" size="sm" type="button" onClick={() => setConfirmDelete(false)} disabled={busy}>Cancel delete</Button>
        </> : <Button variant="stone" size="sm" type="button" onClick={() => setConfirmDelete(true)} disabled={busy}>Delete trade</Button>)}
      </div>
    </form>
  </Dialog>
}

const EMPTY_FILTERS = { query: '', status: '', from: '', to: '', account: '', currency: '', strategy: '' }

export default function TradeLedger({ api, preview, initialFilters }) {
  const [trades, setTrades] = useState(null)
  const [filters, setFilters] = useState(() => ({ ...EMPTY_FILTERS, ...initialFilters }))
  const [sort, setSort] = useState({ key: 'entry_time', descending: true })
  const [page, setPage] = useState(1)
  const [editor, setEditor] = useState(null)
  const [importing, setImporting] = useState(false)
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  const [reload, setReload] = useState(0)

  useEffect(() => {
    if (preview) return
    const abort = new AbortController()
    tradingRequest(api, 'trades', { signal: abort.signal }).then(data => setTrades(data.trades))
      .catch(err => { if (!abort.signal.aborted) setError(err.message) })
    return () => abort.abort()
  }, [api, preview, reload])

  const filtered = useMemo(() => {
    const query = filters.query.toLowerCase().trim()
    const numeric = COLUMNS.find(([key]) => key === sort.key)?.[2]
    return (trades ?? []).filter(trade => {
      if (query && ![trade.pair, trade.pool_address, trade.token_mint, trade.trade_ref]
        .some(value => value?.toLowerCase().includes(query))) return false
      const day = localDay(trade.exit_time || trade.entry_time)
      return (!filters.from || day >= filters.from) && (!filters.to || day <= filters.to) &&
        (!filters.status || filters.status === trade.status) && (!filters.account || filters.account === trade.account) &&
        (!filters.currency || filters.currency === trade.quote_currency) && (!filters.strategy || filters.strategy === trade.strategy)
    }).sort((a, b) => {
      const x = a[sort.key], y = b[sort.key]
      if (x == null || y == null) return Number(x == null) - Number(y == null)
      return (numeric ? Number(x) - Number(y) : x.localeCompare(y)) * (sort.descending ? -1 : 1)
    })
  }, [trades, filters, sort])

  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const current = Math.min(page, pages)
  function change(key, value) { setFilters(previous => ({ ...previous, [key]: value })); setPage(1) }
  function refresh(message) {
    setStatus(message)
    setError('')
    setReload(previous => previous + 1)
  }

  if (preview) return <Card className="trading-panel"><p className="trade-muted">Open the live app to record trades.</p></Card>

  return <Card as="section" className="trading-panel ledger-panel">
    <div className="trading-toolbar">
      <Button variant="stone" size="sm" onClick={() => setEditor({})}>+ Add Trade</Button>
      <Button variant="stone" size="sm" onClick={() => setImporting(true)}>Import CSV</Button>
      <a className="dex-link" href={`${api}/api/trades/export.csv`}>Export CSV</a>
    </div>
    <div className="trading-toolbar trading-filters">
      <label className="trade-field">Search pairs<input type="search" placeholder="Name or address" value={filters.query}
        onChange={event => change('query', event.target.value)} /></label>
      <label className="trade-field">From<input type="date" value={filters.from} onChange={event => change('from', event.target.value)} /></label>
      <label className="trade-field">To<input type="date" value={filters.to} onChange={event => change('to', event.target.value)} /></label>
      {[['status', 'Status', ['open', 'closed']], ['account', 'Account'], ['currency', 'Currency'], ['strategy', 'Strategy']]
        .map(([key, label, options]) => <label className="trade-field" key={key}>{label}
          <select value={filters[key]} onChange={event => change(key, event.target.value)}>
            <option value="">All</option>
            {(options ?? [...new Set((trades ?? []).map(trade => trade[key === 'currency' ? 'quote_currency' : key]).filter(Boolean))].sort())
              .map(option => <option key={option}>{option}</option>)}
          </select>
        </label>)}
    </div>
    {status && <p role="status">{status}</p>}
    {error && <><p className="trade-error" role="alert">{error}</p><Button variant="stone" size="sm" onClick={() => refresh('')}>Retry</Button></>}
    {!trades && !error && <p role="status">Loading trades…</p>}
    {trades && !filtered.length && <p className="trade-muted">{trades.length ? 'No trades match these filters.' : 'No trades recorded yet.'}</p>}
    {filtered.length > 0 && <>
      <div className="trading-scroll">
        <Table>
          <TableHeader><TableRow>{COLUMNS.map(([key, label]) => <TableHead key={key} scope="col"
            aria-sort={sort.key === key ? (sort.descending ? 'descending' : 'ascending') : 'none'}>
            <button className="trading-sort" onClick={() => {
              setSort({ key, descending: sort.key === key ? !sort.descending : key.endsWith('_time') })
              setPage(1)
            }}>{label}{sort.key === key && (sort.descending ? ' ↓' : ' ↑')}</button>
          </TableHead>)}</TableRow></TableHeader>
          <TableBody>{filtered.slice((current - 1) * PAGE_SIZE, current * PAGE_SIZE).map(trade =>
            <TableRow key={trade.id}>
              <TableCell><button className="trade-pair-button" onClick={() => setEditor(trade)}>{trade.pair}</button></TableCell>
              {COLUMNS.slice(1).map(([key, , numeric]) => <TableCell key={key}
                className={['gross', 'net', 'gross_r'].includes(key) ? outcomeClass(trade[key]) : undefined}>
                {key.endsWith('_time') ? formatTimestamp(trade[key])
                  : numeric ? displayValue(trade[key], key === 'gross_r' ? 'R' : ['gross', 'net'].includes(key) ? ` ${trade.quote_currency}` : '',
                    ['gross', 'net', 'gross_r'].includes(key)) : trade[key]}
              </TableCell>)}
            </TableRow>)}</TableBody>
        </Table>
      </div>
      <div className="trading-toolbar trade-pagination">
        <span>{filtered.length} trades · Page {current} of {pages}</span>
        <Button variant="stone" size="sm" disabled={current === 1} onClick={() => setPage(current - 1)}>Previous</Button>
        <Button variant="stone" size="sm" disabled={current === pages} onClick={() => setPage(current + 1)}>Next</Button>
      </div>
    </>}
    {editor && <TradeEditor trade={editor} api={api} onClose={() => setEditor(null)}
      onSave={message => { setEditor(null); refresh(message) }} />}
    {importing && <TradeImport api={api} onClose={() => setImporting(false)} onImported={result => {
      setImporting(false)
      refresh(`${result.inserted} inserted · ${result.updated} updated · ${result.skipped} skipped · ${result.rejected} rejected`)
    }} />}
  </Card>
}
