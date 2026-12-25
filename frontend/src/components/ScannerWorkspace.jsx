import React, { useMemo, useRef, useState } from 'react'
import { adjustWorkspaceLayout, GRID_SIZE } from '../workspaceLayout.js'

const arrowSteps = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }
const handles = {
  'edge-left': 'left edge',
  'edge-right': 'right edge',
  'edge-bottom': 'bottom edge',
  'resize-left': 'left corner',
  'resize-right': 'right corner',
}

export default function ScannerWorkspace({ panels, layout, onLayoutChange }) {
  const [draft, setDraft] = useState(null)
  const gesture = useRef(null)
  // Keep the tables mounted and out of the render path while dragging a frame.
  const contents = useMemo(() => panels.map(({ id, title, render }) => ({
    id, title, table: render(<button type="button" data-layout-handle="move" className="workspace-move"
      aria-label={`Move ${title}`} title="Drag or use arrow keys to move"><span aria-hidden="true">⠿</span></button>),
  })), [panels])

  function finish(commit) {
    const active = gesture.current
    if (!active) return
    gesture.current = null
    if (active.handle.hasPointerCapture(active.pointerId)) active.handle.releasePointerCapture(active.pointerId)
    if (commit && active.layout === layout) onLayoutChange(active.next)
    setDraft(null)
  }

  function start(event) {
    if (event.button !== 0 || !event.isPrimary || gesture.current) return
    if (event.target.closest('.screener-title, .screener-help')) return
    const handle = event.target.closest('[data-layout-handle], .screener-heading')
    if (!handle) return
    const id = handle.closest('[data-workspace-panel]')?.dataset.workspacePanel
    if (!id || !window.matchMedia('(min-width: 1024px)').matches) return
    const mode = handle.dataset.layoutHandle || 'move'
    const { width, height } = event.currentTarget.getBoundingClientRect()
    handle.setPointerCapture(event.pointerId)
    gesture.current = { id, mode, layout, pointerId: event.pointerId, handle,
      x: event.clientX, y: event.clientY, stepX: width / GRID_SIZE, stepY: height / GRID_SIZE,
      dx: 0, dy: 0, next: layout }
    setDraft(layout)
  }

  function update(event) {
    const active = gesture.current
    if (active?.pointerId !== event.pointerId) return
    const dx = Math.round((event.clientX - active.x) / active.stepX)
    const dy = Math.round((event.clientY - active.y) / active.stepY)
    if (dx === active.dx && dy === active.dy) return
    active.dx = dx
    active.dy = dy
    active.next = adjustWorkspaceLayout(active.layout, active.id, active.mode, dx, dy)
    setDraft(active.next)
  }

  function keyDown(event) {
    if (event.key === 'Escape' && gesture.current) {
      event.preventDefault()
      finish(false)
      return
    }
    const step = arrowSteps[event.key]
    const mode = event.target.dataset.layoutHandle
    if (!step || !mode || gesture.current) return
    event.preventDefault()
    const id = event.target.closest('[data-workspace-panel]').dataset.workspacePanel
    onLayoutChange(previous => adjustWorkspaceLayout(previous, id, mode, ...step))
  }

  const positions = draft ?? layout
  return <div className="scanner-workspace" style={{ '--workspace-grid-size': GRID_SIZE }}>
    <div className="workspace-grid" data-arranging={draft ? gesture.current?.mode : undefined}
      onPointerDown={start} onPointerMove={update} onKeyDown={keyDown}
      onPointerUp={event => {
        if (gesture.current?.pointerId !== event.pointerId) return
        update(event)
        finish(true)
      }}
      onLostPointerCapture={event => {
        if (gesture.current?.pointerId === event.pointerId) finish(false)
      }}>
      {contents.map(({ id, title, table }) => {
        const { x, y, w, h } = positions[id]
        return <div className="workspace-slot" key={id} data-workspace-panel={id} data-active={draft && gesture.current?.id === id || undefined}
          style={{ '--panel-column': `${x + 1} / span ${w}`, '--panel-row': `${y + 1} / span ${h}`, order: y * GRID_SIZE + x }}>
          {table}
          {Object.entries(handles).map(([mode, label]) => <button key={mode} type="button" data-layout-handle={mode}
            className="workspace-resize" aria-label={`Resize ${title} from ${label}`}
            title="Drag or use arrow keys to resize" />)}
        </div>
      })}
    </div>
  </div>
}
