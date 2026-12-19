import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { preference, writePreference, rowEditor } from '../triage.js'
import { Tool, Popup, anchor } from './ReviewControls.jsx'
import { fittedImage, imagePoint, limitPan, RESET_VIEW, revealPoint, zoomAt } from '../chartViewport.js'
import { tradeRequest } from '../tradeExamples.js'
import { Button } from './ui.jsx'

const center = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y)

export default function ChartViewer({ api, exampleId, image, title, initialComment, onPrevious, onNext, onRemove, afterImage,
  commentHost, revealComments, menuActions, positionLabel, version }) {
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
  const draftKey = 'chainideas.chart-draft.' + image.id
  const [feedback, setFeedback] = useState('')
  const [reveal, setReveal] = useState(0)
  function changeDraft(value) {
    setDraft(value)
    writePreference(draftKey, value)
  }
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
    setDraft(preference(draftKey, null))
    setFeedback('')
    setMenu(previous => previous?.imageId === image.id ? previous : null)
    pointers.current.clear()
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
  }, [api, endpoint, version])
  useEffect(() => {
    if (!opened.current && initialComment && size.width && comments.length) {
      const target = comments.find(comment => comment.id === initialComment)
      if (target) { opened.current = true; find(target); selectMarker(target) }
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
  useLayoutEffect(() => {
    if (!reveal || !selected || !commentList.current) return
    commentList.current.querySelector(`[data-comment="${selected}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [reveal, commentHost, full, selected])
  useEffect(() => {
    if (!feedback && !copied) return
    const timeout = setTimeout(() => { setFeedback(''); setCopied(false) }, 2200)
    return () => clearTimeout(timeout)
  }, [feedback, copied])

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
    if (!full) revealComments?.()
    setReveal(value => value + 1)
  }
  function click(event) {
    if (mode === 'navigate' || draft || busy || event.target.closest('button, form')) return
    const position = imagePoint(point(event), viewRef.current, fit)
    if (!position) return
    setError('')
    if (mode === 'move' && current) {
      save({ ...current, ...position })
      return
    }
    changeDraft({ ...position, text: '' })
    setMode('navigate')
    setShow(true)
  }
  function context(event, commentId = null) {
    if (event.target.closest('form')) return
    event.preventDefault()
    const position = imagePoint(point(event), viewRef.current, fit)
    if (commentId || position || event.target === viewport.current) {
      setMenu({ commentId, position, clientX: event.clientX, clientY: event.clientY })
      if (commentId) setSelected(commentId)
    }
  }
  async function save(comment, revealList = true) {
    if (busy || !comment.text.trim()) return
    setError('')
    setBusy(true)
    try {
      const result = await tradeRequest(api, endpoint + '/comments' + (comment.id ? `/${comment.id}` : ''), {
        method: comment.id ? 'PATCH' : 'POST', data: { x: comment.x, y: comment.y, text: comment.text },
      })
      const pending = preference(draftKey, null)
      if (pending && pending.text === comment.text && pending.id === comment.id) writePreference(draftKey, null)
      if (busyImage.current !== image.id || !viewer.current) return
      setComments(old => comment.id ? old.map(item => item.id === result.id ? result : item) : [...old, result])
      if (revealList) selectMarker(result)
      else setSelected(result.id)
      setFeedback('Saved')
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
      if (draft?.id === comment.id) changeDraft(null)
      setMode('navigate')
    } catch (err) { if (busyImage.current === image.id) setError(err.message) }
    finally { if (busyImage.current === image.id) setBusy(false) }
  }
  function keyboard(event) {
    if (event.key === 'Escape') {
      if (rowEditor(event.target) && !event.target.closest('.chart-comment-form')) return
      if (menu) setMenu(null)
      else if (draft || mode !== 'navigate') { changeDraft(null); setMode('navigate') }
      else if (full && !document.fullscreenElement) setFull(false)
      else return
      event.stopPropagation()
      return
    }
    if (rowEditor(event.target) || menu || event.target.closest('.chart-comment-list') || event.metaKey || event.ctrlKey || event.altKey) return
    if (['+', '=', '-'].includes(event.key)) { event.preventDefault(); zoom(event.key === '-' ? .8 : 1.25) }
    if (onPrevious && event.key === 'ArrowLeft') { event.preventDefault(); onPrevious() }
    if (onNext && event.key === 'ArrowRight') { event.preventDefault(); onNext() }
    if (event.target !== viewport.current) return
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
    <Button size="sm" disabled={busy || !!draft} onClick={() => { setMenu(null); changeDraft({ ...comment }); setMode('navigate') }}>Edit</Button>
    <Button size="sm" disabled={busy || !!draft} onClick={() => { setMenu(null); find(comment); setMode('move'); setDraft(null) }}>Move pin</Button>
    <button className="trade-quiet" type="button" disabled={busy || !!draft} onClick={() => { setMenu(null); remove(comment) }}>Delete comment</button>
  </>
  const list = <div ref={commentList} className="chart-comment-list">
    {!comments.length && <p className="review-hint">No comments yet. Select the comment tool, then click a point on the chart.</p>}
    {comments.map((comment, index) => <article data-comment={comment.id} data-active={selected === comment.id || undefined} key={comment.id}
      onContextMenu={event => { event.preventDefault(); setMenu({ commentId: comment.id, clientX: event.clientX, clientY: event.clientY }) }}>
      <button className="chart-comment-text" type="button" onClick={() => find(comment)}>
        <span>{index + 1}</span><span>{comment.text}</span>
      </button>
      <Tool icon="more" label={`Comment ${index + 1} actions`} aria-expanded={menu?.commentId === comment.id}
        onClick={event => setMenu(menu?.commentId === comment.id ? null : { ...anchor(event.currentTarget), commentId: comment.id })} />
    </article>)}
  </div>
  return <div ref={viewer} className="chart-viewer" data-full={full || undefined} onKeyDown={keyboard}>
    <div className="chart-tools" role="group" aria-label="Chart controls">
      <div className="review-segment">
        <Tool icon="minus" label="Zoom out" hint="Zoom out (−)" onClick={() => zoom(.8)} disabled={view.zoom <= 1} />
        <output>{Math.round(view.zoom * 100)}%</output>
        <Tool icon="plus" label="Zoom in" hint="Zoom in (+)" onClick={() => zoom(1.25)} disabled={view.zoom >= 12} />
      </div>
      <div className="review-segment">
        <Tool icon="pan" label="Pan" aria-pressed={mode === 'navigate'} onClick={() => setMode('navigate')} />
        <Tool icon="comment" label="Add comment" disabled={busy || !!draft} aria-pressed={mode === 'comment'} onClick={() => {
          setMode(mode === 'comment' ? 'navigate' : 'comment'); setShow(true)
        }} />
        <Tool icon={show ? 'eye' : 'hidden'} label={show ? 'Hide pins' : 'Show pins'} onClick={() => { setShow(!show); setHover(null) }} />
      </div>
      {positionLabel && <div className="chart-navigation">
        <Tool icon="collapse" label="Previous screenshot" hint="Previous screenshot (←)" onClick={onPrevious} disabled={!onPrevious} />
        <span>{positionLabel}</span>
        <Tool icon="expand" label="Next screenshot" hint="Next screenshot (→)" onClick={onNext} disabled={!onNext} />
      </div>}
      <div className="chart-window-actions">
        <Tool icon="fit" label="Fit image" onClick={() => apply(RESET_VIEW)} />
        <Tool icon={full ? 'restore' : 'fullscreen'} label={full ? 'Exit fullscreen' : 'Fullscreen'} onClick={fullscreen} />
        <Tool icon="more" label="Screenshot actions" aria-expanded={!!menu} onClick={event => setMenu(menu ? null : anchor(event.currentTarget))} />
      </div>
    </div>
    {mode !== 'navigate' && <div className="chart-mode" role="status">
      {mode === 'move' ? 'Click a new position for this pin.' : 'Click a point on the chart.'}
      <Button size="sm" onClick={() => setMode('navigate')}>Cancel</Button>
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
    {!full && afterImage?.(setMenu)}
    {menu && <Popup at={menu} close={() => setMenu(null)} label="Screenshot actions">
      {activeMenuComment ? <>
        <Button size="sm" onClick={() => { find(activeMenuComment); selectMarker(activeMenuComment); setMenu(null) }}>View comment</Button>
        {commentActions(activeMenuComment)}
      </> : <>
        {menu.position && !draft && <Button size="sm" onClick={() => {
          changeDraft({ ...menu.position, text: '' }); setShow(true); setMode('navigate'); setMenu(null)
        }}>Comment here</Button>}
        <Button size="sm" onClick={copyScreenshot}>Copy image</Button>
        <Button size="sm" onClick={() => { apply(RESET_VIEW); setMenu(null) }}>{menu.button ? 'Reset view' : 'Fit image'}</Button>
        <Button size="sm" onClick={() => { setMenu(null); fullscreen() }}>{full ? 'Exit fullscreen' : 'Fullscreen'}</Button>
        {menuActions?.(() => setMenu(null))}
        {onRemove && <button className="trade-quiet" type="button" onClick={() => { setMenu(null); onRemove() }}>Remove screenshot</button>}
      </>}
    </Popup>}
    {draft && <form className="chart-comment-form" onBlur={event => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget) && draft.text.trim()) save(draft, false)
    }} onSubmit={event => { event.preventDefault(); save(draft) }}>
      <label className="trade-field">{draft.id ? 'Edit chart comment' : 'Chart comment'}
        <textarea autoFocus disabled={busy} maxLength={3000} value={draft.text} onChange={event => changeDraft({ ...draft, text: event.target.value })} />
      </label>
      <Button size="sm" type="submit" disabled={!draft.text.trim() || busy}>{busy ? 'Saving…' : 'Save comment'}</Button>
      <Button size="sm" type="button" disabled={busy} onClick={() => { changeDraft(null); setMode('navigate') }}>Cancel</Button>
    </form>}
    {(copied || feedback || error) && <div className="review-feedback" role={error ? 'alert' : 'status'}>
      {error || (copied ? 'Screenshot copied' : feedback)}
      {error && <Tool icon="close" label="Dismiss error" onClick={() => setError('')} />}
    </div>}
    {full ? current && show && !draft && <div className="fullscreen-comment">
      <span>{current.text}</span><Tool icon="close" label="Close comment" onClick={() => setSelected(null)} />
    </div> : commentHost ? createPortal(list, commentHost) : !revealComments && list}
  </div>
}
