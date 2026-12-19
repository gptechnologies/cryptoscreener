import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { fittedImage, imagePoint, limitPan, RESET_VIEW, revealPoint, zoomAt } from '../chartViewport.js'
import { tradeRequest } from '../tradeExamples.js'
import { Button } from './ui.jsx'

const center = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y)

export default function ChartViewer({ api, exampleId, image, title, initialComment, onPrevious, onNext, onRemove, afterImage }) {
  const endpoint = `/${exampleId}/images/${image.id}`
  const url = `${api}/api/trade-examples${endpoint}`
  const viewer = useRef(null)
  const viewport = useRef(null)
  const commentList = useRef(null)
  const pointers = useRef(new Map())
  const viewRef = useRef(RESET_VIEW)
  const [view, setView] = useState(RESET_VIEW)
  const [size, setSize] = useState({ width: 0, height: 0 })
  const [full, setFull] = useState(false)
  const [comments, setComments] = useState([])
  const [selected, setSelected] = useState(null)
  const [mode, setMode] = useState('navigate')
  const [show, setShow] = useState(true)
  const [draft, setDraft] = useState(null)
  const [busy, setBusy] = useState(false)
  const busyImage = useRef(image.id)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const [menu, setMenu] = useState(null)
  const [hover, setHover] = useState(null)
  const markerMenu = useRef(null)
  const notesId = useId()
  const opened = useRef(false)
  const fit = fittedImage(size, image)
  const current = comments.find(comment => comment.id === selected)
  const activeMenuComment = comments.find(comment => comment.id === menu?.commentId)

  function apply(next) {
    viewRef.current = next
    setView(next)
  }
  function point(event) {
    const rect = viewport.current.getBoundingClientRect()
    return { x: event.clientX - rect.left - rect.width / 2, y: event.clientY - rect.top - rect.height / 2 }
  }
  function zoom(factor, at = { x: 0, y: 0 }) {
    apply(zoomAt(viewRef.current, factor, at, size, fit))
  }
  useEffect(() => {
    const node = viewport.current
    const observer = new ResizeObserver(() => setSize({ width: node.clientWidth, height: node.clientHeight }))
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  useEffect(() => { apply(limitPan(viewRef.current, size, fit)) }, [size.width, size.height, fit.width, fit.height])
  useLayoutEffect(() => {
    opened.current = false
    apply(RESET_VIEW)
    setComments([])
    setSelected(null)
    setDraft(null)
    setMenu(null)
    setHover(null)
    setMode('navigate')
    setError('')
    setCopied(false)
    busyImage.current = image.id
    setBusy(false)
  }, [image.id])
  useEffect(() => {
    const abort = new AbortController()
    tradeRequest(api, endpoint + '/comments', { signal: abort.signal }).then(result => {
      if (!abort.signal.aborted) setComments(result.comments)
    }).catch(err => { if (!abort.signal.aborted) setError(err.message) })
    return () => abort.abort()
  }, [api, endpoint])
  useEffect(() => {
    if (!opened.current && initialComment && size.width && comments.length) {
      const target = comments.find(comment => comment.id === initialComment)
      if (target) { opened.current = true; find(target) }
    }
  }, [comments, size.width, initialComment])
  useEffect(() => {
    const node = viewport.current
    function wheel(event) {
      event.preventDefault()
      zoom(Math.exp(-event.deltaY * (event.ctrlKey ? .012 : .002)), point(event))
    }
    node.addEventListener('wheel', wheel, { passive: false })
    return () => node.removeEventListener('wheel', wheel)
  }, [size.width, size.height, fit.width, fit.height])
  useEffect(() => {
    const sync = () => { if (!document.fullscreenElement) setFull(false) }
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  useEffect(() => {
    if (!menu) return
    const popup = markerMenu.current
    if (!popup) return
    const { width, height } = popup.getBoundingClientRect()
    popup.style.left = `${Math.max(8, Math.min(menu.clientX, window.innerWidth - width - 8))}px`
    popup.style.top = `${Math.max(8, Math.min(menu.clientY, window.innerHeight - height - 8))}px`
    popup.querySelector('button')?.focus({ preventScroll: true })
    function outside(event) { if (!markerMenu.current?.contains(event.target)) setMenu(null) }
    function closeOnResize() { setMenu(null) }
    window.addEventListener('pointerdown', outside)
    window.addEventListener('resize', closeOnResize)
    return () => {
      window.removeEventListener('pointerdown', outside)
      window.removeEventListener('resize', closeOnResize)
    }
  }, [menu])

  function start(event) {
    if (event.button !== 0 || event.target.closest('button, form') || mode !== 'navigate') return
    event.currentTarget.focus({ preventScroll: true })
    event.currentTarget.setPointerCapture(event.pointerId)
    pointers.current.set(event.pointerId, point(event))
  }
  function move(event) {
    const before = pointers.current.get(event.pointerId)
    if (!before) return
    const next = point(event)
    const other = [...pointers.current].find(([id]) => id !== event.pointerId)?.[1]
    const shift = { x: next.x - before.x, y: next.y - before.y }
    pointers.current.set(event.pointerId, next)
    if (other && distance(before, other) > 0) {
      apply(zoomAt(viewRef.current, distance(next, other) / distance(before, other), center(before, other), size, fit,
        { x: shift.x / 2, y: shift.y / 2 }))
    } else {
      apply(limitPan({ ...viewRef.current, x: viewRef.current.x + shift.x, y: viewRef.current.y + shift.y }, size, fit))
    }
  }
  function end(event) { pointers.current.delete(event.pointerId) }
  async function fullscreen() {
    if (full) {
      if (document.fullscreenElement === viewer.current) await document.exitFullscreen()
      setFull(false)
      return
    }
    try { await viewer.current.requestFullscreen?.() } catch {}
    setFull(true)
    viewport.current.focus({ preventScroll: true })
  }
  function find(comment) {
    setSelected(comment.id)
    setShow(true)
    apply(revealPoint(comment, viewRef.current, size, fit))
    viewport.current.focus({ preventScroll: true })
  }
  function selectMarker(comment) {
    setSelected(comment.id)
    commentList.current?.querySelector(`[data-comment="${comment.id}"]`)?.scrollIntoView({ block: 'nearest' })
  }
  function click(event) {
    if (mode === 'navigate' || busy || event.target.closest('button, form')) return
    const position = imagePoint(point(event), viewRef.current, fit)
    if (!position) return
    setError('')
    if (mode === 'move' && current) {
      save({ ...current, ...position })
      return
    }
    setDraft({ ...position, text: '' })
    setShow(true)
  }
  function context(event, commentId = null) {
    if (event.target.closest('form')) return
    event.preventDefault()
    const position = imagePoint(point(event), viewRef.current, fit)
    if (commentId || position) {
      setMenu({ commentId, position, clientX: event.clientX, clientY: event.clientY })
      if (commentId) setSelected(commentId)
    }
  }
  async function save(comment) {
    if (busy || !comment.text.trim()) return
    setError('')
    setBusy(true)
    try {
      const result = await tradeRequest(api, endpoint + '/comments' + (comment.id ? `/${comment.id}` : ''), {
        method: comment.id ? 'PATCH' : 'POST', data: { x: comment.x, y: comment.y, text: comment.text },
      })
      if (busyImage.current !== image.id) return
      setComments(old => comment.id ? old.map(item => item.id === result.id ? result : item) : [...old, result])
      setSelected(result.id)
      setDraft(null)
      setMode('navigate')
    } catch (err) { if (busyImage.current === image.id) setError(err.message) }
    finally { if (busyImage.current === image.id) setBusy(false) }
  }
  async function remove(comment) {
    if (busy || !window.confirm('Delete this chart comment?')) return
    setBusy(true)
    try {
      await tradeRequest(api, endpoint + `/comments/${comment.id}`, { method: 'DELETE' })
      if (busyImage.current !== image.id) return
      setComments(old => old.filter(item => item.id !== comment.id))
      if (selected === comment.id) setSelected(null)
      if (draft?.id === comment.id) setDraft(null)
      setMode('navigate')
    } catch (err) { if (busyImage.current === image.id) setError(err.message) }
    finally { if (busyImage.current === image.id) setBusy(false) }
  }
  function keyboard(event) {
    if (event.key === 'Escape') {
      if (menu) setMenu(null)
      else if (draft || mode !== 'navigate') { setDraft(null); setMode('navigate') }
      else if (full && !document.fullscreenElement) setFull(false)
      else return
      event.stopPropagation()
      return
    }
    if (event.target !== viewport.current || event.metaKey || event.ctrlKey || event.altKey) return
    if (['+', '=', '-'].includes(event.key)) { event.preventDefault(); zoom(event.key === '-' ? .8 : 1.25) }
    if (onPrevious && event.key === 'ArrowLeft') { event.preventDefault(); onPrevious() }
    if (onNext && event.key === 'ArrowRight') { event.preventDefault(); onNext() }
    if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
      event.preventDefault()
      const rect = viewport.current.getBoundingClientRect()
      setMenu({ position: imagePoint({ x: 0, y: 0 }, viewRef.current, fit),
        clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2 })
    }
  }
  async function copyScreenshot() {
    setMenu(null); setError('')
    try {
      const png = (async () => {
        const response = await fetch(url)
        if (!response.ok) throw new Error('Screenshot unavailable.')
        const bitmap = await createImageBitmap(await response.blob())
        try {
          const canvas = document.createElement('canvas')
          canvas.width = bitmap.width
          canvas.height = bitmap.height
          canvas.getContext('2d').drawImage(bitmap, 0, 0)
          return await new Promise((resolve, reject) => canvas.toBlob(
            blob => blob ? resolve(blob) : reject(new Error('Could not copy screenshot.')), 'image/png'))
        } finally { bitmap.close() }
      })()
      if (!navigator.clipboard?.write || typeof ClipboardItem === 'undefined') {
        await png.catch(() => {})
        throw new Error('Clipboard unavailable.')
      }
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })])
      setCopied(true)
    } catch { setError('Could not copy the screenshot. Use your browser’s image controls.') }
  }
  const commentActions = comment => <>
    <Button size="sm" disabled={busy} onClick={() => { setMenu(null); setDraft({ ...comment }); setMode('navigate') }}>Edit</Button>
    <Button size="sm" disabled={busy} onClick={() => { setMenu(null); find(comment); setMode('move'); setDraft(null) }}>Move pin</Button>
    <button className="trade-quiet" type="button" disabled={busy} onClick={() => { setMenu(null); remove(comment) }}>Delete comment</button>
  </>
  return <div ref={viewer} className="chart-viewer" data-full={full || undefined} onKeyDown={keyboard}>
    <div className="chart-tools" aria-label="Chart controls">
      {onPrevious && <Button size="sm" aria-label="Previous screenshot" onClick={onPrevious}>←</Button>}
      {onNext && <Button size="sm" aria-label="Next screenshot" onClick={onNext}>→</Button>}
      <Button size="sm" aria-label="Zoom out" onClick={() => zoom(.8)} disabled={view.zoom <= 1}>−</Button>
      <output>{Math.round(view.zoom * 100)}%</output>
      <Button size="sm" aria-label="Zoom in" onClick={() => zoom(1.25)} disabled={view.zoom >= 12}>+</Button>
      <Button size="sm" title="Fit image and reset zoom and pan" onClick={() => apply(RESET_VIEW)}>Fit image</Button>
      <Button size="sm" aria-pressed={mode === 'comment'} onClick={() => {
        setMode(mode === 'comment' ? 'navigate' : 'comment'); setDraft(null); setShow(true)
      }}>Add comment</Button>
      <Button size="sm" aria-pressed={show} onClick={() => { setShow(!show); setHover(null) }}>{show ? 'Hide pins' : 'Show pins'}</Button>
      <Button size="sm" onClick={fullscreen}>{full ? 'Exit fullscreen' : 'Fullscreen'}</Button>
    </div>
    {mode !== 'navigate' && <div className="chart-mode" role="status">
      {mode === 'move' ? 'Click a new position for this pin.' : 'Click a point on the chart to add a comment.'}
      <Button size="sm" onClick={() => { setMode('navigate'); setDraft(null) }}>Cancel</Button>
    </div>}
    <div ref={viewport} tabIndex={0} className="chart-viewport" aria-label={`Chart screenshot for ${title}`}
      aria-describedby={notesId} data-mode={mode} data-zoomed={view.zoom > 1 || undefined}
      onPointerDown={start} onPointerMove={move} onPointerUp={end} onPointerCancel={end} onLostPointerCapture={end}
      onClick={click} onContextMenu={context}>
      <p className="sr-only" id={notesId}>Use + and − to zoom. Left and right switch screenshots. Use the Add comment button and click the chart to place a pin.</p>
      <div className="chart-image-plane" style={{
        width: fit.width * view.zoom, height: fit.height * view.zoom,
        transform: `translate(-50%, -50%) translate(${view.x}px, ${view.y}px)`,
      }}>
        <img draggable={false} src={url} alt={image.caption || `Chart screenshot for ${title}`} />
        {show && comments.map((comment, index) => <div className="chart-marker" key={comment.id}
          style={{ left: `${comment.x * 100}%`, top: `${comment.y * 100}%` }} data-active={selected === comment.id || undefined}>
          <button type="button" aria-label={`Comment ${index + 1}: ${comment.text}`}
            onClick={() => selectMarker(comment)} onPointerEnter={() => setHover(comment.id)} onPointerLeave={() => setHover(null)}
            onFocus={() => setHover(comment.id)} onBlur={() => setHover(null)} onContextMenu={event => { event.stopPropagation(); context(event, comment.id) }}>
            {index + 1}
          </button>
          {hover === comment.id && !menu && <span className="chart-pin-popover" aria-hidden="true">{comment.text}</span>}
        </div>)}
      </div>
    </div>
    {afterImage}
    {menu && <div ref={markerMenu} className="chart-menu" aria-label="Screenshot actions">
      {activeMenuComment ? commentActions(activeMenuComment) : <>
        {menu.position && <Button size="sm" onClick={() => {
          setDraft({ ...menu.position, text: '' }); setShow(true); setMode('navigate'); setMenu(null)
        }}>Comment here</Button>}
        <Button size="sm" onClick={copyScreenshot}>Copy image</Button>
        <Button size="sm" onClick={() => { apply(RESET_VIEW); setMenu(null) }}>Fit image</Button>
        <Button size="sm" onClick={() => { setMenu(null); fullscreen() }}>Fullscreen</Button>
        {onRemove && <button className="trade-quiet" type="button" onClick={() => { setMenu(null); onRemove() }}>Remove screenshot</button>}
      </>}
      <Button size="sm" onClick={() => { setMenu(null); viewport.current.focus() }}>Close</Button>
    </div>}
    {draft && <form className="chart-comment-form" onSubmit={event => { event.preventDefault(); save(draft) }}>
      <label className="trade-field">{draft.id ? 'Edit chart comment' : 'Chart comment'}
        <textarea autoFocus maxLength={3000} value={draft.text} onChange={event => setDraft({ ...draft, text: event.target.value })} />
      </label>
      <Button size="sm" type="submit" disabled={!draft.text.trim() || busy}>{busy ? 'Saving…' : 'Save comment'}</Button>
      <Button size="sm" type="button" onClick={() => { setDraft(null); setMode('navigate') }}>Cancel</Button>
    </form>}
    {copied && <p className="trade-upload-status" role="status">Screenshot copied.</p>}
    {error && <p className="trade-error" role="alert">{error}</p>}
    <div ref={commentList} className="chart-comment-list">
      {comments.length > 0 && <h3>Chart comments</h3>}
      {comments.map((comment, index) => <article data-comment={comment.id} data-active={selected === comment.id || undefined} key={comment.id}>
        <button className="chart-comment-text" type="button" onClick={() => find(comment)}>
          <span>{index + 1}</span><span>{comment.text}</span>
        </button>
        <div className="chart-comment-actions">{commentActions(comment)}</div>
      </article>)}
    </div>
  </div>
}
