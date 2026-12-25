import { inWatchlist } from './triage.js'
import test from 'node:test'
import assert from 'node:assert/strict'
import { contractFor, filterRows, listRows, nextPage, pinTarget, scanners, swipeDirection } from './mobileDiscovery.js'

const now = 1800000000000
const pair = { chain: 'solana', id: 1, symbol: 'PAIR', pair_address: 'pool', token_address: 'token',
  qualified_at: now, pair_created_at: now - 3600000, market_updated_at: now,
  price_usd: 3, prior_high_5m: 2, price_change_5m: 2, vwap_5m: 2, vwap_end: now,
  volume_m5: 5000, volume_h1: 15000 }
const other = { ...pair, id: 2, chain: 'base', token_address: 'other', pinned_at: now }
const entry = { ...pair, id: 2, source_pair_id: 1, watchlist_added_at: now }
const data = { qualified: [pair, other], trending: [pair], watchlist: [entry], now }

test('swipes wrap through six lists, ignoring short drags and vertical scrolling', () => {
  assert.deepEqual(scanners.map(s => s.scope), ['unpinned','trending','above','surging','pinned','watchlist'])
  assert.equal(nextPage(5, swipeDirection(-52, 12)), 0)
  assert.equal(nextPage(0, swipeDirection(120, -12)), 5)
  for (const [x, y] of [[20, 1], [2, 60], [50, -40], [0, 0]]) assert.equal(swipeDirection(x, y), 0)
})

test('token copies never fall back to pool addresses or match on symbol', () => {
  assert.equal(contractFor(pair), 'token')
  assert.equal(contractFor(other), 'other')
  assert.equal(contractFor({ ...pair, token_address: null }), null)
  assert.equal(contractFor({ ...pair, token_address: ' ' }), null)
})

test('Watchlist ids cannot be used as pin targets and chains cannot collide', () => {
  assert.equal(pinTarget(entry, data.qualified), pair)
  assert.equal(pinTarget(entry, [other]), undefined)
  assert.equal(pinTarget(entry, [{ ...pair, intake_pending: true }]), undefined)
})

test('membership, local search and both signal inputs remain independent', () => {
  assert.deepEqual(listRows('unpinned', data), [pair])
  assert.deepEqual(listRows('pinned', data), [other])
  assert.deepEqual(listRows('watchlist', data), [entry])
  assert.deepEqual(listRows('trending', data), [pair])
  assert.deepEqual(filterRows(data.qualified, 'other'), [other])
  for (const scope of ['above', 'surging']) {
    assert.equal(listRows(scope, data).length, 1)
    assert.equal(listRows(scope, { ...data, qualified: [] }).length, 1)
    assert.equal(listRows(scope, { ...data, trending: [] }).length, 1)
    assert.equal(listRows(scope, { ...data, offline: true }).length, 0)
    assert.equal(listRows(scope, { ...data, now: now + 90000 }).length, 0)
  }
})

test('desktop and phone Watchlists include hourly survivors alongside manual entries', () => {
  assert.equal(inWatchlist('survival'), true)
  assert.equal(inWatchlist('manual'), true)
  assert.equal(inWatchlist('exceptional_volume'), false)
})

test('signal dismissals follow the session across layouts without affecting other lists', () => {
  const session = { ...data, hiddenRows: { above: new Set([pair.id]), surging: new Set() } }
  assert.equal(listRows('above', session).length, 0)
  assert.equal(listRows('surging', session).length, 1)
  assert.deepEqual(listRows('unpinned', session), [pair])
  assert.deepEqual(listRows('trending', session), [pair])
})
