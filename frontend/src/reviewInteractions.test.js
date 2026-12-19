import test from 'node:test'
import assert from 'node:assert/strict'
import { fittedImage, imagePoint, RESET_VIEW, revealPoint, zoomAt } from './chartViewport.js'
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
