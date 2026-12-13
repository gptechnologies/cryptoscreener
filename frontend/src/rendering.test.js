import test from 'node:test'
import assert from 'node:assert/strict'
import { reconcileRows, sameJson } from './rendering.js'
import { compact, clock, dateTime, discoveryTime } from './formatting.js'

test('identical snapshots reuse both the list and nested audit rows', () => {
  const previous = [{ id: 1, liquidity_audit_indicators: { creator: { pct: 12 } } }, { id: 2, tracking: false }]
  assert.equal(reconcileRows(previous, structuredClone(previous)), previous)
  assert.equal(reconcileRows([], [] ).length, 0)
  assert.deepEqual(reconcileRows(null, []), [])
})

test('snapshot reconciliation preserves additions, removals, order and all changed fields', () => {
  const previous = [{ id: 1, chain: 'solana', price: 0 }, { id: 2, liquidity_audit_indicators: { creator: { pct: 12 } } }]
  const updated = [{ id: 2, liquidity_audit_indicators: { creator: { pct: 13 } } }, { id: 1, chain: 'solana', price: 0 }, { id: 3 }]
  const next = reconcileRows(previous, updated)
  assert.deepEqual(next, updated)
  assert.notEqual(next[0], previous[1])
  assert.equal(next[1], previous[0])
  assert.deepEqual(reconcileRows(next, [next[2]]), [{ id: 3 }])
  assert.deepEqual(reconcileRows(next, []), [])
  assert.notEqual(reconcileRows(previous, [{ id: 1, chain: 'solana', price: null }])[0], previous[0])
  assert.equal(sameJson({ a: null }, { b: null }), false)
  assert.equal(sameJson([], {}), false)
  assert.equal(sameJson({ a: [1, 2] }, { a: [2, 1] }), false)
  assert.equal(sameJson({ a: 1, b: 2 }, { b: 2, a: 1 }), true)
})

test('cached date formatting matches the existing UI, including DST boundaries', () => {
  for (const value of [1, -1, 1765000000000, Date.parse('2026-03-08T06:59:59Z'), Date.parse('2026-03-08T07:00:00Z'), Date.parse('2026-11-01T06:00:00Z')]) {
    assert.equal(clock(value), new Date(value).toLocaleTimeString([], { hour12: false }))
    assert.equal(dateTime(value), new Date(value).toLocaleString([], {
      timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: '2-digit',
      minute: '2-digit', second: '2-digit', hour12: false,
    }))
  }
  for (const value of [null, 0, undefined, NaN]) {
    assert.equal(clock(value), '—')
    assert.equal(dateTime(value), '—')
  }
  assert.equal(dateTime('invalid'), '—')
})

test('cached number formatting retains the exact displayed precision', () => {
  function original(value) {
    const n = Number(value)
    if (!Number.isFinite(n)) return '—'
    if (Math.abs(n) >= 1e9) return `${(n / 1e9).toFixed(1)}B`
    if (Math.abs(n) >= 1e6) return `${(n / 1e6).toFixed(1)}M`
    if (Math.abs(n) >= 1e3) return `${(n / 1e3).toFixed(1)}K`
    return n.toLocaleString(undefined, { maximumFractionDigits: n < 10 ? 2 : 0 })
  }
  for (const value of [null, undefined, NaN, Infinity, 0, .001, 9.999, 10.5, -99.123, 999.99, 1000, 999999, 1e6, 1e9]) {
    assert.equal(compact(value), original(value))
  }
})

test('discovery timestamps show the year and distinguish repeated Eastern hours', () => {
  assert.match(discoveryTime(Date.parse('2026-11-01T05:30:00Z')), /2026.*01:30:00 EDT/)
  assert.match(discoveryTime(Date.parse('2026-11-01T06:30:00Z')), /2026.*01:30:00 EST/)
  assert.equal(discoveryTime(null), '—')
})
