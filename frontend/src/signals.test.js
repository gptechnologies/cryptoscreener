import test from 'node:test'
import assert from 'node:assert/strict'
import { selectWatchRows, volumeRatio, signalRows } from './signals.js'

const now = 1800000000000
const minute = 60000
const pair = { chain: 'solana', pair_address: 'A', market_updated_at: now, pair_created_at: now - 60 * minute,
  volume_m5: 2000, volume_h1: 13000, price_usd: 3, vwap_5m: 2, vwap_end: now, prior_high_5m: 2.99, price_change_5m: 1 }

test('RVOL excludes the current window from the baseline and adjusts for pool age', () => {
  assert.equal(volumeRatio(pair), 2)
  assert.equal(volumeRatio({ ...pair, pair_created_at: now - 10 * minute, volume_h1: 3000 }), 2)
  assert.equal(volumeRatio({ ...pair, pair_created_at: now - 9 * minute }), null)
  assert.equal(volumeRatio({ ...pair, volume_h1: 2000 }), null)
  assert.equal(volumeRatio({ ...pair, volume_h1: null }), null)
})

test('both panels deduplicate visible Volume and Trending by chain and pool and prefer newer observations', () => {
  const volume = { ...pair, pair_address: 'B', price_usd: 4, volume_m5: 4500 }
  const older = { ...pair, market_updated_at: now - 1000, price_usd: 1 }
  const signals = signalRows([older, { ...pair, chain: 'base' }], [pair, volume,
    { ...pair, pair_address: 'C', pinned_at: now }, { ...pair, pair_address: 'D', intake_pending: true }], now)
  assert.equal(signals.total, 3)
  assert.equal(signals.covered, 3)
  assert.deepEqual(signals.above.map(row => row.distance), [100, 50, 50])
  assert.deepEqual(signals.surging.map(row => row.pair_address), ['B', 'A', 'A'])
  const hidden = { unpinned: { 'solana/A': { until: null } } }
  assert.equal(signalRows([], [pair], now, hidden).total, 0)
  assert.equal(signalRows([pair], [pair], now, hidden).total, 1)
})

test('both signals expire after 60 seconds and unavailable quotes never qualify', () => {
  for (const row of [{ ...pair, market_unavailable_since: now }, { ...pair, market_updated_at: now - 60001 }]) {
    const signals = signalRows([row], [], now)
    assert.equal(signals.covered, 0)
    assert.equal(signals.surging.length, 0)
  }
})

test('VWAP requires a current 5m estimate and strictly higher price, independent of momentum', () => {
  for (const values of [{ price_usd: 2 }, { price_usd: 1 }, { vwap_end: now - 90001 }, { vwap_5m: null, vwap: 1 }]) {
    assert.equal(signalRows([], [{ ...pair, ...values }], now).above.length, 0)
  }
  assert.equal(signalRows([], [{ ...pair, price_change_5m: -40 }], now).above.length, 1)
})

test('breakouts require a strict high, positive change, $1K and at least twice baseline pace', () => {
  for (const values of [{ prior_high_5m: 3 }, { prior_high_5m: null }, { price_change_5m: 0 },
    { price_change_5m: -52 }, { volume_m5: 999, volume_h1: 1100 }, { volume_h1: 13001 }]) {
    assert.equal(signalRows([{ ...pair, ...values }], [], now).surging.length, 0)
  }
  const boundary = { ...pair, volume_m5: 1000, volume_h1: 6500, vwap_5m: null }
  assert.equal(signalRows([boundary], [], now).surging[0].ratio, 2)
})

test('range selection follows visible order across scrolling and handles a removed anchor', () => {
  const ids = Array.from({ length: 100 }, (_, i) => 100 - i)
  assert.deepEqual(selectWatchRows(ids, [4], 4, 96, true, false), ids.slice(4, 97))
  assert.deepEqual(selectWatchRows(ids, [], 111, 4, true, false), [4])
  assert.deepEqual(selectWatchRows(ids, [7, 8], 7, 8, false, true), [7])
})
