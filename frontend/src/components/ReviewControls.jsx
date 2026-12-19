import React, { useEffect, useLayoutEffect, useRef } from 'react'
import Icon from './Icon.jsx'
import { Button } from './ui.jsx'

export function Tool({ icon, label, hint, ...props }) {
  return <Button type="button" size="icon" variant="ghost" aria-label={label} title={hint || label} {...props}>
    <Icon name={icon} />
  </Button>
}

export function anchor(button) {
  const rect = button.getBoundingClientRect()
  return { clientX: rect.left, clientY: rect.bottom + 4, button }
}

export function Popup({ at, close, label, children, className = '' }) {
  const ref = useRef(null)
  const latest = useRef(close)
  latest.current = close
  useLayoutEffect(() => {
    const node = ref.current
    const { width, height } = node.getBoundingClientRect()
    node.style.left = Math.max(6, Math.min(at.clientX, innerWidth - width - 6)) + 'px'
    node.style.top = Math.max(6, Math.min(at.clientY, innerHeight - height - 6)) + 'px'
    node.querySelector('button:enabled, select, input')?.focus({ preventScroll: true })
  }, [at])
  useEffect(() => {
    function outside(event) {
      if (!ref.current?.contains(event.target) && !at.button?.contains(event.target)) latest.current()
    }
    function resize() { latest.current() }
    function escape(event) {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      latest.current()
      at.button?.focus({ preventScroll: true })
    }
    window.addEventListener('keydown', escape, true)
    window.addEventListener('pointerdown', outside)
    window.addEventListener('focusin', outside)
    window.addEventListener('resize', resize)
    return () => {
      window.removeEventListener('keydown', escape, true)
      window.removeEventListener('pointerdown', outside)
      window.removeEventListener('focusin', outside)
      window.removeEventListener('resize', resize)
    }
  }, [at])
  return <div ref={ref} className={'review-popup ' + className} role="group" aria-label={label}>{children}</div>
}

export function Divider({ horizontal = false, label, value, min, max, onChange, onReset }) {
  const start = useRef(null)
  const axis = horizontal ? 'clientY' : 'clientX'
  const change = n => onChange(Math.min(max, Math.max(min, Math.round(n))))
  return <div className="review-divider" role="separator" aria-orientation={horizontal ? 'horizontal' : 'vertical'}
    aria-label={label} title={label + ' · Double-click to reset'} aria-valuemin={min} aria-valuemax={max}
    aria-valuenow={value} tabIndex={0} onDoubleClick={onReset}
    onPointerDown={event => {
      if (event.button !== 0) return
      event.preventDefault()
      start.current = { at: event[axis], value }
      event.currentTarget.setPointerCapture(event.pointerId)
    }}
    onPointerMove={event => {
      if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
      change(start.current.value + (event[axis] - start.current.at) * (horizontal ? -1 : 1))
    }}
    onKeyDown={event => {
      const keys = horizontal ? ['ArrowDown', 'ArrowUp'] : ['ArrowLeft', 'ArrowRight']
      if (!keys.includes(event.key)) return
      event.preventDefault()
      change(value + (event.key === keys[0] ? -16 : 16))
    }} />
}
