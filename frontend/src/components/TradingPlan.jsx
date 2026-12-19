import React, { useEffect, useRef, useState } from 'react'
import { tradingRequest, formatTimestamp } from '../trading.js'
import { Button, Card } from './ui.jsx'

function inlineMarkdown(line) {
  return line.split(/(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g).map((part, index) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return <strong key={index}>{part.slice(2, -2)}</strong>
    if (part.startsWith('*') && part.endsWith('*') && part.length > 2) return <em key={index}>{part.slice(1, -1)}</em>
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return <code key={index}>{part.slice(1, -1)}</code>
    return part
  })
}

function PlanDocument({ content }) {
  const blocks = []
  let list = null
  for (const [index, line] of content.split('\n').entries()) {
    const heading = line.match(/^(#{1,4})\s+(.+)$/)
    const item = line.match(/^\s*([-*]|\d+\.)\s+(.+)$/)
    if (item) {
      const type = item[1].endsWith('.') ? 'ol' : 'ul'
      if (list?.type !== type) {
        list = { type, key: index, items: [] }
        blocks.push(list)
      }
      list.items.push(item[2])
      continue
    }
    list = null
    if (heading) blocks.push({ type: `h${heading[1].length + 2}`, key: index, text: heading[2] })
    else if (line.trim()) blocks.push({ type: 'p', key: index, text: line })
  }
  if (!blocks.length) return <p className="trade-muted">No content yet.</p>
  return <div className="plan-document">{blocks.map(({ type: Tag, key, items, text }) =>
    <Tag key={key}>{items ? items.map((item, index) => <li key={index}>{inlineMarkdown(item)}</li>) : inlineMarkdown(text)}</Tag>)}</div>
}

const MARKDOWN_TOOLS = [
  { label: 'Heading', prefix: '## ', startsLine: true },
  { label: 'Bold', prefix: '**', suffix: '**' },
  { label: 'Italic', prefix: '*', suffix: '*' },
  { label: 'List', prefix: '- ', startsLine: true },
]

function PlanEditor({ title, value, onChange, disabled }) {
  const text = useRef(null)

  function applyFormat({ label, prefix, suffix = '', startsLine }) {
    const textarea = text.current
    const { selectionStart, selectionEnd } = textarea
    const start = startsLine && selectionStart ? value.lastIndexOf('\n', selectionStart - 1) + 1 : selectionStart
    const selected = value.slice(start, selectionEnd)
    const content = selected || label
    const formatted = startsLine ? content.split('\n').map(line => prefix + line).join('\n') : prefix + content + suffix
    const updated = value.slice(0, start) + formatted + value.slice(selectionEnd)
    if (updated.length > textarea.maxLength) return
    onChange(updated)
    requestAnimationFrame(() => {
      textarea.focus()
      textarea.setSelectionRange(start + prefix.length, start + formatted.length - suffix.length)
    })
  }

  return <>
    <div className="plan-formatting" role="group" aria-label={`${title} formatting`}>
      {MARKDOWN_TOOLS.map(tool => <Button key={tool.label} type="button" variant="stone" size="sm"
        disabled={disabled} onClick={() => applyFormat(tool)}>{tool.label}</Button>)}
    </div>
    <textarea ref={text} className="trading-textarea" aria-label={title} maxLength={100000}
      disabled={disabled} value={value} onChange={event => onChange(event.target.value)} />
  </>
}

export default function TradingPlan({ api, preview }) {
  const [saved, setSaved] = useState(null)
  const [draft, setDraft] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  const [reload, setReload] = useState(0)
  useEffect(() => {
    if (preview) return
    const abort = new AbortController()
    tradingRequest(api, 'trading-plan', { signal: abort.signal })
      .then(setSaved).catch(err => { if (!abort.signal.aborted) setError(err.message) })
    return () => abort.abort()
  }, [api, preview, reload])

  async function save(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      setSaved(await tradingRequest(api, 'trading-plan', { method: 'PATCH',
        data: { ...draft, revision_id: saved.revision_id } }))
      setDraft(null)
      setStatus('Plan saved.')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  if (preview) return <Card className="trading-panel"><p className="trade-muted">Open the live app to edit your trading plan.</p></Card>
  if (!saved) return <Card className="trading-panel">
    {error ? <><p className="trade-error" role="alert">{error}</p>
      <Button variant="stone" onClick={() => { setError(''); setReload(value => value + 1) }}>Retry</Button></>
      : <p role="status">Loading plan…</p>}
  </Card>

  return <Card as="form" className="trading-panel plan-editor" onSubmit={save}>
    <div className="trading-toolbar">
      {draft ? <>
        <Button key="save" variant="stone" size="sm" disabled={busy} type="submit">{busy ? 'Saving…' : 'Save plan'}</Button>
        <Button variant="stone" size="sm" disabled={busy} type="button" onClick={() => { setDraft(null); setError('') }}>Cancel</Button>
        
      </> : <>
        <Button key="edit" variant="stone" size="sm" type="button" onClick={() => {
          setStatus('')
          setDraft({ plan: saved.plan, risk: saved.risk })
        }}>Edit plan</Button>
        {saved.updated_at && <span className="trade-muted">Saved {formatTimestamp(saved.updated_at)} · Revision {saved.revision_id}</span>}
      </>}
    </div>
    {status && <p role="status">{status}</p>}
    {error && <div className="trade-error" role="alert">{error}</div>}
    {[['plan', 'Plan'], ['risk', 'Risk Management']].map(([key, title]) => <section key={key}>
      <h2>{title}</h2>
      {draft ? <PlanEditor title={title} value={draft[key]} disabled={busy}
        onChange={value => setDraft(previous => ({ ...previous, [key]: value }))} />
        : <PlanDocument content={saved[key]} />}
    </section>)}
  </Card>
}
