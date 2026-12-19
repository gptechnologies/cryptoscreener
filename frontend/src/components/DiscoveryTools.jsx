import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { pairName, tradeRequest } from '../tradeExamples.js'
import { ALERT_FIELDS, DEFAULT_KEYS, SHORTCUTS, alertTransitions, externalChart, pairKey, preference, rowEditor, writePreference } from '../triage.js'
import { Button, Dialog } from './ui.jsx'

const Triage = createContext(null)
export const useTriage = () => useContext(Triage)

function Toasts({ items, onClose }) {
  useEffect(() => {
    if (!items.length) return
    const timer = setTimeout(() => onClose(items[0].id), 8500)
    return () => clearTimeout(timer)
  }, [items, onClose])
  return <div className="app-toasts" aria-live="polite" aria-atomic="false">
    {items.map(item => <div className="app-toast" key={item.id} role={item.error ? 'alert' : undefined}>
      <span>{item.message}</span>
      {item.undo && <Button size="sm" onClick={() => { item.undo(); onClose(item.id) }}>Undo</Button>}
      <button type="button" className="trade-quiet" onClick={() => onClose(item.id)} aria-label="Dismiss notification">×</button>
    </div>)}
  </div>
}

export function DiscoveryTools({ api, rows, staleAfterSeconds, offline, preview, onSearchResult, children }) {
  const [hidden, setHidden] = useState(() => preference('chainideas.hidden-pairs', {}))
  const [keys, setKeys] = useState(() => preference('chainideas.row-shortcuts', DEFAULT_KEYS))
  const [rules, setRules] = useState(() => preference('chainideas.alert-rules', []))
  const [recent, setRecent] = useState(() => preference('chainideas.recent-pairs', []))
  const [dialog, setDialog] = useState(null)
  const [toasts, setToasts] = useState([])
  const [time, setTime] = useState(Date.now)
  const toastId = useRef(0)
  const alertState = useRef(new Map())
  const requests = useRef(new Set())
  const notify = useCallback((message, undo, error = false) => {
    const id = ++toastId.current
    setToasts(items => [...items.slice(-3), { id, message, undo, error }])
  }, [])
  const closeToast = useCallback(id => setToasts(items => items.filter(item => item.id !== id)), [])

  useEffect(() => { writePreference('chainideas.hidden-pairs', hidden) }, [hidden])
  useEffect(() => { writePreference('chainideas.row-shortcuts', keys) }, [keys])
  useEffect(() => { writePreference('chainideas.alert-rules', rules) }, [rules])
  useEffect(() => { writePreference('chainideas.recent-pairs', recent) }, [recent])
  useEffect(() => {
    const timed = Object.values(hidden).flatMap(entries => Object.values(entries)).filter(entry => entry.until != null)
    if (!timed.length) return
    const next = Math.min(...timed.map(entry => entry.until))
    const timer = setTimeout(() => {
      const now = Date.now()
      setTime(now)
      setHidden(current => Object.fromEntries(Object.entries(current).map(([scope, entries]) => [
        scope, Object.fromEntries(Object.entries(entries).filter(([, entry]) => entry.until === null || entry.until > now)),
      ])))
    }, Math.min(Math.max(next - Date.now(), 0) + 5, 2_000_000_000))
    return () => clearTimeout(timer)
  }, [hidden])
  useEffect(() => {
    if (offline || preview || !rules.length) return
    const { next, hits } = alertTransitions(rules, rows, alertState.current, Date.now(), staleAfterSeconds)
    alertState.current = next
    for (const { pair, rule } of hits.slice(0, 3)) {
      notify(`${pairName(pair)} · ${ALERT_FIELDS[rule.field]} ${rule.comparison === 'below' ? '≤' : '≥'} ${rule.value.toLocaleString()}`)
    }
    if (hits.length > 3) notify(`${hits.length - 3} more alert matches`)
  }, [rows, staleAfterSeconds, rules, notify, offline, preview])
  useEffect(() => {
    function searchKey(event) {
      if (preview || event.defaultPrevented || rowEditor(event.target) || document.querySelector('dialog[open]')) return
      if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setDialog({ kind: 'search' })
      }
    }
    window.addEventListener('keydown', searchKey)
    return () => window.removeEventListener('keydown', searchKey)
  }, [preview])

  const restore = useCallback((scope, key) => {
    setHidden(current => {
      const next = { ...current[scope] }
      delete next[key]
      return { ...current, [scope]: next }
    })
  }, [])
  const hide = useCallback((pair, scope, minutes = null) => {
    const key = pairKey(pair)
    const until = minutes == null ? null : Date.now() + minutes * 60_000
    setHidden(current => ({ ...current, [scope]: {
      ...current[scope], [key]: { name: pairName(pair), until },
    } }))
    notify(`${pairName(pair)} ${minutes ? `snoozed for ${minutes} min` : 'dismissed from this table'}.`, () => restore(scope, key))
  }, [notify, restore])
  const viewPair = useCallback((pair, exampleId) => {
    const entry = { chain: pair.chain ?? 'solana', pair_address: pair.pair_address, symbol: pair.symbol, name: pair.name, exampleId }
    setRecent(previous => [entry, ...previous.filter(item =>
      pairKey(item) !== pairKey(entry) || item.exampleId !== exampleId)].slice(0, 20))
  }, [])
  const openChart = useCallback(pair => {
    viewPair(pair)
    window.open(externalChart(pair), '_blank', 'noopener,noreferrer')
  }, [viewPair])
  const copy = useCallback(async value => {
    try { await navigator.clipboard.writeText(value); notify('Address copied.') }
    catch { notify('Could not copy the address.', null, true) }
  }, [notify])
  const update = useCallback(async (path, data, method) => {
    const response = await fetch(`${api}${path}`, { method, body: JSON.stringify(data), headers: { 'Content-Type': 'application/json' } })
    const result = await response.json().catch(() => null)
    if (!response.ok) throw new Error(result?.detail || 'Could not save. Try again.')
    window.dispatchEvent(new Event('scanner:refresh'))
    return result
  }, [api])
  const watch = useCallback(async pair => {
    const key = pairKey(pair)
    if (requests.current.has(key)) return
    requests.current.add(key)
    try { await update(`/api/qualified/${pair.id}/watchlist`, {}, 'POST'); notify(`${pairName(pair)} is on the Watchlist.`) }
    catch (err) { notify(err.message, null, true) }
    finally { requests.current.delete(key) }
  }, [notify, update])
  const actions = useMemo(() => ({ hidden, time, keys, rules, hide, restore, viewPair, openChart, watch, copy, preview,
    note: pair => setDialog({ kind: 'note', pair }),
    snooze: (pair, scope) => setDialog({ kind: 'snooze', pair, scope }),
    showHidden: scope => setDialog({ kind: 'hidden', scope }),
    open: kind => setDialog({ kind }),
  }), [hidden, time, keys, rules, hide, restore, viewPair, openChart, watch, copy, preview])
  const close = () => setDialog(null)
  return <Triage.Provider value={actions}>
    {children}
    <Toasts items={toasts} onClose={closeToast} />
    {dialog?.kind === 'alerts' && <AlertEditor rules={rules} onClose={close} onChange={next => {
      setRules(next)
      alertState.current = new Map()
    }} />}
    {dialog?.kind === 'keys' && <ShortcutEditor keys={keys} onChange={setKeys} onClose={close} />}
    {dialog?.kind === 'snooze' && <ValueDialog title={`Snooze ${pairName(dialog.pair)}`} label="Minutes"
      type="number" initial="15" min="1" max="10080" onClose={close}
      onSave={minutes => { hide(dialog.pair, dialog.scope, Number(minutes)); close() }} />}
    {dialog?.kind === 'note' && <ValueDialog title={`Watchlist note for ${pairName(dialog.pair)}`} label="Observation"
      type="textarea" initial={dialog.pair.observation || ''} maxLength={500} onClose={close}
      onSave={async observation => { await update(`/api/watchlist/${dialog.pair.id}/observation`, { observation }, 'PATCH'); close(); notify('Watchlist note saved.') }} />}
    {dialog?.kind === 'hidden' && <Dialog title="Hidden pairs in this table" onClose={close}>
      {Object.entries(hidden[dialog.scope] || {}).map(([key, entry]) => <div className="triage-list-row" key={key}>
        <span title={key}>{entry.name} · {entry.until ? `Until ${new Date(entry.until).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}` : 'Dismissed'}</span>
        <Button size="sm" onClick={() => restore(dialog.scope, key)}>Restore</Button>
      </div>)}
      {!Object.keys(hidden[dialog.scope] || {}).length && <p>No hidden pairs.</p>}
    </Dialog>}
    {dialog?.kind === 'search' && <SearchDialog api={api} recent={recent} onClear={() => setRecent([])} onClose={close}
      onExample={result => { close(); onSearchResult(result) }} onPair={pair => { close(); openChart(pair) }} />}
  </Triage.Provider>
}

export function TriageToolbar() {
  const triage = useTriage()
  return <>
    <Button size="sm" onClick={() => triage.open('search')} disabled={triage.preview}>Search</Button>
    <Button size="sm" onClick={() => triage.open('alerts')} disabled={triage.preview}>Alerts{triage.rules.filter(rule => rule.enabled).length ? ` (${triage.rules.filter(rule => rule.enabled).length})` : ''}</Button>
    <Button size="sm" onClick={() => triage.open('keys')}>Shortcuts</Button>
  </>
}

function ValueDialog({ title, label, type, initial, onSave, onClose, ...attributes }) {
  const [value, setValue] = useState(initial)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const Component = type === 'textarea' ? 'textarea' : 'input'
  return <Dialog title={title} onClose={() => { if (!busy) onClose() }}>
    <form className="triage-form" onSubmit={async event => {
      event.preventDefault()
      if (busy) return
      setBusy(true)
      try { await onSave(value) } catch (err) { setStatus(err.message); setBusy(false) }
    }}>
      <label className="trade-field">{label}<Component {...attributes} type={Component === 'input' ? type : undefined}
        data-dialog-focus value={value} required={type === 'number'} onChange={event => setValue(event.target.value)} /></label>
      {status && <p className="trade-error" role="alert">{status}</p>}
      <Button type="submit" size="sm" disabled={busy}>{busy ? 'Saving…' : 'Save'}</Button>
    </form>
  </Dialog>
}

function AlertEditor({ rules, onChange, onClose }) {
  const [field, setField] = useState('volume_h24')
  const [comparison, setComparison] = useState('above')
  const [value, setValue] = useState('')
  const [highlight, setHighlight] = useState(false)
  const [editing, setEditing] = useState(null)
  return <Dialog title="Screener alerts" onClose={onClose}>
    <p>Toasts appear when a fresh Volume Screener quote crosses a rule while the app is open.</p>
    {rules.map(rule => <div className="triage-list-row" key={rule.id}>
      <label><input type="checkbox" checked={rule.enabled} onChange={event => onChange(rules.map(item =>
        item.id === rule.id ? { ...item, enabled: event.target.checked } : item))} />
        {ALERT_FIELDS[rule.field]} {rule.comparison === 'below' ? '≤' : '≥'} {rule.value.toLocaleString()}</label>
      <Button size="sm" onClick={() => {
        setEditing(rule.id); setField(rule.field); setComparison(rule.comparison)
        setValue(String(rule.value)); setHighlight(rule.highlight)
      }}>Edit</Button>
      <Button size="sm" onClick={() => { onChange(rules.filter(item => item.id !== rule.id)); if (editing === rule.id) setEditing(null) }}>Remove</Button>
    </div>)}
    <form className="triage-form" onSubmit={event => {
      event.preventDefault()
      if (!value.trim() || !Number.isFinite(Number(value))) return
      const next = { field, comparison, value: Number(value), highlight }
      if (editing) onChange(rules.map(rule => rule.id === editing ? { ...rule, ...next } : rule))
      else if (rules.length < 12) onChange([...rules, { ...next, id: crypto.randomUUID(), enabled: true }])
      setValue(''); setEditing(null)
    }}>
      <div className="triage-fields">
        <label className="trade-field">Metric<select value={field} onChange={event => setField(event.target.value)}>
          {Object.entries(ALERT_FIELDS).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
        </select></label>
        <label className="trade-field">Condition<select value={comparison} onChange={event => setComparison(event.target.value)}>
          <option value="above">At or above</option><option value="below">At or below</option>
        </select></label>
        <label className="trade-field">Threshold<input type="number" step="any" required value={value} onChange={event => setValue(event.target.value)} /></label>
      </div>
      <label><input type="checkbox" checked={highlight} onChange={event => setHighlight(event.target.checked)} /> Highlight matching rows</label>
      <div><Button type="submit" size="sm" disabled={!editing && rules.length >= 12}>{editing ? 'Save rule' : 'Add alert'}</Button>
        {editing && <Button type="button" size="sm" onClick={() => { setEditing(null); setValue('') }}>Cancel edit</Button>}</div>
    </form>
  </Dialog>
}

function ShortcutEditor({ keys, onChange, onClose }) {
  const [draft, setDraft] = useState(keys)
  const [error, setError] = useState('')
  return <Dialog title="Keyboard shortcuts" onClose={onClose}>
    <p>Focus a row first. ↑ / ↓ move between rows, Enter opens details, and Shift+F10 opens its menu. Use ⌘/Ctrl+K for Search. Chart controls also support + / − and ← / →.</p>
    <form className="triage-form" onSubmit={event => {
      event.preventDefault()
      const values = Object.values(draft).filter(Boolean)
      if (values.some(key => !/^[a-z]$|^Delete$|^Backspace$/.test(key)) || new Set(values).size !== values.length) {
        setError('Use a different letter, Delete, or Backspace for each action. Clear a field to disable it.')
        return
      }
      onChange(draft); onClose()
    }}>
      {Object.entries(SHORTCUTS).map(([id, label]) => <label className="triage-list-row" key={id}>
        <span>{label}</span><input value={draft[id] || ''} maxLength={9}
          onChange={event => {
            const value = event.target.value
            setDraft(previous => ({ ...previous, [id]: value.length === 1 ? value.toLowerCase() : value }))
          }} />
      </label>)}
      {error && <p className="trade-error" role="alert">{error}</p>}
      <div><Button type="submit" size="sm">Save shortcuts</Button> <Button type="button" size="sm" onClick={() => setDraft(DEFAULT_KEYS)}>Reset defaults</Button></div>
    </form>
  </Dialog>
}

function SearchDialog({ api, recent, onClear, onClose, onExample, onPair }) {
  const [query, setQuery] = useState('')
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const term = query.trim()
  useEffect(() => {
    if (!term) return
    const abort = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const data = await tradeRequest(api, `/library/search?q=${encodeURIComponent(term)}`, { signal: abort.signal })
        if (!abort.signal.aborted) { setResult({ ...data, term }); setError('') }
      } catch (err) { if (!abort.signal.aborted) setError(err.message) }
    }, 220)
    return () => { clearTimeout(timer); abort.abort() }
  }, [api, term])
  const matching = result?.term === term ? result : null
  return <Dialog title="Search ChainIdeas" onClose={onClose}>
    <label className="trade-field">Pairs, examples, notes, tags, and comments
      <input type="search" data-dialog-focus value={query} maxLength={200} onChange={event => setQuery(event.target.value)} /></label>
    <div className="trade-picker-results">
      {!term && <><div className="triage-list-row"><strong>Recently viewed</strong>{recent.length > 0 && <Button size="sm" onClick={onClear}>Clear</Button>}</div>
        {recent.map(pair => <button className="trade-picker-result" type="button" key={pair.exampleId ? `example-${pair.exampleId}` : pairKey(pair)}
          onClick={() => pair.exampleId ? onExample({ id: pair.exampleId }) : onPair(pair)}>{pairName(pair)} · {pair.exampleId ? 'Saved example' : pair.chain}</button>)}</>}
      {term && !matching && !error && <p role="status">Searching…</p>}
      {term && error && <p className="trade-error" role="alert">{error}</p>}
      {matching?.examples.map(example => <button className="trade-picker-result" type="button" key={`example/${example.id}`}
        onClick={() => onExample({ id: example.id })}><span>{pairName(example)} <small>Saved example · {example.tags.join(', ') || example.note || example.chain}</small></span></button>)}
      {matching?.comments.map(comment => <button className="trade-picker-result" type="button" key={`comment/${comment.id}`}
        onClick={() => onExample({ id: comment.example_id, imageId: comment.image_id, commentId: comment.id })}>
        <span>{pairName(comment)} <small>Chart comment · {comment.text}</small></span></button>)}
      {matching?.pairs.map(pair => <button className="trade-picker-result" type="button" key={pairKey(pair)}
        onClick={() => onPair(pair)}><span>{pairName(pair)} <small>Discovery · {pair.chain} · Open DEX Screener</small></span></button>)}
      {matching && !matching.examples.length && !matching.comments.length && !matching.pairs.length && <p>No results.</p>}
    </div>
  </Dialog>
}
