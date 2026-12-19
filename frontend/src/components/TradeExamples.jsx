import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import { addedTime } from '../formatting.js'
import { venueName } from '../screener.js'
import { IMAGE_ACCEPT, MAX_IMAGE_SIZE, pairName, parsePairLink, tagKey, tradeRequest } from '../tradeExamples.js'
import { Button, Card, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui.jsx'

const saveDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
const pairKey = pair => `${pair.chain}/${pair.pair_address}`
const chartLink = pair => `https://dexscreener.com/${encodeURIComponent(pair.chain)}/${encodeURIComponent(pair.pair_address)}`
const sourceName = { volume: 'Volume Screener', watchlist: 'Watchlist', discovery: 'Discovery' }

function Dialog({ children, title, onClose, className = '' }) {
  const ref = useRef(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    dialog.showModal()
    dialog.querySelector('[data-dialog-focus]')?.focus()
    return () => { if (dialog.open) dialog.close() }
  }, [])
  return <dialog ref={ref} className={`trade-dialog ${className}`} aria-labelledby={id}
    onCancel={event => { event.preventDefault(); onClose() }}>
    <header><h2 id={id}>{title}</h2><Button variant="stone" size="sm" onClick={onClose}>Close</Button></header>
    {children}
  </dialog>
}

function ErrorText({ error }) {
  return error ? <p className="trade-error" role="alert">{error}</p> : null
}

function PairPicker({ api, onClose, onPick, files }) {
  const [term, setTerm] = useState('')
  const [attachments, setAttachments] = useState(files)
  const fileInput = useRef(null)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const query = term.trim()
  const link = parsePairLink(query)
  const lookup = link?.pair_address ?? query.slice(0, 200)
  useEffect(() => {
    const abort = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const data = await tradeRequest(api, `/pairs?q=${encodeURIComponent(lookup)}`, { signal: abort.signal })
        if (!abort.signal.aborted) setResult({ lookup, pairs: data.pairs })
      } catch (err) {
        if (!abort.signal.aborted) setResult({ lookup, error: err.message, pairs: [] })
      }
    }, lookup ? 180 : 0)
    return () => { window.clearTimeout(timer); abort.abort() }
  }, [api, lookup])
  const rows = result?.lookup === lookup ? result.pairs : null
  const suggestions = link ? rows?.filter(pair => pairKey(pair) === pairKey(link)) : rows
  async function choose(pair) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await onPick(pair, attachments) }
    catch (err) { setError(err.message); setBusy(false) }
  }
  return <Dialog title={files.length ? 'Choose a pair for your screenshots' : 'Add pair'} onClose={() => { if (!busy) onClose() }}>
    <div className="trade-picker-files">
      <input ref={fileInput} type="file" accept={IMAGE_ACCEPT} multiple hidden aria-label="Attach screenshots to new example"
        onChange={event => {
          const next = Array.from(event.target.files)
          if (next.length) setAttachments(previous => [...previous, ...next])
          event.target.value = ''
        }} />
      <Button type="button" size="sm" variant="stone" disabled={busy} onClick={() => fileInput.current.click()}>
        {attachments.length ? 'Add more files' : 'Attach screenshots'}
      </Button>
      {attachments.length > 0 && <>
        <span className="trade-muted">{attachments.length} {attachments.length === 1 ? 'screenshot' : 'screenshots'} ready</span>
        <button className="trade-quiet" type="button" disabled={busy} onClick={() => setAttachments([])}>Clear files</button>
      </>}
    </div>
    <label className="trade-field">Find a pair<input type="search" data-dialog-focus value={term} maxLength={320}
      placeholder="Token name, pool address, or DEX Screener link" onChange={event => setTerm(event.target.value)} disabled={busy} /></label>
    <ErrorText error={error || (result?.lookup === lookup && result.error)} />
    <div className="trade-picker-results" aria-busy={rows === null || busy}>
      {!query && <p className="trade-muted">Recent scanner pairs</p>}
      {suggestions?.map(pair => <button className="trade-picker-result" type="button"
        key={pairKey(pair)} disabled={busy} onClick={() => choose(pair)}>
        <span><strong>{pairName(pair)}</strong> <small>{pair.name && pair.name !== pair.symbol && pair.name}</small>
          <small>{pair.chain} {pair.dex_id && `· ${venueName(pair.dex_id)}`}</small></span>
        <span className="trade-address">{pair.pair_address.slice(0, 6)}…{pair.pair_address.slice(-4)}</span>
      </button>)}
      {link && !suggestions?.length && <Button variant="stone" type="button" disabled={busy} onClick={() => choose(link)}>Add pair from link</Button>}
      {rows?.length === 0 && !link && <p className="trade-muted">No matching pairs. Try an address or paste a DEX Screener pair link.</p>}
      {rows === null && !link && <p className="trade-muted" role="status">Finding pairs…</p>}
    </div>
  </Dialog>
}

function SavedField({ label, saved, onSave, limit, multiline = false, placeholder }) {
  const [draft, setDraft] = useState(saved)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const Input = multiline ? 'textarea' : 'input'
  const changed = draft !== saved
  return <form className="trade-saved-field" onSubmit={async event => {
    event.preventDefault()
    if (!changed || busy) return
    setBusy(true)
    setError('')
    try { setDraft(await onSave(draft)) } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }}>
    <label className="trade-field">{label}<Input value={draft} maxLength={limit} disabled={busy}
      placeholder={placeholder} onChange={event => { setDraft(event.target.value); setError('') }} /></label>
    {changed && <Button variant="stone" size="sm" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save'}</Button>}
    <ErrorText error={error} />
  </form>
}

function Tags({ tags, suggestions, onChange }) {
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const id = useId()
  const keys = new Set(tags.map(tagKey))
  const canAdd = Boolean(tagKey(draft)) && !keys.has(tagKey(draft)) && tags.length < 12
  async function update(next, clear = false) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await onChange(next); if (clear) setDraft('') }
    catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  return <section className="trade-tags" aria-label="Tags">
    {tags.length > 0 && <div className="trade-tag-list">{tags.map(tag => <span className="trade-chip" key={tagKey(tag)}>
      {tag}<button type="button" aria-label={`Remove tag ${tag}`} disabled={busy} onClick={() => update(tags.filter(item => item !== tag))}>×</button>
    </span>)}</div>}
    {tags.length < 12 && <form className="trade-tag-form" onSubmit={event => {
      event.preventDefault()
      if (canAdd) update([...tags, draft], true)
    }}>
      <label className="trade-field">Add tag<input type="text" value={draft} list={id} maxLength={32} disabled={busy}
        placeholder="e.g. Breakout" onChange={event => setDraft(event.target.value)} /></label>
      <datalist id={id}>{suggestions.filter(tag => !keys.has(tagKey(tag))).map(tag => <option key={tagKey(tag)} value={tag} />)}</datalist>
      <Button size="sm" variant="stone" type="submit" disabled={busy || !canAdd}>Add</Button>
    </form>}
    <ErrorText error={error} />
  </section>
}

function ScreenshotPanel({ api, example, onImage, onRemove, initial, onInitial, mobileDetail, busy, setBusy }) {
  const [activeId, setActiveId] = useState(null)
  const [expanded, setExpanded] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [retry, setRetry] = useState([])
  const input = useRef(null)
  const uploading = useRef(false)
  const dragCount = useRef(0)
  const active = example.images.find(image => image.id === activeId) || example.images.at(-1)
  const endpoint = `/${example.id}/images`
  const imageUrl = image => `${api}/api/trade-examples${endpoint}/${image.id}`

  async function upload(files) {
    if (uploading.current || busy || !files.length) return
    uploading.current = true
    setBusy(true)
    setError('')
    setRetry([])
    const failures = []
    const messages = new Set()
    let added = 0
    try {
      for (const [index, file] of files.entries()) {
        if (file.size > MAX_IMAGE_SIZE) { messages.add(`${file.name || 'Screenshot'} exceeds 8 MB.`); continue }
        setStatus(`Uploading ${index + 1} of ${files.length}…`)
        try {
          const image = await tradeRequest(api, endpoint, { method: 'POST', body: file })
          onImage(image)
          setActiveId(image.id)
          added++
        } catch (err) {
          messages.add(err.message)
          failures.push(file)
        }
      }
      setStatus(added ? `${added} ${added === 1 ? 'screenshot' : 'screenshots'} saved.` : '')
      setRetry(failures)
      setError([...messages].join(' '))
    } finally {
      uploading.current = false
      setBusy(false)
    }
  }

  useEffect(() => {
    if (initial?.length && !busy) {
      onInitial()
      upload(initial)
    }
  }, [initial, busy])

  useEffect(() => {
    function paste(event) {
      if (event.defaultPrevented || event.target.closest?.('input, textarea, [contenteditable], dialog')
        || (!mobileDetail && window.matchMedia('(max-width: 760px)').matches)) return
      const files = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith('image/'))
      if (files.length) { event.preventDefault(); upload(files) }
    }
    window.addEventListener('paste', paste)
    return () => window.removeEventListener('paste', paste)
  })

  async function remove() {
    if (!active || !window.confirm('Remove this screenshot?')) return
    setError('')
    try {
      await tradeRequest(api, `${endpoint}/${active.id}`, { method: 'DELETE' })
      onRemove(active.id)
      setActiveId(null)
      setStatus('Screenshot removed.')
    } catch (err) { setError(err.message) }
  }

  return <section className="trade-charts" aria-label="Chart screenshots"
    onDragEnter={event => {
      if (!Array.from(event.dataTransfer.types).includes('Files')) return
      event.preventDefault()
      dragCount.current++
      setDragging(true)
    }}
    onDragOver={event => { if (dragCount.current) event.preventDefault() }}
    onDragLeave={() => { if (dragCount.current > 0 && --dragCount.current === 0) setDragging(false) }}
    onDrop={event => {
      if (!event.dataTransfer.files.length) return
      event.preventDefault()
      dragCount.current = 0
      setDragging(false)
      upload(Array.from(event.dataTransfer.files))
    }} data-dragging={dragging || undefined}>
    <input ref={input} type="file" accept={IMAGE_ACCEPT} multiple hidden aria-label="Choose chart screenshots"
      onChange={event => { upload(Array.from(event.target.files)); event.target.value = '' }} />
    <div className="trade-chart-heading">
      <h3>Charts <span>{example.images.length}</span></h3>
      {active && <Button variant="stone" size="sm" type="button" onClick={() => input.current.click()} disabled={busy}>+ Add screenshots</Button>}
    </div>
    {active ? <>
      <button type="button" className="trade-chart-preview" onClick={() => setExpanded(true)} aria-label="View full-size screenshot">
        <img src={imageUrl(active)} alt={active.caption || `Chart screenshot for ${pairName(example)}`} />
      </button>
      {example.images.length > 1 && <div className="trade-thumbnails" aria-label="Choose a screenshot">
        {example.images.map((image, index) => <button key={image.id} type="button" className="trade-thumbnail"
          aria-label={`Screenshot ${index + 1}${image.caption ? `: ${image.caption}` : ''}`}
          aria-pressed={image.id === active.id} onClick={() => setActiveId(image.id)}>
          <img loading="lazy" src={imageUrl(image)} alt="" />
        </button>)}
      </div>}
      <div className="trade-caption-row">
        <SavedField key={active.id} label="Caption" placeholder="What does this chart show?" limit={240} saved={active.caption}
          onSave={async caption => {
            const image = await tradeRequest(api, `${endpoint}/${active.id}`, { method: 'PATCH', data: { caption } })
            onImage(image)
            return image.caption
          }} />
        <button className="trade-quiet" type="button" disabled={busy} onClick={remove}>Remove screenshot</button>
      </div>
      {expanded && <Dialog title={active.caption || pairName(example)} className="trade-lightbox" onClose={() => setExpanded(false)}>
        <img src={imageUrl(active)} alt={active.caption || `Chart screenshot for ${pairName(example)}`} />
      </Dialog>}
    </> : <div className="trade-drop">
      <Button variant="stone" type="button" onClick={() => input.current.click()} disabled={busy}>+ Add screenshots</Button>
      <span>Drop files here or paste a screenshot.</span>
      <small>PNG, JPEG, or WebP · up to 8 MB each</small>
    </div>}
    {dragging && <div className="trade-drop-overlay" aria-hidden="true">Drop screenshots to upload</div>}
    {status && <p className="trade-upload-status" role="status">{status}</p>}
    <ErrorText error={error} />
    {retry.length > 0 && <Button size="sm" variant="stone" type="button" onClick={() => upload(retry)} disabled={busy}>Retry failed uploads</Button>}
  </section>
}

function ExampleDetail({ api, id, tags, onSummary, onDelete, onBack, mobileDetail, staged, onConsume }) {
  const [example, setExample] = useState(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const abort = new AbortController()
    tradeRequest(api, `/${id}`, { signal: abort.signal }).then(setExample).catch(err => {
      if (!abort.signal.aborted) setError(err.message)
    })
    return () => abort.abort()
  }, [api, id, retry])
  function editImage(image, removedId) {
    setExample(previous => {
      const images = removedId ? previous.images.filter(item => item.id !== removedId)
        : previous.images.some(item => item.id === image.id)
          ? previous.images.map(item => item.id === image.id ? image : item)
          : [...previous.images, image]
      return { ...previous, images, image_count: images.length }
    })
  }
  useEffect(() => { if (example) onSummary(example) }, [example, onSummary])

  async function patch(data) {
    const updated = await tradeRequest(api, `/${id}`, { method: 'PATCH', data })
    setExample(previous => ({ ...previous, ...(data.tags ? { tags: updated.tags } : { notes: updated.notes }) }))
    return updated
  }

  return <Card as="section" className="trade-detail" aria-label="Trade example detail">
    <div className="trade-mobile-back"><Button variant="stone" size="sm" onClick={onBack}>← Saved pairs</Button></div>
    {!example ? <div className="trade-empty">
      {error ? <><ErrorText error={error} /><Button variant="stone" size="sm" onClick={() => { setError(''); setRetry(value => value + 1) }}>Retry</Button></>
        : <p role="status">Loading example…</p>}
    </div> : <>
      <header className="trade-detail-heading">
        <div><h2>{pairName(example)}</h2>
          <p>{[example.name !== example.symbol && example.name, example.chain.toUpperCase(), example.dex_id && venueName(example.dex_id)].filter(Boolean).join(' · ')}</p>
        </div>
        <a href={chartLink(example)} target="_blank" rel="noreferrer" className="dex-link">Open DEX Screener ↗</a>
      </header>
      <ScreenshotPanel api={api} example={example} initial={staged} onInitial={onConsume} mobileDetail={mobileDetail}
        busy={busy} setBusy={setBusy} onImage={image => editImage(image)} onRemove={imageId => editImage(null, imageId)} />
      <div className="trade-example-meta">
        <Tags tags={example.tags} suggestions={tags} onChange={next => patch({ tags: next })} />
        <SavedField label="Notes" placeholder="Add context for this trade…" limit={5000} multiline saved={example.notes}
          onSave={async notes => (await patch({ notes })).notes} />
      </div>
      <footer className="trade-detail-footer">
        <span>Saved {saveDate.format(example.saved_at)}{sourceName[example.source] && ` · ${sourceName[example.source]}`}</span>
        <button className="trade-quiet" type="button" disabled={busy} onClick={async () => {
          if (!window.confirm(`Remove ${pairName(example)} and its screenshots from Trade Examples?`)) return
          try { await tradeRequest(api, `/${id}`, { method: 'DELETE' }); onDelete(id) }
          catch (err) { setError(err.message) }
        }}>Remove example</button>
      </footer>
      <ErrorText error={error} />
    </>}
  </Card>
}

export default function TradeExamples({ api, initialId, preview }) {
  const [examples, setExamples] = useState(null)
  const [selected, setSelected] = useState(initialId)
  const [mobileDetail, setMobileDetail] = useState(Boolean(initialId))
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('')
  const [picker, setPicker] = useState(null)
  const [staged, setStaged] = useState(null)
  const uploadFirst = useRef(null)
  useEffect(() => {
    if (preview) { setExamples([]); return }
    const abort = new AbortController()
    tradeRequest(api, '', { signal: abort.signal }).then(data => {
      if (abort.signal.aborted) return
      setExamples(data.examples)
      setSelected(current => data.examples.some(example => example.id === current) ? current : data.examples[0]?.id)
    }).catch(err => { if (!abort.signal.aborted) setError(err.message) })
    return () => abort.abort()
  }, [api, preview, reload])

  const refreshSummary = React.useCallback((example) => {
    setExamples(previous => {
      if (!previous) return [example]
      return previous.some(item => item.id === example.id)
        ? previous.map(item => item.id === example.id ? example : item)
        : [example, ...previous]
    })
  }, [])
  const tags = useMemo(() => Array.from(new Map((examples || []).flatMap(example =>
    example.tags.map(tag => [tagKey(tag), tag]))).values()).sort((a, b) => a.localeCompare(b)), [examples])
  const rows = (examples || []).filter(example => {
    const term = tagKey(search)
    return (!filter || example.tags.some(tag => tagKey(tag) === filter)) &&
      (!term || [example.symbol, example.name, example.chain, example.dex_id, example.pair_address,
        example.token_address, ...example.tags].some(value => value?.toLowerCase().includes(term)))
  })
  function select(id) {
    setSelected(id)
    setMobileDetail(true)
  }
  return <section className="trade-examples" data-mobile-detail={mobileDetail || undefined} aria-label="Trade Examples">
    <Card as="section" className="trade-library" aria-labelledby="trade-library-title">
      <div className="trade-library-heading">
        <div><h2 id="trade-library-title">Trade Examples</h2><span>{examples?.length ?? 0} saved</span></div>
        <Button variant="stone" size="sm" onClick={() => setPicker([])} disabled={preview || !examples}>+ Add pair</Button>
      </div>
      <div className="trade-filters">
        <label className="trade-field"><span className="sr-only">Search saved pairs</span><input type="search"
          placeholder="Search pairs or tags" value={search} onChange={event => setSearch(event.target.value)} /></label>
        <label className="trade-field"><span className="sr-only">Filter by tag</span><select value={filter}
          onChange={event => setFilter(event.target.value)}>
          <option value="">All tags</option>
          {tags.map(tag => <option key={tagKey(tag)} value={tagKey(tag)}>{tag}</option>)}
        </select></label>
      </div>
      {error && <div className="trade-empty"><ErrorText error={error} />
        <Button variant="stone" size="sm" onClick={() => { setError(''); setReload(value => value + 1) }}>Retry</Button></div>}
      {!examples && !error && <div className="trade-empty" role="status">Loading saved pairs…</div>}
      {examples?.length > 0 && <div className="trade-library-scroll">
        <Table className="trade-table">
          <TableHeader><TableRow><TableHead scope="col">Pair</TableHead><TableHead scope="col">Charts</TableHead><TableHead scope="col">Saved</TableHead></TableRow></TableHeader>
          <TableBody>{rows.map(example => <TableRow key={example.id} data-active={selected === example.id || undefined}
            onClick={() => select(example.id)}>
            <TableCell><button className="trade-pair-button" type="button"
              aria-current={selected === example.id || undefined} aria-label={`${pairName(example)}, ${example.chain}, ${example.pair_address}`}>
              <strong>{pairName(example)}</strong>
              <span>{example.chain}{example.dex_id && ` · ${venueName(example.dex_id)}`}</span>
            </button>
              {example.tags.length > 0 && <div className="trade-row-tags">{example.tags.map(tag => <span key={tagKey(tag)}>{tag}</span>)}</div>}
            </TableCell>
            <TableCell>{example.image_count}</TableCell>
            <TableCell title={saveDate.format(example.saved_at)}>{new Date(example.saved_at).toDateString() === new Date().toDateString()
              ? addedTime(new Date(example.saved_at)) : saveDate.format(example.saved_at).replace(/, \d{4}$/, '')}</TableCell>
          </TableRow>)}</TableBody>
        </Table>
        {rows.length === 0 && <div className="trade-empty">No saved pairs match these filters.</div>}
      </div>}
      {examples?.length === 0 && <div className="trade-empty">
        <strong>No saved pairs yet</strong>
        <p>Add a pair here or use the three-dot menu on a scanner row.</p>
        <Button variant="stone" size="sm" disabled={preview} onClick={() => uploadFirst.current.click()}>Upload screenshots first</Button>
      </div>}
    </Card>
    {selected ? <ExampleDetail key={selected} id={selected} api={api} tags={tags} onSummary={refreshSummary}
      onDelete={id => {
        setExamples(previous => previous.filter(item => item.id !== id))
        setSelected(examples.find(item => item.id !== id)?.id)
        setMobileDetail(false)
      }} onBack={() => setMobileDetail(false)} mobileDetail={mobileDetail}
      staged={staged?.id === selected ? staged.files : null} onConsume={() => setStaged(null)} />
      : <Card className="trade-detail trade-empty trade-detail-placeholder">Choose a saved pair to view its charts.</Card>}
    <input ref={uploadFirst} type="file" accept={IMAGE_ACCEPT} multiple hidden aria-label="Choose screenshots before adding a pair"
      onChange={event => {
        if (event.target.files.length) setPicker(Array.from(event.target.files))
        event.target.value = ''
      }} />
    {picker && <PairPicker api={api} files={picker} onClose={() => setPicker(null)} onPick={async (pair, files) => {
      const { example } = await tradeRequest(api, '', { method: 'POST', data: { chain: pair.chain, pair_address: pair.pair_address, source: 'manual' } })
      refreshSummary(example)
      setSearch('')
      setFilter('')
      select(example.id)
      setPicker(null)
      if (files.length) setStaged({ id: example.id, files })
    }} />}
  </section>
}
