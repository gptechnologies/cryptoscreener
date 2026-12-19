import React, { useState } from 'react'
import { tradingRequest } from '../trading.js'
import { Button, Dialog, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui.jsx'

const INPUTS = ['pair', 'side', 'quantity', 'entry', 'exit', 'tp', 'sl', 'entry_time', 'exit_time', 'quote_currency', 'trade_ref']
const LABELS = { insert: 'Insert', skip: 'Skip', reject: 'Reject', review: 'Review' }

export default function TradeImport({ api, onClose, onImported }) {
  const [content, setContent] = useState('')
  const [currency, setCurrency] = useState('')
  const [zone, setZone] = useState('')
  const [preview, setPreview] = useState(null)
  const [approved, setApproved] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const request = { content, currency, source_timezone: zone }

  function resetPreview() {
    setPreview(null)
    setApproved({})
    setError('')
  }

  async function readFile(event) {
    const file = event.target.files[0]
    resetPreview()
    setContent('')
    if (!file) return
    if (file.size > 2_000_000) {
      setError('Choose a CSV under 2 MB.')
      return
    }
    setBusy(true)
    try { setContent(await file.text()) }
    catch { setError('Could not read the file.') }
    finally { setBusy(false) }
  }

  async function previewFile(event) {
    event.preventDefault()
    resetPreview()
    setBusy(true)
    try { setPreview(await tradingRequest(api, 'trades/import/preview', { method: 'POST', data: request })) }
    catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  async function commit() {
    setBusy(true)
    setError('')
    try {
      const result = await tradingRequest(api, 'trades/import', { method: 'POST',
        data: { ...request, approved_updates: approved } })
      onImported(result)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return <Dialog title="Import trades" className="trading-dialog import-dialog" onClose={() => { if (!busy) onClose() }}>
    <a className="dex-link" href={`${api}/api/trades/template.csv`}>Download CSV template</a>
    <form className="trading-toolbar" onSubmit={previewFile}>
      <label className="trade-field">CSV file<input type="file" accept=".csv,text/csv" onChange={readFile} disabled={busy} required /></label>
      <label className="trade-field">Currency for blank rows<input value={currency} placeholder="USD" maxLength={24}
        onChange={event => { setCurrency(event.target.value); resetPreview() }} disabled={busy} /></label>
      <label className="trade-field">Timezone for times without offsets<input value={zone} placeholder="UTC or America/New_York"
        onChange={event => { setZone(event.target.value); resetPreview() }} disabled={busy} /></label>
      <Button variant="stone" size="sm" disabled={!content || busy} type="submit">Preview CSV</Button>
    </form>
    {error && <p className="trade-error" role="alert">{error}</p>}
    {preview && <>
      <p>{preview.inserted} ready to insert · {preview.skipped} skipped · {preview.rejected} rejected · {Object.keys(approved).length} updates selected</p>
      <p className="trade-muted">{preview.mapping.map(([label, field]) => `${label} → ${field ?? 'ignored'}`).join(' · ')}</p>
      <div className="trading-scroll csv-preview">
        <Table>
          <TableHeader><TableRow>{['Row', 'Status', ...INPUTS].map(label => <TableHead key={label} scope="col">{label.replaceAll('_', ' ')}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{preview.rows.map(row => <TableRow key={row.line}>
            <TableCell>{row.line}</TableCell>
            <TableCell className="csv-status">
              <strong>{LABELS[row.status]}</strong>
              {row.message && <div>{row.message}</div>}
              {row.status === 'review' && <label><input type="checkbox" checked={Boolean(approved[row.line])} disabled={busy}
                onChange={event => setApproved(previous => {
                  const next = { ...previous }
                  if (event.target.checked) next[row.line] = row.approval
                  else delete next[row.line]
                  return next
                })} /> Replace existing trade</label>}
            </TableCell>
            {INPUTS.map(key => <TableCell key={key}>{row.inputs?.[key] ?? '—'}
              {row.existing && row.existing[key] !== row.inputs[key] && <small>Was {row.existing[key] ?? '—'}</small>}
            </TableCell>)}
          </TableRow>)}</TableBody>
        </Table>
      </div>
      <div className="trading-toolbar">
        <Button variant="stone" type="button" onClick={commit} disabled={busy || !(preview.inserted || Object.keys(approved).length)}>
          {busy ? 'Working…' : 'Confirm import'}
        </Button>
      </div>
    </>}
  </Dialog>
}
