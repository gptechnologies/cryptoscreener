import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Button, TableCell } from './ui.jsx'
import { addedTime, dateTime } from '../formatting.js'
import { useTriage } from './DiscoveryTools.jsx'
import { inWatchlist, rowEditor } from '../triage.js'

export const CLEAR_SCOPE_NAMES = {
  unpinned: 'New Pair Volume',
  trending: '24H Trending Pairs',
  above: 'Above 5M VWAP',
  surging: '5M Highs + Volume',
  pinned: 'Pinned Screener',
  watchlist: 'Watchlist',
  discovery: 'Discovery',
  streaming: 'Streaming',
}

const CLEAR_CONSEQUENCES = {
  watchlist: 'These entries will not be added to the Watchlist again automatically. Screener pools are preserved.',
  streaming: 'Their underlying Volume and Pinned Screener rows will also be deleted.',
  discovery: 'Any matching saved screener rows will also be deleted.',
}

export function useRowSelection(resetKey, validIds = null) {
  const [selected, setSelected] = useState(() => new Set())
  useEffect(() => { setSelected(new Set()) }, [resetKey])
  useEffect(() => {
    if (!validIds) return
    const valid = new Set(validIds)
    setSelected(previous => [...previous].some(id => !valid.has(id))
      ? new Set([...previous].filter(id => valid.has(id))) : previous)
  }, [validIds])
  const toggle = useCallback((id) => {
    setSelected(previous => {
      const next = new Set(previous)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }, [])
  function togglePage(ids) {
    setSelected(previous => {
      const next = new Set(previous)
      const all = ids.length > 0 && ids.every(id => next.has(id))
      for (const id of ids) { if (all) next.delete(id); else next.add(id) }
      return next
    })
  }
  async function clear(onClear, scope, ids) {
    const result = await onClear(scope, ids)
    if (result) setSelected(previous => new Set([...previous].filter(id => !result.deleted_ids.includes(id) && !result.skipped_ids.includes(id))))
  }
  return { selected, toggle, togglePage, clear }
}

export function RowCheckbox({ checked, onChange, label, disabled = false }) {
  return <input type="checkbox" className="row-checkbox" aria-label={label}
    checked={checked} disabled={disabled} onChange={onChange} />
}

export function AddedTimeCheckbox({ addedAt, checked, onChange, token, disabled }) {
  const date = new Date(addedAt)
  const known = addedAt > 0 && Number.isFinite(date.getTime())
  const description = known ? `Added ${dateTime(addedAt)} (New York time)` : 'Added time unavailable'
  return <label className="row-added-selection" title={description}>
    {known ? <time className="row-added-clock" dateTime={date.toISOString()}>{addedTime(date)}</time>
      : <span className="row-added-clock">—</span>}
    <RowCheckbox checked={checked} onChange={onChange} label={`Select ${token}`} disabled={disabled} />
  </label>
}

export function SelectPageCheckbox({ ids, selection, title, disabled, allMatches = false }) {
  const input = useRef(null)
  const count = ids.filter(id => selection.selected.has(id)).length
  useEffect(() => { if (input.current) input.current.indeterminate = count > 0 && count < ids.length }, [count, ids.length])
  return <input ref={input} type="checkbox" className="row-checkbox" checked={ids.length > 0 && count === ids.length}
    aria-label={`Select all ${allMatches ? 'matching rows' : 'rows on this page'} in ${title}`}
    title={allMatches ? `Select or deselect all ${ids.length} matching rows` : 'Select / deselect this page'}
    disabled={disabled || !ids.length} onChange={() => selection.togglePage(ids)} />
}

export function ClearSelectedButton({ selection, scope, onClear, pendingAction, label = 'Clear selected' }) {
  const [confirmIds, setConfirmIds] = useState(null)
  const confirmation = useRef(null)
  const titleId = useId()
  const descriptionId = useId()
  const count = selection.selected.size

  useLayoutEffect(() => {
    const dialog = confirmation.current
    if (dialog && !dialog.open) dialog.showModal()
  }, [confirmIds])

  function dismiss() {
    confirmation.current.close()
    setConfirmIds(null)
  }

  function submit(event) {
    event.preventDefault()
    if (pendingAction) return
    dismiss()
    selection.clear(onClear, scope, confirmIds)
  }

  return <>
    <Button variant="stone" size="sm" className="clear-all-button" type="button" aria-haspopup="dialog" title={label}
      disabled={Boolean(pendingAction) || !count} onClick={() => setConfirmIds([...selection.selected])}>
      {pendingAction?.kind === 'clear' && pendingAction.scope === scope ? 'Clearing…' : <>
        {label === 'Clear selected' ? <span>Clear<span className="clear-qualifier"> selected</span></span> : label}
        {count ? ` (${count})` : ''}
      </>}
    </Button>
    {confirmIds && createPortal(
      <dialog ref={confirmation} className="clear-rows-dialog" aria-labelledby={titleId} aria-describedby={descriptionId}
        onCancel={event => { event.preventDefault(); dismiss() }}>
        <form onSubmit={submit}>
          <h2 id={titleId}>Remove {confirmIds.length} selected {confirmIds.length === 1 ? 'row' : 'rows'} from {CLEAR_SCOPE_NAMES[scope]}?</h2>
          <p id={descriptionId}>{['trending', 'above', 'surging'].includes(scope)
            ? 'These rows will be hidden from this screener for this session. Saved pools are preserved.'
            : scope === 'watchlist' ? CLEAR_CONSEQUENCES.watchlist
            : ['This permanently removes saved pool data and prevents these exact pools from appearing again.', CLEAR_CONSEQUENCES[scope], 'This cannot be undone.'].filter(Boolean).join(' ')}</p>
          <div className="clear-rows-dialog-actions">
            <Button variant="stone" size="sm" type="button" onClick={dismiss}>Cancel</Button>
            <Button variant="stone" size="sm" type="submit" className="clear-rows-confirm" disabled={Boolean(pendingAction)}>Remove Selected</Button>
          </div>
        </form>
      </dialog>,
      document.body
    )}
  </>
}

export function RowActionsMenu({ id, token, disabled, pinned, onPin, onRemove, onAddExample, pair, scope, onDetails, removeLabel }) {
  const [openAt, setOpenAt] = useState(null)
  const trigger = useRef(null)
  const popup = useRef(null)
  const anchorPosition = useRef(null)
  const menuId = useId()
  const triage = useTriage()
  const triageEnabled = pair && triage && !triage.preview
  const watch = triageEnabled && (['unpinned', 'pinned', 'trending', 'signal'].includes(scope)
    || (scope === 'watchlist' && pair.source_pair_id)) && !pair.intake_pending && !inWatchlist(pair.watchlist_reason)
  const canHide = triageEnabled && ['unpinned', 'pinned', 'watchlist'].includes(scope)
  const actionKeys = triage?.keys || {}
  const open = Boolean(openAt && !disabled)

  // Live sorting can move the anchor while the menu is open.
  useLayoutEffect(() => {
    if (!open) return
    const menu = popup.current
    const anchor = trigger.current.getBoundingClientRect()
    anchorPosition.current = anchor
    const { width, height } = menu.getBoundingClientRect()
    const margin = 8
    const gap = 4
    const above = anchor.top - gap - height
    const below = anchor.bottom + gap
    const top = below + height > window.innerHeight - margin && above >= margin ? above : below
    menu.style.left = `${Math.max(margin, Math.min(openAt.x ?? anchor.left, window.innerWidth - width - margin))}px`
    menu.style.top = `${Math.max(margin, Math.min(openAt.y ?? top, window.innerHeight - height - margin))}px`
  })

  useLayoutEffect(() => {
    if (!open) return undefined
    const button = trigger.current
    const menu = popup.current
    const items = menu.querySelectorAll('[role="menuitem"]')
    items[openAt.last ? items.length - 1 : 0]?.focus({ preventScroll: true })

    function dismissOutside(event) {
      if (!button.contains(event.target) && !menu.contains(event.target)) setOpenAt(null)
    }
    function dismissOnMove() {
      if (menu.contains(document.activeElement)) button.focus({ preventScroll: true })
      setOpenAt(null)
    }
    function dismissOnScroll() {
      const { left, top } = button.getBoundingClientRect()
      const anchor = anchorPosition.current
      // Scroll anchoring can emit a scroll event while keeping the trigger in place.
      if (Math.abs(left - anchor.left) >= 1 || Math.abs(top - anchor.top) >= 1) dismissOnMove()
    }
    document.addEventListener('pointerdown', dismissOutside)
    window.addEventListener('scroll', dismissOnScroll, true)
    window.addEventListener('resize', dismissOnMove)
    return () => {
      document.removeEventListener('pointerdown', dismissOutside)
      window.removeEventListener('scroll', dismissOnScroll, true)
      window.removeEventListener('resize', dismissOnMove)
    }
  }, [openAt, open])

  useEffect(() => {
    if (disabled && openAt) setOpenAt(null)
  }, [disabled, openAt])

  function openDetails() {
    triage?.viewPair(pair)
    onDetails?.()
  }

  useEffect(() => {
    if (!triageEnabled && scope !== 'rail') return
    const row = trigger.current?.closest('tr')
    if (!row) return
    row.dataset.keyboardRow = 'true'
    row.tabIndex = scope === 'rail' ? 0 : -1
    function contextMenu(event) {
      if (disabled || rowEditor(event.target) || (scope !== 'signal' && event.target.closest('a'))) return
      event.preventDefault()
      row.focus({ preventScroll: true })
      setOpenAt({ x: event.clientX, y: event.clientY })
    }
    function keyDown(event) {
      if (event.target !== row && event.target !== trigger.current) return
      if (disabled || event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      if (event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)) {
        event.preventDefault()
        setOpenAt({})
        return
      }
      if (event.target !== row || !triageEnabled) return
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const rows = [...row.parentElement.querySelectorAll('[data-keyboard-row]')]
        const index = rows.indexOf(row) + (event.key === 'ArrowDown' ? 1 : -1)
        event.preventDefault()
        rows[index]?.focus()
        return
      }
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key
      const action = key === 'Enter' ? onDetails && openDetails
        : key === actionKeys.watch && watch ? () => triage.watch(pair)
          : key === actionKeys.save ? onAddExample
            : key === actionKeys.chart ? () => triage.openChart(pair)
              : key === actionKeys.copy ? () => triage.copy(pair.pair_address)
                : canHide && (key === actionKeys.hide || (key === 'Backspace' && actionKeys.hide === 'Delete'))
                  ? () => triage.hide(pair, scope) : null
      if (action) {
        event.preventDefault()
        if (!event.repeat) action()
      }
    }
    row.addEventListener('contextmenu', contextMenu)
    row.addEventListener('keydown', keyDown)
    return () => {
      row.removeEventListener('contextmenu', contextMenu)
      row.removeEventListener('keydown', keyDown)
    }
  })

  function closeAndFocusTrigger() {
    setOpenAt(null)
    trigger.current.focus({ preventScroll: true })
  }

  function handleMenuKey(event) {
    if (event.key === 'Escape' || event.key === 'Tab') {
      if (event.key === 'Escape') event.preventDefault()
      closeAndFocusTrigger()
      return
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    const items = [...popup.current.querySelectorAll('[role="menuitem"]')]
    const current = items.indexOf(document.activeElement)
    let next = 0
    if (event.key === 'End') next = items.length - 1
    if (event.key === 'ArrowUp') next = (current - 1 + items.length) % items.length
    if (event.key === 'ArrowDown') next = (current + 1) % items.length
    items[next].focus({ preventScroll: true })
  }

  function chooseAction(event, action) {
    closeAndFocusTrigger()
    action(event.detail === 0 ? trigger.current : null)
  }

  return <div className="row-actions" data-no-expand>
    <button type="button" ref={trigger} className="row-menu-trigger" data-pool-id={id}
      title={`Actions for ${token}`} aria-label={`Actions for ${token}`} aria-haspopup="menu" aria-expanded={open} aria-controls={open ? menuId : undefined}
      aria-disabled={disabled || undefined} onClick={() => { if (!disabled) setOpenAt(current => current ? null : {}) }}
      onKeyDown={event => {
        if (disabled || !['ArrowDown', 'ArrowUp'].includes(event.key)) return
        event.preventDefault()
        setOpenAt({ last: event.key === 'ArrowUp' })
      }}>
      <span aria-hidden="true">•••</span>
    </button>
    {open && createPortal(
      <div ref={popup} id={menuId} className="row-action-menu" role="menu" aria-label={`Actions for ${token}`}
        data-no-expand onKeyDown={handleMenuKey} onBlur={event => {
          if (!event.currentTarget.contains(event.relatedTarget) && event.relatedTarget !== trigger.current) setOpenAt(null)
        }}>
        {triageEnabled && <>
          {onDetails && <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, openDetails)}>
            <span aria-hidden="true">›</span>View details
          </button>}
          <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, () => triage.openChart(pair))}>
            <span aria-hidden="true">↗</span>Open DEX Screener <kbd>{actionKeys.chart}</kbd>
          </button>
          {watch && <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, () => triage.watch(pair))}>
            <span aria-hidden="true">+</span>Add to Watchlist <kbd>{actionKeys.watch}</kbd>
          </button>}
          {scope === 'watchlist' && <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, () => triage.note(pair))}>
            <span aria-hidden="true">✎</span>{pair.observation ? 'Edit note' : 'Add note'}
          </button>}
          <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, () => triage.copy(pair.pair_address))}>
            <span aria-hidden="true">⧉</span>Copy pool address <kbd>{actionKeys.copy}</kbd>
          </button>
          {pair.token_address && <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, () => triage.copy(pair.token_address))}>
            <span aria-hidden="true">⧉</span>Copy token address
          </button>}
          {canHide && <>
            <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, () => triage.snooze(pair, scope))}>
              <span aria-hidden="true">◷</span>Snooze in this table
            </button>
            <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, () => triage.hide(pair, scope))}>
              <span aria-hidden="true">–</span>Dismiss from this table <kbd>{actionKeys.hide}</kbd>
            </button>
          </>}
        </>}
        {onPin && <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, onPin)}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M8 3h8l-1 6 4 4v2H5v-2l4-4-1-6Z M12 15v7" />
          </svg>
          {pinned ? 'Unpin' : 'Pin'}
        </button>}
        {onAddExample && <button type="button" role="menuitem" tabIndex={-1} onClick={event => chooseAction(event, onAddExample)}>
          <span aria-hidden="true">+</span>Save to Trade Examples {triageEnabled && <kbd>{actionKeys.save}</kbd>}
        </button>}
        {onRemove && <button type="button" role="menuitem" tabIndex={-1} className="row-menu-remove" onClick={event => chooseAction(event, onRemove)}>
          <span aria-hidden="true">×</span>{removeLabel || (canHide && scope !== 'watchlist' ? 'Remove pool permanently' : 'Remove')}
        </button>}
      </div>,
      document.body
    )}
  </div>
}

export function ExpandableTokenCell({ token, expanded, detailsId, onExpand, className = '', children }) {
  return <TableCell className={`expandable-token-cell ${className}`} onClick={event => {
    if (event.target.closest('button, a, input, label, select, textarea, [data-no-expand]')) return
    // Selecting text should not open or close the details.
    if (window.getSelection()?.toString()) return
    onExpand()
  }}>
    <button type="button" className="cell-expand-keyboard" aria-expanded={expanded} aria-controls={detailsId}
      aria-label={`${expanded ? 'Collapse' : 'Expand'} ${token} details`} onClick={onExpand} />
    {children}
  </TableCell>
}
