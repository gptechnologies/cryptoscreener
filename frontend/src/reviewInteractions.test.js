import test from 'node:test'
import assert from 'node:assert/strict'
import { fittedImage, imagePoint, RESET_VIEW, revealPoint, zoomAt } from './chartViewport.js'
import { libraryRows, selectedImage } from './tradeExamples.js'
import { alertTransitions } from './triage.js'

test('cursor zoom and normalized pins retain their image coordinates', () => {
  const size = { width: 800, height: 600 }
  const fit = fittedImage(size, { width: 1600, height: 900 })
  const cursor = { x: 100, y: -60 }
  assert.equal(imagePoint({ x: 0, y: 250 }, RESET_VIEW, fit), null)
  const before = imagePoint(cursor, RESET_VIEW, fit)
  const after = zoomAt(RESET_VIEW, 3, cursor, size, fit)
  assert.deepEqual(imagePoint(cursor, after, fit), before)
  const centered = revealPoint({ x: .5, y: .3 }, { zoom: 4, x: 0, y: 0 }, size, fit)
  assert.ok(Math.abs(imagePoint({ x: 0, y: 0 }, centered, fit).y - .3) < 1e-8)
  const edge = revealPoint({ x: .5, y: .1 }, { zoom: 4, x: 0, y: 0 }, size, fit)
  assert.ok(Math.abs(edge.y + (.1 - .5) * fit.height * edge.zoom) < size.height / 2)
})

test('alerts require a fresh threshold crossing and do not re-fire on replay', () => {
  const rule = { id: 'volume', field: 'volume_h24', enabled: true, comparison: 'above', value: 1000 }
  const pair = { chain: 'solana', pair_address: 'pool' }
  let state = new Map()
  function check(value, at, now = at) {
    const { next, hits } = alertTransitions([rule], [{ ...pair, volume_h24: value, market_updated_at: at }], state, now, 30)
    state = next
    return hits.length
  }
  assert.equal(check(1100, 100_000), 0)
  assert.equal(check(500, 105_000), 0)
  assert.equal(check(1200, 106_000, 140_000), 0)
  assert.equal(check(1200, 141_000), 1)
  assert.equal(check(1200, 141_000), 0)
  assert.equal(check(500, 142_000), 0)
  assert.equal(check(1200, 143_000), 0)
  assert.equal(check(500, 220_000), 0)
  assert.equal(check(1200, 221_000), 1)
})

test('review filters combine tags, collection, status and address without mutating saved order', () => {
  const rows = [
    { id: 4, symbol: 'NOVA', pair_address: 'pool-A', saved_at: 150, image_count: 2, tags: ['Flag', 'Slow'], collections: [2], favorite: true },
    { id: 8, symbol: 'NOVA', pair_address: 'pool-B', saved_at: 250, image_count: 1, tags: ['Flag'], collections: [2], reviewed_at: 200 },
    { id: 9, symbol: 'SUN', pair_address: 'pool-C', saved_at: 500, image_count: 4, tags: ['Flag', 'Slow'], collections: [1], favorite: true },
  ]
  const query = { search: '', filters: [], collection: '', statusFilter: '', sort: { key: 'saved_at', asc: false } }
  const ids = options => libraryRows(rows, { ...query, ...options }).map(item => item.id)
  assert.deepEqual(ids({}), [9, 8, 4])
  assert.deepEqual(ids({ search: 'nova', filters: ['flag', 'slow'], collection: '2', statusFilter: 'favorite' }), [4])
  assert.deepEqual(ids({ search: 'POOL-b', statusFilter: 'reviewed' }), [8])
  assert.deepEqual(ids({ search: 'slow', statusFilter: 'queue', sort: { key: 'image_count', asc: true } }), [4, 9])
  assert.deepEqual(ids({ sort: { key: 'pair', asc: true } }), [8, 4, 9])
  assert.deepEqual(rows.map(item => item.id), [4, 8, 9])
})

test('review remembers image identity across reorder and falls back safely after deletion', () => {
  const images = [{ id: 4 }, { id: 9 }]
  assert.equal(selectedImage(images, 4).id, 4)
  assert.equal(selectedImage(images.slice().reverse(), 4).id, 4)
  assert.equal(selectedImage(images, 99).id, 9)
  assert.equal(selectedImage([], 4), undefined)
})

test('a normalized annotation remains on its image point through pane resizing and panning', () => {
  const image = { width: 1200, height: 780 }
  const pin = { x: .45, y: .6 }
  for (const viewport of [{ width: 900, height: 510 }, { width: 312, height: 500 }, { width: 1440, height: 900 }]) {
    const fitted = fittedImage(viewport, image)
    const view = revealPoint(pin, RESET_VIEW, viewport, fitted)
    const point = { x: (pin.x - .5) * fitted.width * view.zoom + view.x, y: (pin.y - .5) * fitted.height * view.zoom + view.y }
    assert.deepEqual(imagePoint(point, view, fitted), pin)
  }
})
