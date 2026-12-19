import React, { useEffect, useState } from 'react'
import { pairName, tradeRequest } from '../tradeExamples.js'
import ChartViewer from './ChartViewer.jsx'
import { Button, Dialog } from './ui.jsx'

export async function downloadExamples(api, ids) {
  const response = await fetch(`${api}/api/trade-examples/library/export`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids }),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(error?.detail || 'Could not export examples.')
  }
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = 'chainideas-examples.zip'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 30_000)
}

export function ManageLibrary({ api, collections, tags, onCollections, onTags, onClose }) {
  const [collectionId, setCollectionId] = useState('')
  const [name, setName] = useState('')
  const [tag, setTag] = useState('')
  const [replacement, setReplacement] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function action(run) {
    if (busy) return
    setBusy(true); setError('')
    try { await run() } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  async function saveCollection() {
    const id = Number(collectionId)
    const result = await tradeRequest(api, '/library/collections' + (id ? `/${id}` : ''), {
      method: id ? 'PATCH' : 'POST', data: { name },
    })
    onCollections(items => [...items.filter(item => item.id !== result.id), result].sort((a, b) => a.name.localeCompare(b.name)))
    setName(''); setCollectionId('')
  }
  async function deleteCollection() {
    const id = Number(collectionId)
    if (!window.confirm('Delete this collection? The saved pairs and screenshots will stay in your library.')) return
    await tradeRequest(api, `/library/collections/${id}`, { method: 'DELETE' })
    onCollections(items => items.filter(item => item.id !== id))
    setName(''); setCollectionId('')
  }
  async function saveTag(remove) {
    if (remove && !window.confirm(`Remove the “${tag}” tag from all examples?`)) return
    if (!remove && tags.some(item => item.toLowerCase() === replacement.trim().toLowerCase() && item !== tag)
      && !window.confirm(`Merge “${tag}” into “${replacement.trim()}”?`)) return
    const result = await tradeRequest(api, '/library/tags', {
      method: 'PATCH', data: { name: tag, replacement: remove ? '' : replacement },
    })
    onTags(result.examples)
    setTag(''); setReplacement('')
  }
  return <Dialog title="Collections and tags" onClose={onClose}>
    <form className="triage-form" onSubmit={event => { event.preventDefault(); action(saveCollection) }}>
      <label className="trade-field">Collection<select value={collectionId} onChange={event => {
        setCollectionId(event.target.value)
        setName(collections.find(item => item.id === Number(event.target.value))?.name || '')
      }}>
        <option value="">New collection</option>
        {collections.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label className="trade-field">Collection name<input required maxLength={60} value={name} onChange={event => setName(event.target.value)} /></label>
      <div><Button size="sm" type="submit" disabled={busy || !name.trim()}>{collectionId ? 'Rename collection' : 'Create collection'}</Button>
        {collectionId && <Button size="sm" type="button" disabled={busy} onClick={() => action(deleteCollection)}>Delete collection</Button>}</div>
    </form>
    <form className="triage-form" onSubmit={event => { event.preventDefault(); action(() => saveTag(false)) }}>
      <label className="trade-field">Tag<select value={tag} onChange={event => setTag(event.target.value)}>
        <option value="">Choose a tag</option>
        {tags.map(item => <option key={item}>{item}</option>)}
      </select></label>
      {tag && <>
        <label className="trade-field">New or existing tag name<input required maxLength={32} value={replacement}
          onChange={event => setReplacement(event.target.value)} /></label>
        <div><Button size="sm" type="submit" disabled={busy || !replacement.trim()}>Rename or merge</Button>
          <Button size="sm" type="button" disabled={busy} onClick={() => action(() => saveTag(true))}>Delete tag</Button></div>
      </>}
    </form>
    {error && <p className="trade-error" role="alert">{error}</p>}
  </Dialog>
}

function ComparedExample({ api, id }) {
  const [example, setExample] = useState(null)
  const [selected, setSelected] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const abort = new AbortController()
    tradeRequest(api, `/${id}`, { signal: abort.signal }).then(setExample).catch(err => {
      if (!abort.signal.aborted) setError(err.message)
    })
    return () => abort.abort()
  }, [api, id])
  if (!example) return <section aria-busy={!error}>{error || 'Loading example…'}</section>
  const active = example.images.find(image => image.id === selected) || example.images[0]
  const index = example.images.indexOf(active)
  return <section className="compared-example">
    <h3>{pairName(example)} <small>{example.chain}</small></h3>
    {example.images.length > 1 && <label className="trade-field">Screenshot
      <select value={active.id} onChange={event => setSelected(Number(event.target.value))}>
        {example.images.map((image, index) => <option key={image.id} value={image.id}>{image.caption || `Chart ${index + 1}`}</option>)}
      </select></label>}
    {active ? <ChartViewer api={api} exampleId={id} image={active} title={pairName(example)}
      positionLabel={example.images.length > 1 ? (index + 1) + ' / ' + example.images.length : ''}
      onPrevious={index > 0 ? () => setSelected(example.images[index - 1].id) : undefined}
      onNext={index + 1 < example.images.length ? () => setSelected(example.images[index + 1].id) : undefined} />
      : <p>No screenshots saved.</p>}
    {example.notes && <p className="review-notes">{example.notes}</p>}
  </section>
}

export function CompareExamples({ api, ids, onClose }) {
  return <Dialog title="Compare chart examples" onClose={onClose} className="review-compare">
    <div className="review-comparison-grid">{ids.map(id => <ComparedExample api={api} id={id} key={id} />)}</div>
  </Dialog>
}
