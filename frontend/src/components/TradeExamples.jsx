import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import SavedPairs from './SavedPairs.jsx'
import Icon from './Icon.jsx'
import { Tool, Popup, Divider, anchor } from './ReviewControls.jsx'
import ChartViewer from './ChartViewer.jsx'
import { useTriage } from './DiscoveryTools.jsx'
import { CompareExamples, ManageLibrary, downloadExamples } from './ReviewLibrary.jsx'
import { preference, writePreference } from '../triage.js'
import { venueName } from '../screener.js'
import { IMAGE_ACCEPT, MAX_IMAGE_SIZE, libraryRows, selectedImage, pairName, parsePairLink, tagKey, tradeRequest } from '../tradeExamples.js'
import { Button, Card, Dialog } from './ui.jsx'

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
    <label className="trade-field"><span className="sr-only">{label}</span><Input value={draft} maxLength={limit}
      onBlur={() => save(draft)}
      placeholder={placeholder} onChange={event => {
        const value = event.target.value
        writePreference(draftKey, value === saved && !request.current ? null : value)
        setDraft(value); setError('')
      }} /></label>
    <span className="review-save-status" role="status">{busy ? 'Saving…' : error ? 'Save failed' : changed ? 'Pending save' : draft ? 'Saved' : ''}</span>
    {error && <Button variant="stone" size="sm" type="submit" disabled={busy}>Retry save</Button>}
    <ErrorText error={error} />
  </form>
}

function Tags({ tags, suggestions, onChange, draftKey }) {
  const [draft, setDraft] = useState(() => preference(draftKey, ''))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const id = useId()
  const keys = new Set(tags.map(tagKey))
  const canAdd = Boolean(tagKey(draft)) && !keys.has(tagKey(draft)) && tags.length < 12
  async function update(next, clear = false) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await onChange(next); if (clear) { setDraft(''); writePreference(draftKey, null) } }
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
        placeholder="e.g. Breakout" onChange={event => {
          setDraft(event.target.value); writePreference(draftKey, event.target.value)
        }} /></label>
      <datalist id={id}>{suggestions.filter(tag => !keys.has(tagKey(tag))).map(tag => <option key={tagKey(tag)} value={tag} />)}</datalist>
      <Button size="sm" variant="stone" type="submit" disabled={busy || !canAdd}>Add</Button>
    </form>}
    <ErrorText error={error} />
  </section>
}

function ScreenshotPanel({ api, example, onImage, onRemove, onOrder, initial, onInitial, initialLocation, mobileDetail, busy, setBusy, commentHost, revealComments, version }) {
  const imageKey = 'chainideas.review-image.' + example.id
  const [activeId, setActiveId] = useState(() => initialLocation?.imageId ?? preference(imageKey, null))
  const strip = useRef(null)
  const [dragging, setDragging] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [retry, setRetry] = useState([])
  const input = useRef(null)
  const uploading = useRef(false)
  const dragCount = useRef(0)
  const active = selectedImage(example.images, activeId)
  useEffect(() => {
    writePreference(imageKey, active?.id ?? null)
    strip.current?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  }, [active?.id, imageKey])
  useEffect(() => {
    if (!status || busy) return
    const timer = setTimeout(() => setStatus(''), 2500)
    return () => clearTimeout(timer)
  }, [status, busy])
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
      onRemove={remove} version={version} commentHost={commentHost} revealComments={revealComments}
      positionLabel={example.images.length > 1 ? (activeIndex + 1) + ' / ' + example.images.length : ''}
      menuActions={close => example.images.length > 1 && <>
        <Button size="sm" disabled={busy || activeIndex === 0} onClick={() => { close(); reorder(-1) }}>Move earlier</Button>
        <Button size="sm" disabled={busy || activeIndex === example.images.length - 1} onClick={() => { close(); reorder(1) }}>Move later</Button>
      </>}
      afterImage={openMenu => <div className="chart-filmstrip">
        <div ref={strip} className="trade-thumbnails" aria-label="Choose a screenshot">
          {example.images.map((image, index) => <button key={image.id} type="button" className="trade-thumbnail"
            aria-label={`Screenshot ${index + 1}${image.caption ? `: ${image.caption}` : ''}`}
            onContextMenu={event => {
              event.preventDefault()
              setActiveId(image.id)
              openMenu({ imageId: image.id, clientX: event.clientX, clientY: event.clientY })
            }}
            title={`Added ${saveDate.format(image.added_at)}`} aria-pressed={image.id === active.id} onClick={() => setActiveId(image.id)}>
            <img loading="lazy" src={imageUrl(image) + '/thumbnail'} alt="" />
          </button>)}
          <Button variant="stone" size="sm" type="button" onClick={() => input.current.click()} disabled={busy} title="Add screenshots" aria-label="Add screenshots"><Icon name="plus" /></Button>
        </div>
        <div className="trade-caption-row">
          <SavedField key={active.id} label="Caption" placeholder="Add caption…" limit={240} saved={active.caption}
            draftKey={`chainideas.caption.${active.id}`} onSave={async caption => {
              const image = await tradeRequest(api, `${endpoint}/${active.id}`, { method: 'PATCH', data: { caption } })
              onImage(image)
              return image.caption
            }} />
        </div>
      </div>} /> : <div className="trade-drop">
      <Button variant="stone" type="button" onClick={() => input.current.click()} disabled={busy}>+ Add screenshots</Button>
      <span>Drop files here or paste a screenshot.</span>
      <small>PNG, JPEG, or WebP · up to 8 MB each</small>
    </div>}
    {dragging && <div className="trade-drop-overlay" aria-hidden="true">Drop screenshots to upload</div>}
    {(status || error) && <div className="review-feedback">
      {status && <span role="status">{status}</span>}
      <ErrorText error={error} />
      {retry.length > 0 && <Button size="sm" variant="stone" type="button" onClick={() => upload(retry)} disabled={busy}>Retry failed uploads</Button>}
      {!busy && <Tool icon="close" label="Dismiss message" onClick={() => { setError(''); setStatus('') }} />}
    </div>}
  </section>
}

function ExampleDetail({ api, id, tags, onSummary, onBack, mobileDetail, staged, onConsume,
  initialLocation, collections, allExamples, onSelect, version, review, setReview, menuFor, openLibrary }) {
  const [commentHost, setCommentHost] = useState(null)
  const [saving, setSaving] = useState('')
  const [menu, setMenu] = useState(null)
  function showTab(tab) { setReview(previous => ({ ...previous, tab, collapsed: false })) }
  const { tab, collapsed } = review
  const panel = useRef(null)
  const [maxHeight, setMaxHeight] = useState(520)
  useEffect(() => {
    const observer = new ResizeObserver(entries => setMaxHeight(Math.min(520, Math.max(105, Math.floor(entries[0].contentRect.height * .52)))))
    observer.observe(panel.current)
    return () => observer.disconnect()
  }, [])
  const height = Math.min(review.height ?? Math.max(130, Math.min(164, Math.round(maxHeight * .39))), maxHeight)
  useEffect(() => {
    if (saving !== 'Saved') return
    const timer = setTimeout(() => setSaving(''), 2000)
    return () => clearTimeout(timer)
  }, [saving])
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
    setSaving('Saving…')
    let updated
    try {
      updated = await tradeRequest(api, `/${id}`, { method: 'PATCH', data })
      setSaving('Saved')
      if (data.tags || data.collections || data.favorite !== undefined || data.reviewed !== undefined) onSummary(updated)
    } catch (err) {
      setSaving('Save failed')
      throw err
    }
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
  return <Card as="section" ref={panel} className="trade-detail" aria-label="Trade example detail"
    data-folded={collapsed || undefined} style={{ '--details-height': height + 'px' }}>
    <div className="trade-mobile-back"><Button variant="stone" size="sm" onClick={onBack}>← Saved pairs</Button></div>
    {!example ? <div className="trade-empty">
      {error ? <><ErrorText error={error} /><Button variant="stone" size="sm" onClick={() => { setError(''); setRetry(value => value + 1) }}>Retry</Button></>
        : <p role="status">Loading example…</p>}
    </div> : <>
      <ScreenshotPanel api={api} example={example} initial={staged} onInitial={onConsume} mobileDetail={mobileDetail}
        busy={busy} setBusy={setBusy} initialLocation={initialLocation}
        onImage={image => editImage(image)} onRemove={imageId => editImage(null, imageId)}
        onOrder={images => setExample(previous => ({ ...previous, images, cover_id: images[0]?.id ?? null }))}
        version={version} commentHost={commentHost} revealComments={() => showTab('Comments')} />
      {!collapsed && <Divider horizontal label="Resize review details" min={105} max={maxHeight} value={height}
        onReset={() => setReview({ ...review, height: null })}
        onChange={height => setReview({ ...review, height })} />}
      <section className="review-details" aria-label="Review details">
        <header className="review-heading">
          <div className="review-identity">
            <h2 title={example.name || pairName(example)}>{pairName(example)}</h2>
            <span>{[example.chain.toUpperCase(), example.dex_id && venueName(example.dex_id)].filter(Boolean).join(' · ')}</span>
            <Tool icon="star" label="Favorite" aria-pressed={example.favorite} disabled={flagPending}
              onClick={() => changeFlags({ favorite: !example.favorite })} />
            <a href={chartLink(example)} target="_blank" rel="noreferrer" title="Open DEX Screener" aria-label="Open DEX Screener"><Icon name="external" /></a>
          </div>
          <div className="review-tabs" role="group" aria-label="Review sections">
            {['Comments', 'Notes', 'Details'].map(name => <button key={name} type="button" aria-pressed={!collapsed && tab === name}
              onClick={() => showTab(name)}>{name}</button>)}
          </div>
          <div className="review-heading-actions">
            <span className="review-save-status" role="status">{saving}</span>
            <Tool icon="more" label="Example actions" aria-expanded={!!menu} onClick={event => setMenu(menu ? null : anchor(event.currentTarget))} />
            <Tool icon={collapsed ? 'ascending' : 'descending'} label={collapsed ? 'Expand review' : 'Collapse review'}
              aria-expanded={!collapsed} onClick={() => setReview({ ...review, collapsed: !collapsed })} />
          </div>
          {menu && menuFor(example, menu, () => setMenu(null), busy || flagPending)}
        </header>
        <ErrorText error={error} />
        <div className="review-pane" hidden={collapsed || tab !== 'Comments'} ref={setCommentHost}>
          {!example.images.length && <p className="review-hint">Add a screenshot to pin comments to your chart.</p>}
        </div>
        <div className="review-pane" hidden={collapsed || tab !== 'Notes'}>
          <SavedField label="Notes" draftKey={`chainideas.example-note.${id}`} placeholder="Add context for this trade…" limit={5000} multiline saved={example.notes}
            onSave={async notes => (await patch({ notes })).notes} />
        </div>
        <div className="review-pane" hidden={collapsed || tab !== 'Details'}>
          <div className="review-example-actions">
            <Button size="sm" aria-pressed={Boolean(example.reviewed_at)} disabled={flagPending}
              onClick={() => changeFlags({ reviewed: !example.reviewed_at })}>{example.reviewed_at ? 'Reviewed' : 'Mark reviewed'}</Button>
            <Button size="sm" onClick={openLibrary}>Organize tags &amp; collections</Button>
            {collections.map(collection => <label key={collection.id}>
              <input type="checkbox" checked={example.collections.includes(collection.id)} disabled={flagPending}
                onChange={event => {
                  const existing = example.collections.filter(id => collections.some(item => item.id === id))
                  changeFlags({ collections: event.target.checked ? [...existing, collection.id] : existing.filter(id => id !== collection.id) })
                }} />{collection.name}
            </label>)}
          </div>
          <Tags draftKey={'chainideas.tag.' + id} tags={example.tags} suggestions={tags} onChange={next => patch({ tags: next })} />
          <dl className="review-metadata">
            <dt>Pair</dt><dd>{[example.name || example.symbol, example.chain, example.dex_id && venueName(example.dex_id)].filter(Boolean).join(' · ')}</dd>
            <dt>Saved</dt><dd>{saveDate.format(example.saved_at)} · {sourceName[example.source] || example.source}</dd>
            <dt>Pool</dt><dd>{example.pair_address}</dd>
            {example.token_address && <><dt>Token</dt><dd>{example.token_address}</dd></>}
          </dl>
          {related.length > 0 && <div className="review-example-actions"><span>Related examples</span>
            {related.map(item => <Button size="sm" key={item.id} onClick={() => onSelect(item.id)}>{pairName(item)} · {item.chain}</Button>)}
          </div>}
        </div>
      </section>
    </>}
  </Card>
}

const defaultReview = { tab: 'Comments', height: null, collapsed: false }

export default function TradeExamples({ api, initialId, initialLocation, preview }) {
  const [examples, setExamples] = useState(null)
  const [selected, setSelected] = useState(initialId)
  const [link, setLink] = useState(initialLocation)
  const [mobileDetail, setMobileDetail] = useState(Boolean(initialId))
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  const [limit, setLimit] = useState(50)
  const [saved] = useState(() => preference('chainideas.review-filters', {}))
  const [search, setSearch] = useState(saved.search || '')
  const [filters, setFilters] = useState(saved.filters || [])
  const [collection, setCollection] = useState(saved.collection || '')
  const [statusFilter, setStatusFilter] = useState(saved.statusFilter || '')
  const [sort, setSort] = useState(saved.sort || { key: 'saved_at', asc: false })
  const [review, setReview] = useState(() => preference('chainideas.details', defaultReview))
  const [collapsed, setCollapsed] = useState(() => preference('chainideas.library-folded', false))
  const [popup, setPopup] = useState(null)
  const [loadedCollections, setLoadedCollections] = useState(false)
  const [pending, setPending] = useState(false)
  useEffect(() => { writePreference('chainideas.details', review) }, [review])
  useEffect(() => { writePreference('chainideas.library-folded', collapsed) }, [collapsed])
  useEffect(() => {
    writePreference('chainideas.review-filters', { search, filters, collection, statusFilter, sort })
    setLimit(50)
  }, [search, filters, collection, statusFilter, sort])
  const [layout, setLayout] = useState(() => preference('chainideas.review-layout', 'table'))
  const [collections, setCollections] = useState([])
  const [marked, setMarked] = useState([])
  const [compare, setCompare] = useState(false)
  const [managing, setManaging] = useState(false)
  const [version, setVersion] = useState(0)
  const [exporting, setExporting] = useState(false)
  const [libraryWidth, setLibraryWidth] = useState(() => preference('chainideas.review-width', null))
  const shell = useRef(null)
  const [width, setWidth] = useState(1200)
  useEffect(() => {
    const observer = new ResizeObserver(entries => setWidth(entries[0].contentRect.width))
    observer.observe(shell.current)
    return () => observer.disconnect()
  }, [])
  const maxWidth = Math.max(248, Math.min(600, Math.round(width * .45)))
  const panelWidth = Math.min(maxWidth, Math.max(248, libraryWidth ?? Math.round(width * .24)))
  const [picker, setPicker] = useState(null)
  const [staged, setStaged] = useState(null)
  const uploadFirst = useRef(null)
  useEffect(() => {
    if (preview) { setExamples([]); return }
    const abort = new AbortController()
    tradeRequest(api, '/library/collections', { signal: abort.signal }).then(data => { setCollections(data.collections); setLoadedCollections(true) })
      .catch(err => { if (!abort.signal.aborted) setError(err.message) })
    tradeRequest(api, '', { signal: abort.signal }).then(data => {
      if (abort.signal.aborted) return
      setExamples(data.examples)
      setSelected(current => {
        if (data.examples.some(example => example.id === current)) return current
        const matching = libraryRows(data.examples, { search, filters, collection, statusFilter, sort })
        return matching.find(item => item.id === preference('chainideas.review-pair', null))?.id ?? matching[0]?.id ?? data.examples[0]?.id
      })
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
  useEffect(() => {
    if (loadedCollections && collection && !collections.some(item => item.id === Number(collection))) setCollection('')
  }, [collections, collection, loadedCollections])
  const activeFilters = useMemo(() => filters.filter(filter => tags.some(tag => tagKey(tag) === filter)), [filters, tags])
  const count = activeFilters.length + Number(!!collection) + Number(!!statusFilter)
  const rows = useMemo(() => libraryRows(examples || [], { search, filters: activeFilters, collection, statusFilter, sort }),
    [examples, search, activeFilters, collection, statusFilter, sort])
  function clear() { setFilters([]); setCollection(''); setStatusFilter('') }
  function toggle(kind, button) {
    setPopup(popup?.kind === kind ? null : { kind, ...anchor(button) })
  }
  function resetLayout() {
    setLibraryWidth(null); setCollapsed(false); setReview(defaultReview); setPopup(null)
  }
  const selectedIds = marked.filter(id => rows.some(example => example.id === id))
  function mark(id) { setMarked(previous => previous.includes(id) ? previous.filter(value => value !== id) : [...previous, id]) }
  async function exportSelection(ids) {
    setExporting(true); setError('')
    try { await downloadExamples(api, ids) }
    catch (err) { setError(err.message); setCollapsed(false); setMobileDetail(false) }
    finally { setExporting(false) }
  }
  function select(id) {
    if (id !== selected) setLink(null)
    writePreference('chainideas.review-pair', id)
    setSelected(id)
    setMobileDetail(true)
  }
  async function changeExample(example, data) {
    if (pending) return
    if (!data && !window.confirm(`Remove ${pairName(example)} and its screenshots and chart comments from Trade Examples?`)) return
    setPending(true); setError('')
    try {
      const result = await tradeRequest(api, '/' + example.id, data ? { method: 'PATCH', data } : { method: 'DELETE' })
      if (data) {
        refreshSummary(result)
        setVersion(value => value + 1)
      } else {
        setExamples(previous => previous.filter(item => item.id !== example.id))
        setMarked(previous => previous.filter(id => id !== example.id))
        setSelected(current => current === example.id ? rows.find(item => item.id !== example.id)?.id : current)
        setMobileDetail(false)
        setCollapsed(false)
      }
    } catch (err) { setError(err.message); setCollapsed(false); setMobileDetail(false) }
    finally { setPending(false) }
  }
  function menuFor(example, at, close, busy = false) {
    function show(tab) {
      select(example.id)
      if (tab) setReview(previous => ({ ...previous, tab, collapsed: false }))
    }
    return <Popup at={at} close={close} label="Saved pair actions">
      <strong>{pairName(example)}</strong>
      {at.kind === 'pair' && <Button onClick={() => { close(); show() }}>Open example</Button>}
      <a href={chartLink(example)} target="_blank" rel="noreferrer" onClick={close}>Open DEX Screener ↗</a>
      <Button onClick={() => { close(); show('Notes') }}>Edit notes</Button>
      <Button onClick={() => { close(); show('Details') }}>Tags &amp; collections</Button>
      <Button disabled={pending || busy} onClick={() => { close(); changeExample(example, { favorite: !example.favorite }) }}>
        {example.favorite ? 'Remove favorite' : 'Add favorite'}</Button>
      <Button disabled={pending || busy} onClick={() => { close(); changeExample(example, { reviewed: !example.reviewed_at }) }}>
        {example.reviewed_at ? 'Mark for review' : 'Mark reviewed'}</Button>
      <Button disabled={exporting} onClick={() => { close(); exportSelection([example.id]) }}>Export example</Button>
      <button className="trade-quiet" disabled={pending || busy} onClick={() => { close(); changeExample(example) }}>Remove example</button>
    </Popup>
  }
  const target = popup?.kind === 'pair' && examples?.find(item => item.id === popup.id)
  return <section ref={shell} className="trade-examples" style={{ '--review-list-width': panelWidth + 'px' }}
    data-collapsed={collapsed || undefined} data-mobile-detail={mobileDetail || undefined} aria-label="Trade Examples">
    <div className="library-rail"><Tool icon="expand" label="Expand saved pairs" onClick={() => setCollapsed(false)} /></div>
    <Card as="section" className="trade-library" aria-labelledby="trade-library-title">
      <div className="trade-library-heading">
        <Tool icon="collapse" label="Collapse saved pairs" onClick={() => setCollapsed(true)} />
        <h2 id="trade-library-title">Saved pairs <span>{examples?.length ?? 0}</span></h2>
        <Button size="sm" onClick={() => setPicker([])} disabled={preview || !examples}>+ Add pair</Button>
        <Tool icon="more" label="Library actions" aria-expanded={popup?.kind === 'library'} onClick={event => toggle('library', event.currentTarget)} />
      </div>
      <div className="library-tools">
        <label className="trade-field"><span className="sr-only">Search saved pairs</span><input type="search"
          placeholder="Pairs or tags" value={search} onChange={event => setSearch(event.target.value)} /></label>
        <Button size="sm" variant="ghost" title="Filters" aria-label={'Filters (' + count + ')'}
          aria-expanded={popup?.kind === 'filters'} onClick={event => toggle('filters', event.currentTarget)}>
          <Icon name="filters" />{count > 0 && count}
        </Button>
        <div className="review-segment">
          <Tool icon="table" label="Table" aria-pressed={layout === 'table'} onClick={() => setLayout('table')} />
          <Tool icon="gallery" label="Gallery" aria-pressed={layout === 'gallery'} onClick={() => setLayout('gallery')} />
        </div>
      </div>
      {popup?.kind === 'library' && <Popup at={popup} close={() => setPopup(null)} label="Library actions">
        <Button disabled={preview} onClick={() => { setPopup(null); setManaging(true) }}>Organize tags &amp; collections</Button>
        <Button onClick={resetLayout}>Reset layout</Button>
      </Popup>}
      {target && menuFor(target, popup, () => setPopup(null))}
      {popup?.kind === 'filters' && <Popup at={popup} close={() => setPopup(null)} className="library-filter-panel" label="Filters">
        <div><strong>Filters ({count})</strong><Button size="sm" disabled={!count} onClick={clear}>Clear filters</Button></div>
        <select aria-label="Filter by review status" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
          <option value="">All examples</option><option value="queue">To review</option><option value="reviewed">Reviewed</option><option value="favorite">Favorites</option>
        </select>
        <select aria-label="Filter by collection" value={collection} onChange={event => setCollection(event.target.value)}>
          <option value="">All collections</option>
          {collections.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <strong>Tags</strong>
          {tags.map(tag => <label key={tagKey(tag)}><input type="checkbox" checked={filters.includes(tagKey(tag))}
            onChange={event => setFilters(previous => event.target.checked ? [...previous, tagKey(tag)] : previous.filter(item => item !== tagKey(tag)))} />{tag}</label>)}
          {!tags.length && <span>No tags yet</span>}
      </Popup>}
      {selectedIds.length > 0 && <div className="review-library-actions">
          <Button size="sm" disabled={selectedIds.length < 2 || selectedIds.length > 6} onClick={() => setCompare(true)}>Compare ({selectedIds.length})</Button>
          <Button size="sm" disabled={exporting || selectedIds.length > 50} onClick={() => exportSelection(selectedIds)}>{exporting ? 'Exporting…' : 'Export ZIP'}</Button>
          <Tool icon="close" label="Clear selection" onClick={() => setMarked([])} />
      </div>}
      {error && <div className="trade-empty"><ErrorText error={error} />
        <Button variant="stone" size="sm" onClick={() => { setError(''); setReload(value => value + 1) }}>Retry</Button></div>}
      {!examples && !error && <div className="trade-empty" role="status">Loading saved pairs…</div>}
      {examples?.length > 0 && <SavedPairs {...{ rows, selected, select, mark, marked, limit, setLimit, layout, sort, setSort, api }}
        chains={new Set(examples.map(item => item.chain)).size} clear={() => { clear(); setSearch('') }}
        openMenu={(example, at) => { setLink(null); setSelected(example.id); setPopup({ ...at, kind: 'pair', id: example.id }) }} />}
      {examples?.length === 0 && <div className="trade-empty">
        <strong>No saved pairs yet</strong>
        <p>Add a pair here or use the three-dot menu on a scanner row.</p>
        <Button variant="stone" size="sm" disabled={preview} onClick={() => uploadFirst.current.click()}>Upload screenshots first</Button>
      </div>}
    </Card>
    <Divider label="Resize saved pairs pane" value={panelWidth} min={248} max={maxWidth}
      onReset={() => setLibraryWidth(null)} onChange={setLibraryWidth} />
    {selected ? <ExampleDetail key={selected} id={selected} api={api} tags={tags} onSummary={refreshSummary}
      collections={collections} allExamples={examples || []} onSelect={select} version={version}
      initialLocation={initialId === selected ? link : null}
      review={review} setReview={setReview} menuFor={menuFor} openLibrary={() => setManaging(true)}
      onBack={() => setMobileDetail(false)} mobileDetail={mobileDetail}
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
      clear()
      select(example.id)
      setPicker(null)
      if (files.length) setStaged({ id: example.id, files })
    }} />}
  </section>
}
