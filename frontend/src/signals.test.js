import test from 'node:test'
import assert from 'node:assert/strict'
import { selectWatchRows, volumeRatio, signalRows } from './signals.js'

const now = 1800000000000
const minute = 60000
const pair = { chain: 'solana', pair_address: 'A', market_updated_at: now, pair_created_at: now - 60 * minute,
  volume_m5: 2000, volume_h1: 13000, price_usd: 3, vwap: 2, vwap_at: now - minute }

test('RVOL excludes the current window from the baseline and adjusts for pool age', () => {
  assert.equal(volumeRatio(pair), 2)
  assert.equal(volumeRatio({ ...pair, pair_created_at: now - 10 * minute, volume_h1: 3000 }), 2)
  assert.equal(volumeRatio({ ...pair, pair_created_at: now - 9 * minute }), null)
  assert.equal(volumeRatio({ ...pair, volume_h1: 2000 }), null)
  assert.equal(volumeRatio({ ...pair, volume_h1: null }), null)
})

test('only fresh trending quotes strictly above a recent VWAP qualify', () => {
  const trending = [pair, { ...pair, price_usd: 2 }, { ...pair, price_usd: 1 },
    { ...pair, vwap_at: now - 5 * minute }, { ...pair, market_updated_at: now - 2 * minute },
    { ...pair, market_unavailable_since: now }, { ...pair, vwap: null }]
  const signals = signalRows(trending, [pair], [], now, 30, 90)
  assert.equal(signals.covered, 3)
  assert.deepEqual(signals.above.map(row => row.distance), [50])
  assert.equal(signalRows([], [pair], [], now, 30).above.length, 0)
  assert.equal(signalRows([pair], [], [], now + minute, 30, 90).above.length, 1)
})

test('RVOL combines sources, removes duplicates by pool and ranks spikes', () => {
  const strongest = { ...pair, pair_address: 'B', volume_m5: 4500 }
  const signals = signalRows([pair], [pair, { ...pair, pair_address: 'C', volume_m5: 100 }],
    [strongest, { ...pair, pair_address: 'D', market_updated_at: now - minute }], now, 30)
  assert.deepEqual(signals.surging.map(row => row.pair_address), ['B', 'A'])
})

test('range selection follows visible order across scrolling and handles a removed anchor', () => {
  const ids = Array.from({ length: 100 }, (_, i) => 100 - i)
  assert.deepEqual(selectWatchRows(ids, [4], 4, 96, true, false), ids.slice(4, 97))
  assert.deepEqual(selectWatchRows(ids, [], 111, 4, true, false), [4])
  assert.deepEqual(selectWatchRows(ids, [7, 8], 7, 8, false, true), [7])
})
