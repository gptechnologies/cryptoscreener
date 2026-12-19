import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import { addedTime } from '../formatting.js'
import ChartViewer from './ChartViewer.jsx'
import { useTriage } from './DiscoveryTools.jsx'
import { CompareExamples, ManageLibrary, downloadExamples } from './ReviewLibrary.jsx'
import { preference, writePreference } from '../triage.js'
import { venueName } from '../screener.js'
import { IMAGE_ACCEPT, MAX_IMAGE_SIZE, pairName, parsePairLink, tagKey, tradeRequest } from '../tradeExamples.js'
import { Button, Card, Dialog, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui.jsx'

const saveDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
const pairKey = pair => `${pair.chain}/${pair.pair_address}`
const chartLink = pair => `https://dexscreener.com/${encodeURIComponent(pair.chain)}/${encodeURIComponent(pair.pair_address)}`
const sourceName = { volume: 'Volume Screener', pinned: 'Pinned Screener', watchlist: 'Watchlist',
  discovery: 'Discovery History', streaming: 'Streaming', manual: 'Manually added' }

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

function SavedField({ label, saved, onSave, limit, multiline = false, placeholder, draftKey }) {
  const [draft, setDraft] = useState(() => preference(draftKey, saved))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const saveRef = useRef(onSave)
  saveRef.current = onSave
  const active = useRef(false)
  const request = useRef(false)
  useEffect(() => { active.current = true; return () => { active.current = false } }, [])
  const Input = multiline ? 'textarea' : 'input'
  const changed = draft !== saved

  async function save(value) {
    if (request.current || value === saved) return
    request.current = true
    setBusy(true); setError('')
    try {
      const normalized = await saveRef.current(value)
      if (preference(draftKey, null) === value) writePreference(draftKey, null)
      if (active.current) setDraft(current => current === value ? normalized : current)
    } catch (err) {
      if (active.current) setError(err.message)
    } finally {
      request.current = false
      if (active.current) setBusy(false)
    }
  }
  useEffect(() => {
    if (!changed || busy || error) return
    const timer = setTimeout(() => save(draft), 700)
    return () => clearTimeout(timer)
  }, [draft, changed, busy, error])

  return <form className="trade-saved-field" onSubmit={event => { event.preventDefault(); save(draft) }}>
    <label className="trade-field">{label}<Input value={draft} maxLength={limit}
      placeholder={placeholder} onChange={event => {
        const value = event.target.value
        writePreference(draftKey, value === saved ? null : value)
        setDraft(value); setError('')
      }} /></label>
    <span className="review-save-status" role="status">{busy ? 'Saving…' : error ? 'Save failed' : changed ? 'Pending save' : 'Saved'}</span>
    {error && <Button variant="stone" size="sm" type="submit" disabled={busy}>Retry save</Button>}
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

function ScreenshotPanel({ api, example, onImage, onRemove, onOrder, initial, onInitial, initialLocation, mobileDetail, busy, setBusy }) {
  const [activeId, setActiveId] = useState(initialLocation?.imageId ?? null)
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
  const activeIndex = example.images.findIndex(image => image.id === active?.id)

  async function reorder(offset) {
    if (busy || !active) return
    const target = activeIndex + offset
    if (target < 0 || target >= example.images.length) return
    const ids = example.images.map(image => image.id)
    const moved = ids.splice(activeIndex, 1)[0]
    ids.splice(target, 0, moved)
    setBusy(true); setError('')
    try {
      const updated = await tradeRequest(api, `/${example.id}/image-order`, { method: 'PATCH', data: { ids } })
      onOrder(updated.images)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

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
        || (active && !event.target.closest?.('.chart-viewport'))
        || (!mobileDetail && window.matchMedia('(max-width: 760px)').matches)) return
      const files = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith('image/'))
      if (files.length) { event.preventDefault(); upload(files) }
    }
    window.addEventListener('paste', paste)
    return () => window.removeEventListener('paste', paste)
  })

  async function remove() {
    if (!active || busy || !window.confirm('Remove this screenshot and its chart comments?')) return
    setBusy(true)
    setError('')
    try {
      await tradeRequest(api, `${endpoint}/${active.id}`, { method: 'DELETE' })
      onRemove(active.id)
      setActiveId(null)
      setStatus('Screenshot removed.')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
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
    {active ? <ChartViewer api={api} exampleId={example.id} image={active} title={pairName(example)}
      initialComment={initialLocation?.imageId === active.id ? initialLocation?.commentId : null}
      onPrevious={activeIndex > 0 ? () => setActiveId(example.images[activeIndex - 1].id) : undefined}
      onNext={activeIndex + 1 < example.images.length ? () => setActiveId(example.images[activeIndex + 1].id) : undefined}
      onRemove={remove} afterImage={<>
        <div className="trade-thumbnails" aria-label="Choose a screenshot">
          {example.images.map((image, index) => <button key={image.id} type="button" className="trade-thumbnail"
            aria-label={`Screenshot ${index + 1}${image.caption ? `: ${image.caption}` : ''}`}
            title={`Added ${saveDate.format(image.added_at)}`} aria-pressed={image.id === active.id} onClick={() => setActiveId(image.id)}>
            <img loading="lazy" src={imageUrl(image) + '/thumbnail'} alt="" />
          </button>)}
          <Button variant="stone" size="sm" type="button" onClick={() => input.current.click()} disabled={busy}>+ Add screenshots</Button>
        </div>
        <div className="trade-caption-row">
          <SavedField key={active.id} label="Caption" placeholder="What does this chart show?" limit={240} saved={active.caption}
            draftKey={`chainideas.caption.${active.id}`} onSave={async caption => {
              const image = await tradeRequest(api, `${endpoint}/${active.id}`, { method: 'PATCH', data: { caption } })
              onImage(image)
              return image.caption
            }} />
          {example.images.length > 1 && <>
            <Button size="sm" disabled={busy || activeIndex === 0} onClick={() => reorder(-1)}>Move earlier</Button>
            <Button size="sm" disabled={busy || activeIndex === example.images.length - 1} onClick={() => reorder(1)}>Move later</Button>
          </>}
          <button className="trade-quiet" type="button" disabled={busy} onClick={remove}>Remove screenshot</button>
        </div>
      </>} /> : <div className="trade-drop">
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

function ExampleDetail({ api, id, tags, onSummary, onDelete, onBack, mobileDetail, staged, onConsume,
  initialLocation, collections, allExamples, onSelect, version }) {
  const [example, setExample] = useState(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [busy, setBusy] = useState(false)
  const [flagPending, setFlagPending] = useState(false)
  const viewPair = useTriage()?.viewPair
  const viewedId = useRef(null)
  useEffect(() => {
    if (example && viewedId.current !== example.id) {
      viewedId.current = example.id
      viewPair?.(example, example.id)
    }
  }, [example, viewPair])
  useEffect(() => {
    const abort = new AbortController()
    tradeRequest(api, `/${id}`, { signal: abort.signal }).then(setExample).catch(err => {
      if (!abort.signal.aborted) setError(err.message)
    })
    return () => abort.abort()
  }, [api, id, retry, version])
  function editImage(image, removedId) {
    setExample(previous => {
      const images = removedId ? previous.images.filter(item => item.id !== removedId)
        : previous.images.some(item => item.id === image.id)
          ? previous.images.map(item => item.id === image.id ? image : item)
          : [...previous.images, image]
      return { ...previous, images, image_count: images.length, cover_id: images[0]?.id ?? null }
    })
  }
  useEffect(() => { if (example) onSummary(example) }, [example, onSummary])

  async function patch(data) {
    const updated = await tradeRequest(api, `/${id}`, { method: 'PATCH', data })
    setExample(previous => ({
      ...previous, ...Object.fromEntries(Object.keys(data).map(key => {
        const field = key === 'reviewed' ? 'reviewed_at' : key
        return [field, updated[field]]
      })),
    }))
    return updated
  }

  async function changeFlags(data) {
    if (flagPending) return
    setFlagPending(true); setError('')
    try { await patch(data) } catch (err) { setError(err.message) } finally { setFlagPending(false) }
  }
  const related = example ? allExamples.filter(item => item.id !== id && (
    item.tags.some(tag => example.tags.some(existing => tagKey(existing) === tagKey(tag))) ||
    item.collections.some(collection => example.collections.includes(collection) && collections.some(item => item.id === collection))
  )).slice(0, 6) : []
  return <Card as="section" className="trade-detail" aria-label="Trade example detail">
    <div className="trade-mobile-back"><Button variant="stone" size="sm" onClick={onBack}>← Saved pairs</Button></div>
    {!example ? <div className="trade-empty">
      {error ? <><ErrorText error={error} /><Button variant="stone" size="sm" onClick={() => { setError(''); setRetry(value => value + 1) }}>Retry</Button></>
        : <p role="status">Loading example…</p>}
    </div> : <>
      <ScreenshotPanel api={api} example={example} initial={staged} onInitial={onConsume} mobileDetail={mobileDetail}
        busy={busy} setBusy={setBusy} initialLocation={initialLocation}
        onImage={image => editImage(image)} onRemove={imageId => editImage(null, imageId)}
        onOrder={images => setExample(previous => ({ ...previous, images, cover_id: images[0]?.id ?? null }))} />
      <header className="trade-detail-heading">
        <div><h2>{pairName(example)}</h2>
          <p>{[example.name !== example.symbol && example.name, example.chain.toUpperCase(), example.dex_id && venueName(example.dex_id)].filter(Boolean).join(' · ')}</p>
        </div>
        <a href={chartLink(example)} target="_blank" rel="noreferrer" className="dex-link">Open DEX Screener ↗</a>
      </header>
      <Tags tags={example.tags} suggestions={tags} onChange={next => patch({ tags: next })} />
      <div className="trade-example-meta">
        <div className="review-example-actions">
          <Button size="sm" aria-pressed={example.favorite} disabled={flagPending}
            onClick={() => changeFlags({ favorite: !example.favorite })}>{example.favorite ? '★ Favorite' : '☆ Favorite'}</Button>
          <Button size="sm" aria-pressed={Boolean(example.reviewed_at)} disabled={flagPending}
            onClick={() => changeFlags({ reviewed: !example.reviewed_at })}>{example.reviewed_at ? 'Reviewed' : 'Mark reviewed'}</Button>
          {collections.length > 0 && <details className="review-filter-options"><summary>Collections ({example.collections.filter(id => collections.some(item => item.id === id)).length})</summary>
            {collections.map(collection => <label key={collection.id}>
              <input type="checkbox" checked={example.collections.includes(collection.id)} disabled={flagPending}
                onChange={event => {
                  const existing = example.collections.filter(id => collections.some(item => item.id === id))
                  changeFlags({ collections: event.target.checked ? [...existing, collection.id] : existing.filter(id => id !== collection.id) })
                }} />{collection.name}
            </label>)}</details>}
        </div>
        <SavedField label="Notes" draftKey={`chainideas.example-note.${id}`} placeholder="Add context for this trade…" limit={5000} multiline saved={example.notes}
          onSave={async notes => (await patch({ notes })).notes} />
        {related.length > 0 && <div className="review-example-actions"><span>Related examples</span>
          {related.map(item => <Button size="sm" key={item.id} onClick={() => onSelect(item.id)}>{pairName(item)} · {item.chain}</Button>)}
        </div>}
      </div>
      <footer className="trade-detail-footer">
        <span>Saved {saveDate.format(example.saved_at)}{sourceName[example.source] && ` · ${sourceName[example.source]}`}</span>
        <button className="trade-quiet" type="button" disabled={busy} onClick={async () => {
          if (!window.confirm(`Remove ${pairName(example)} and its screenshots and chart comments from Trade Examples?`)) return
          try { await tradeRequest(api, `/${id}`, { method: 'DELETE' }); onDelete(id) }
          catch (err) { setError(err.message) }
        }}>Remove example</button>
      </footer>
      <ErrorText error={error} />
    </>}
  </Card>
}

export default function TradeExamples({ api, initialId, initialLocation, preview }) {
  const [examples, setExamples] = useState(null)
  const [selected, setSelected] = useState(initialId)
  const [mobileDetail, setMobileDetail] = useState(Boolean(initialId))
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  const [search, setSearch] = useState('')
  const [filters, setFilters] = useState([])
  const [collection, setCollection] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [layout, setLayout] = useState(() => preference('chainideas.review-layout', 'table'))
  const [collections, setCollections] = useState([])
  const [marked, setMarked] = useState([])
  const [compare, setCompare] = useState(false)
  const [managing, setManaging] = useState(false)
  const [version, setVersion] = useState(0)
  const [exporting, setExporting] = useState(false)
  const [limit, setLimit] = useState(50)
  const [libraryWidth, setLibraryWidth] = useState(() => preference('chainideas.review-width', 330))
  const shell = useRef(null)
  const [picker, setPicker] = useState(null)
  const [staged, setStaged] = useState(null)
  const uploadFirst = useRef(null)
  useEffect(() => {
    if (preview) { setExamples([]); return }
    const abort = new AbortController()
    tradeRequest(api, '/library/collections', { signal: abort.signal }).then(data => setCollections(data.collections))
      .catch(err => { if (!abort.signal.aborted) setError(err.message) })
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
  useEffect(() => { writePreference('chainideas.review-layout', layout) }, [layout])
  useEffect(() => { writePreference('chainideas.review-width', libraryWidth) }, [libraryWidth])
  function resizeLibrary(width) {
    setLibraryWidth(Math.max(220, Math.min(width, 600, shell.current.clientWidth - 340)))
  }
  useEffect(() => { if (collection && !collections.some(item => item.id === Number(collection))) setCollection('') }, [collections, collection])
  const activeFilters = filters.filter(filter => tags.some(tag => tagKey(tag) === filter))
  const rows = (examples || []).filter(example => {
    const term = tagKey(search)
    return activeFilters.every(filter => example.tags.some(tag => tagKey(tag) === filter)) &&
      (!collection || example.collections.includes(Number(collection))) &&
      (statusFilter !== 'favorite' || example.favorite) && (statusFilter !== 'queue' || !example.reviewed_at) &&
      (statusFilter !== 'reviewed' || Boolean(example.reviewed_at)) && (!term || [example.symbol, example.name, example.chain, example.dex_id, example.pair_address,
        example.token_address, ...example.tags].some(value => value?.toLowerCase().includes(term)))
  })
  const visible = rows.slice(0, limit)
  const selectedIds = marked.filter(id => rows.some(example => example.id === id))
  function mark(id) { setMarked(previous => previous.includes(id) ? previous.filter(value => value !== id) : [...previous, id]) }
  async function exportSelection() {
    setExporting(true); setError('')
    try { await downloadExamples(api, selectedIds) } catch (err) { setError(err.message) } finally { setExporting(false) }
  }
  function select(id) {
    setSelected(id)
    setMobileDetail(true)
  }
  return <section ref={shell} className="trade-examples" style={{ '--review-list-width': `${libraryWidth}px` }} data-mobile-detail={mobileDetail || undefined} aria-label="Trade Examples">
    <Card as="section" className="trade-library" aria-labelledby="trade-library-title">
      <div className="trade-library-heading">
        <div><h2 id="trade-library-title">Saved pairs</h2><span>{examples?.length ?? 0} saved</span></div>
        <Button variant="stone" size="sm" onClick={() => setPicker([])} disabled={preview || !examples}>+ Add pair</Button>
      </div>
      <div className="trade-filters">
        <label className="trade-field"><span className="sr-only">Search saved pairs</span><input type="search"
          placeholder="Search pairs or tags" value={search} onChange={event => setSearch(event.target.value)} /></label>
        <select aria-label="Filter by review status" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
          <option value="">All examples</option><option value="queue">To review</option><option value="reviewed">Reviewed</option><option value="favorite">Favorites</option>
        </select>
        <select aria-label="Filter by collection" value={collection} onChange={event => setCollection(event.target.value)}>
          <option value="">All collections</option>
          {collections.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <details className="review-filter-options">
          <summary>{activeFilters.length ? `${activeFilters.length} tags selected` : 'All tags'}</summary>
          {tags.map(tag => <label key={tagKey(tag)}><input type="checkbox" checked={filters.includes(tagKey(tag))}
            onChange={event => setFilters(previous => event.target.checked ? [...previous, tagKey(tag)] : previous.filter(item => item !== tagKey(tag)))} />{tag}</label>)}
          {!tags.length && <span>No tags yet</span>}
        </details>
      </div>
      <div className="review-library-actions">
        <Button size="sm" aria-pressed={layout === 'table'} onClick={() => setLayout('table')}>Table</Button>
        <Button size="sm" aria-pressed={layout === 'gallery'} onClick={() => setLayout('gallery')}>Gallery</Button>
        <Button size="sm" disabled={preview} onClick={() => setManaging(true)}>Organize</Button>
        {selectedIds.length > 0 && <>
          <Button size="sm" disabled={selectedIds.length < 2 || selectedIds.length > 6} onClick={() => setCompare(true)}>Compare ({selectedIds.length})</Button>
          <Button size="sm" disabled={exporting || selectedIds.length > 50} onClick={exportSelection}>{exporting ? 'Exporting…' : 'Export ZIP'}</Button>
          <button type="button" className="trade-quiet" onClick={() => setMarked([])}>Clear selection</button>
        </>}
      </div>
      {error && <div className="trade-empty"><ErrorText error={error} />
        <Button variant="stone" size="sm" onClick={() => { setError(''); setReload(value => value + 1) }}>Retry</Button></div>}
      {!examples && !error && <div className="trade-empty" role="status">Loading saved pairs…</div>}
      {examples?.length > 0 && <div className="trade-library-scroll">
        {layout === 'gallery' ? <div className="review-gallery">
          {visible.map(example => <article className="review-gallery-card" key={example.id} data-active={selected === example.id || undefined}>
            <button type="button" onClick={() => select(example.id)}>
              {example.cover_id ? <img loading="lazy" alt="" src={`${api}/api/trade-examples/${example.id}/images/${example.cover_id}/thumbnail`} />
                : <span className="review-gallery-empty">No chart</span>}
              <strong>{example.favorite ? '★ ' : ''}{pairName(example)}</strong>
              <small>{example.chain} · {example.image_count} charts{example.tags.length ? ` · ${example.tags.join(', ')}` : ''}</small>
            </button>
            <label><input type="checkbox" checked={marked.includes(example.id)} onChange={() => mark(example.id)}
              aria-label={`Select ${pairName(example)} for comparison or export`} /> Select</label>
          </article>)}
        </div> : <Table className="trade-table">
          <TableHeader><TableRow><TableHead scope="col" className="review-selection-column"><span className="sr-only">Select</span></TableHead><TableHead scope="col">Pair</TableHead><TableHead scope="col">Charts</TableHead><TableHead scope="col">Saved</TableHead></TableRow></TableHeader>
          <TableBody>{visible.map(example => <TableRow key={example.id} data-active={selected === example.id || undefined}
            onClick={event => { if (!event.target.closest('input')) select(example.id) }}>
            <TableCell><input type="checkbox" checked={marked.includes(example.id)} onChange={() => mark(example.id)}
              aria-label={`Select ${pairName(example)} for comparison or export`} /></TableCell>
            <TableCell><button className="trade-pair-button" type="button"
              aria-current={selected === example.id || undefined} aria-label={`${pairName(example)}, ${example.chain}, ${example.pair_address}`}>
              <strong>{example.favorite ? '★ ' : ''}{pairName(example)}</strong>
              <span>{example.chain}{example.dex_id && ` · ${venueName(example.dex_id)}`}</span>
            </button>
              {example.tags.length > 0 && <div className="trade-row-tags">{example.tags.map(tag => <span key={tagKey(tag)}>{tag}</span>)}</div>}
            </TableCell>
            <TableCell>{example.image_count}</TableCell>
            <TableCell title={saveDate.format(example.saved_at)}>{new Date(example.saved_at).toDateString() === new Date().toDateString()
              ? addedTime(new Date(example.saved_at)) : saveDate.format(example.saved_at).replace(/, \d{4}$/, '')}</TableCell>
          </TableRow>)}</TableBody>
        </Table>}
        {visible.length < rows.length && <Button size="sm" onClick={() => setLimit(value => value + 50)}>Show more</Button>}
        {rows.length === 0 && <div className="trade-empty">No saved pairs match these filters.</div>}
      </div>}
      {examples?.length === 0 && <div className="trade-empty">
        <strong>No saved pairs yet</strong>
        <p>Add a pair here or use the three-dot menu on a scanner row.</p>
        <Button variant="stone" size="sm" disabled={preview} onClick={() => uploadFirst.current.click()}>Upload screenshots first</Button>
      </div>}
    </Card>
    <div className="review-divider" role="separator" aria-orientation="vertical" tabIndex={0} aria-label="Resize saved pairs pane"
      aria-valuenow={libraryWidth} aria-valuemin={220} aria-valuemax={600}
      onPointerDown={event => {
        if (event.button !== 0) return
        event.preventDefault()
        event.currentTarget.setPointerCapture(event.pointerId)
      }} onPointerMove={event => {
        if (event.currentTarget.hasPointerCapture(event.pointerId)) resizeLibrary(event.clientX - shell.current.getBoundingClientRect().left)
      }} onKeyDown={event => {
        if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return
        event.preventDefault()
        resizeLibrary(libraryWidth + (event.key === 'ArrowLeft' ? -16 : 16))
      }} />
    {selected ? <ExampleDetail key={selected} id={selected} api={api} tags={tags} onSummary={refreshSummary}
      collections={collections} allExamples={examples || []} onSelect={select} version={version}
      initialLocation={initialId === selected ? initialLocation : null}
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
    {managing && <ManageLibrary api={api} tags={tags} collections={collections} onCollections={setCollections}
      onTags={items => { setExamples(items); setVersion(value => value + 1) }} onClose={() => setManaging(false)} />}
    {compare && <CompareExamples api={api} ids={selectedIds} onClose={() => { setCompare(false); setVersion(value => value + 1) }} />}
    {picker && <PairPicker api={api} files={picker} onClose={() => setPicker(null)} onPick={async (pair, files) => {
      const { example } = await tradeRequest(api, '', { method: 'POST', data: { chain: pair.chain, pair_address: pair.pair_address, source: 'manual' } })
      refreshSummary(example)
      setSearch('')
      setFilters([]); setCollection(''); setStatusFilter('')
      select(example.id)
      setPicker(null)
      if (files.length) setStaged({ id: example.id, files })
    }} />}
  </section>
}
