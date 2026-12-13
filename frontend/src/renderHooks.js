import { useCallback, useLayoutEffect, useRef, useSyncExternalStore } from 'react'

// A shared label clock. Only components displaying time subscribe, not the app,
// controls, selection state or sorting pipeline. Stop work in background tabs.
let now = Date.now()
let timer
const listeners = new Set()
function tick() {
  now = Date.now()
  listeners.forEach(listener => listener())
}
function visibilityChanged() {
  clearInterval(timer)
  timer = undefined
  if (!document.hidden) {
    tick()
    timer = setInterval(tick, 1000)
  }
}
function subscribe(listener) {
  listeners.add(listener)
  if (listeners.size === 1) {
    document.addEventListener('visibilitychange', visibilityChanged)
    visibilityChanged()
  }
  return () => {
    listeners.delete(listener)
    if (!listeners.size) {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', visibilityChanged)
    }
  }
}
const getSnapshot = () => now
export function useNow() {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}

// Stable event handlers for memoized rows, with the latest committed state.
// Used for events only, never to calculate render output.
export function useStableCallback(callback) {
  const latest = useRef(callback)
  useLayoutEffect(() => { latest.current = callback })
  return useCallback((...args) => latest.current(...args), [])
}
