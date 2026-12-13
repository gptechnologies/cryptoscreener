import test from 'node:test'
import assert from 'node:assert/strict'
import { adjustWorkspaceLayout, DEFAULT_WORKSPACE_LAYOUT as defaults, loadWorkspaceLayout, saveWorkspaceLayout } from './workspaceLayout.js'

test('a panel can move into open grid cells and swap with an occupied tile', () => {
  const swapped = adjustWorkspaceLayout(defaults, 'volume', 'move', 36, 0)
  assert.deepEqual(swapped, { volume: defaults.watchlist, watchlist: defaults.volume })
  const short = adjustWorkspaceLayout(swapped, 'volume', 'edge-bottom', -8, -30)
  const moved = adjustWorkspaceLayout(short, 'volume', 'move', 0, 24)
  assert.deepEqual(moved.volume, { x: 36, y: 24, w: 36, h: 42 })
})

test('side handles adjust a shared divider in single steps, in either direction', () => {
  for (let dx = -18; dx <= 18; dx++) {
    for (const [id, mode] of [['volume', 'edge-right'], ['watchlist', 'edge-left']]) {
      const layout = adjustWorkspaceLayout(defaults, id, mode, dx, -7)
      assert.deepEqual(layout.volume, { x: 0, y: 0, w: 36 + dx, h: 72 })
      assert.deepEqual(layout.watchlist, { x: 36 + dx, y: 0, w: 36 - dx, h: 72 })
    }
  }
})

test('corner resizing can leave free space and enforces panel minimums', () => {
  const shrunk = adjustWorkspaceLayout(defaults, 'volume', 'resize-right', -6, -3)
  assert.deepEqual(shrunk.volume, { x: 0, y: 0, w: 30, h: 69 })
  assert.deepEqual(shrunk.watchlist, defaults.watchlist)
  const resized = adjustWorkspaceLayout(defaults, 'volume', 'resize-right', 100, -100)
  assert.deepEqual(resized.volume, { x: 0, y: 0, w: 54, h: 24 })
  assert.deepEqual(resized.watchlist, { x: 54, y: 0, w: 18, h: 72 })
})

test('legacy grid positions migrate and fine adjustments survive a reload', () => {
  const storage = new Map()
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value),
  } })
  try {
    storage.set('scannerWorkspace:v1', JSON.stringify({
      volume: { x: 0, y: 2, w: 4, h: 8 }, watchlist: { x: 5, y: 0, w: 7, h: 12 },
    }))
    const migrated = loadWorkspaceLayout(defaults)
    assert.deepEqual(migrated.volume, { x: 0, y: 12, w: 24, h: 48 })
    assert.deepEqual(migrated.watchlist, { x: 30, y: 0, w: 42, h: 72 })
    const edited = adjustWorkspaceLayout(migrated, 'watchlist', 'resize-left', -1, 0)
    saveWorkspaceLayout(edited)
    assert.deepEqual(loadWorkspaceLayout(defaults), edited)
    saveWorkspaceLayout({ volume: defaults.volume, watchlist: defaults.volume })
    assert.equal(loadWorkspaceLayout(defaults), defaults)
  } finally {
    if (descriptor) Object.defineProperty(globalThis, 'localStorage', descriptor)
    else delete globalThis.localStorage
  }
})
