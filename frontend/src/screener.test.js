import test from 'node:test'
import assert from 'node:assert/strict'
import { columnsForScreener, defaultSort, nextSort, selectScreener, quoteState, readPanelSort, compactChange, fullChange, observationAge, validSort, feedStatus } from './screener.js'

const pairs = Array.from({ length: 101 }, (_, index) => ({
  id: index + 1, symbol: `COIN${index}`, name: `Token number ${index}`, qualified_at: index + 1,
  token_address: `TokenAbC${index}`, pair_address: `PoolXyZ${index}`, pinned_at: null,
}))

test('search covers all pages, name and case-sensitive addresses', () => {
  assert.equal(selectScreener(pairs).visiblePairs.some(pair => pair.id === 1), false)
  assert.deepEqual(selectScreener(pairs, { query: 'token number 0' }).visiblePairs.map(p => p.id), [1])
  assert.equal(selectScreener(pairs, { query: ' PoolXyZ0 ' }).total, 1)
  assert.equal(selectScreener(pairs, { query: 'poolxyz0' }).total, 0)
  assert.equal(selectScreener(pairs, { query: 'TokenAbC0' }).total, 1)
  assert.equal(selectScreener(pairs, { query: 'coin100' }).total, 1)
  assert.equal(selectScreener(pairs, { query: '  ' }).total, 101)
})

test('continuous tables use every matching row and discard hidden volume sorts', () => {
  const result = selectScreener(pairs, { query: 'coin', pageSize: null })
  assert.equal(result.visiblePairs.length, 101)
  assert.deepEqual(result.visiblePairs.map(pair => pair.id).slice(-2), [2, 1])
  const changeSort = { key: 'price_change_5m', direction: 'desc' }
  assert.equal(validSort(changeSort, 'unpinned').key, 'qualified_at')
  assert.deepEqual(validSort(changeSort, 'watchlist'), changeSort)
})

test('panels partition pins, sort independently and never mutate the snapshot', () => {
  const data = pairs.map(pair => ({ ...pair, pinned_at: pair.id <= 2 ? 20 - pair.id : null }))
  assert.deepEqual(selectScreener(data).visiblePairs.slice(0, 3).map(p => p.id), [101, 100, 99])
  assert.deepEqual(selectScreener(data, { scope: 'pinned' }).visiblePairs.map(p => p.id), [1, 2])
  assert.equal(data[0].id, 1)
  const empty = selectScreener(data, { scope: 'pinned', query: 'coin100' })
  assert.equal(empty.total, 0)
  assert.equal(empty.poolCount, 2)
  assert.equal(selectScreener(data, { query: 'coin100' }).total, 1)
  assert.equal(selectScreener(data).poolCount + empty.poolCount, data.length)
  assert.deepEqual(selectScreener([{ id: 1, qualified_at: 1 }, { id: 2, qualified_at: 1 }]).visiblePairs.map(p => p.id), [2, 1])
})

test('last-page deletion clamps pagination and empty results remain page one', () => {
  assert.equal(selectScreener(pairs, { page: 3 }).visiblePairs.length, 1)
  const afterDelete = selectScreener(pairs.slice(1), { page: 3 })
  assert.equal(afterDelete.currentPage, 2)
  assert.equal(afterDelete.visiblePairs.length, 50)
  assert.equal(selectScreener([], { page: 9 }).currentPage, 1)
})

test('quote states respect the server threshold and distinguish missing quotes', () => {
  const now = 1_000_000
  assert.equal(quoteState({ market_updated_at: now - 45_000 }, now), 'current')
  assert.equal(quoteState({ market_updated_at: now - 180_000 }, now), 'current')
  assert.equal(quoteState({ market_updated_at: now - 180_001 }, now), 'stale')
  assert.equal(quoteState({ market_updated_at: now - 200_000 }, now, 240), 'current')
  assert.equal(quoteState({}, now), 'waiting')
  assert.equal(quoteState({ market_updated_at: now, market_unavailable_since: now }, now), 'unavailable')
})

test('observation ages handle seconds, minutes, hours, days and unknown timestamps', () => {
  const now = 200_000_000
  for (const [elapsed, label] of [[0, '0s ago'], [59000, '59s ago'], [60000, '1m ago'],
    [3600000, '1h ago'], [86400000, '1d ago'], [-1000, '0s ago']]) {
    assert.equal(observationAge(now - elapsed, now), label)
  }
  assert.equal(observationAge(null, now), 'Unknown age')
  assert.equal(observationAge(now - 3_600_000, now, 'hr'), '1hr ago')
  assert.equal(observationAge(now - 21_600_000, now, 'hr'), '6hr ago')
})

test('numeric sorting uses raw values across all filtered pages, with stable ties', () => {
  const data = pairs.map(pair => ({ ...pair, volume_h24: 102 - pair.id, market_updated_at: 1000000 }))
  const options = { sort: { key: 'volume_h24', direction: 'desc' }, now: 1000000 }
  assert.deepEqual(selectScreener(data, options).visiblePairs.slice(0, 3).map(p => p.id), [1, 2, 3])
  assert.equal(selectScreener(data, { ...options, page: 3 }).visiblePairs[0].id, 101)
  assert.equal(selectScreener(data, { ...options, query: 'coin100' }).visiblePairs[0].id, 101)
  assert.equal(selectScreener(data, { ...options, sort: { key: 'volume_h24', direction: 'asc' } }).visiblePairs[0].id, 101)
  assert.equal(data[0].id, 1)
  const ties = [{ id: 1, qualified_at: 1, volume_h24: 100, market_updated_at: 1000000 },
    { id: 2, qualified_at: 1, volume_h24: 100, market_updated_at: 1000000 }]
  assert.deepEqual(selectScreener(ties, options).visiblePairs.map(p => p.id), [2, 1])
})

test('current, older and missing groups never reverse with direction', () => {
  const now = 1000000
  const data = [
    { id: 1, market_cap: 9000, market_updated_at: 1 },
    { id: 2, market_cap: 0, market_updated_at: now },
    { id: 3, market_cap: '100', market_updated_at: now },
    { id: 4, market_cap: null, market_updated_at: now },
    { id: 5, market_cap: 1, pinned_at: 1, market_updated_at: 1 },
    { id: 6, market_cap: Infinity, market_updated_at: now },
    { id: 7, market_cap: '', market_updated_at: now },
    { id: 8, market_cap: -1, market_updated_at: now, market_unavailable_since: 1 },
  ]
  for (const direction of ['asc', 'desc']) {
    const ids = selectScreener(data, { sort: { key: 'market_cap', direction }, now }).visiblePairs.map(p => p.id)
    assert.ok(!ids.includes(5))
    assert.deepEqual(ids.slice(0, 2), direction === 'asc' ? [2, 3] : [3, 2])
    assert.deepEqual(new Set(ids.slice(2, 4)), new Set([1, 8]))
    assert.deepEqual(new Set(ids.slice(4)), new Set([4, 6, 7]))
  }
})

test('pair age sorts newest or oldest first independently of quote freshness, with missing ages last', () => {
  const now = 10_000_000
  const data = [
    { id: 1, pair_created_at: now - 3600_000, market_updated_at: now },
    { id: 2, pair_created_at: now - 10_000 },
    { id: 3, first_seen_at: now - 60_000, market_unavailable_since: now },
    { id: 4 },
    { id: 5, pair_created_at: now - 20_000, first_seen_at: now - 5000 },
    { id: 6, pair_created_at: now - 5000, pinned_at: now },
  ]
  const byAge = direction => selectScreener(data, { sort: { key: 'pair_age', direction }, now }).visiblePairs.map(p => p.id)
  assert.deepEqual(byAge('asc'), [2, 5, 3, 1, 4])
  assert.deepEqual(byAge('desc'), [1, 3, 5, 2, 4])
  assert.deepEqual(selectScreener(data, { scope: 'pinned', sort: { key: 'pair_age', direction: 'asc' }, now }).visiblePairs.map(p => p.id), [6])
  assert.deepEqual(validSort({ key: 'pair_age', direction: 'asc' }), { key: 'pair_age', direction: 'asc' })
  const storage = { getItem: () => JSON.stringify({ key: 'pair_age', direction: 'desc' }) }
  assert.deepEqual(readPanelSort(storage, 'unpinned'), { key: 'pair_age', direction: 'desc' })
})

test('token sorting is case insensitive, and saved sort preferences are validated', () => {
  const data = [{ id: 1, symbol: 'beta' }, { id: 2, symbol: 'Alpha' }, { id: 3, symbol: null }]
  assert.deepEqual(selectScreener(data, { sort: { key: 'symbol', direction: 'asc' } }).visiblePairs.map(p => p.id), [2, 1, 3])
  for (const sort of [null, {}, { key: 'bad', direction: 'desc' }, { key: 'rvol_1m', direction: 'bad' }]) {
    assert.deepEqual(validSort(sort), { key: 'qualified_at', direction: 'desc' })
  }
  assert.deepEqual(validSort({ key: 'market_cap', direction: 'asc', extra: true }), { key: 'market_cap', direction: 'asc' })
})

test('live discovery with queued candles explains delay instead of a blocked feed', () => {
  const status = feedStatus({ status: 'degraded', discovery_status: 'LIVE', candidate_backlog: 142,
    providers: { candle_requests_per_minute: 4.125 }, errors: { candidate_wait: '1 candidate delayed' } })
  assert.equal(status.label, 'CANDLES DELAYED')
  assert.match(status.detail, /Discovery is live/)
  assert.match(status.detail, /142 queued pools/)
  assert.match(status.detail, /4\.1\/minute/)
})

test('discovery blocks and connection loss take priority over candle warnings', () => {
  const health = { status: 'degraded', discovery_status: 'STALE', errors: { candle_limit: 'Rate limited' },
    discovery_views: { combined: { state: 'blocked' } } }
  assert.equal(feedStatus(health).label, 'DISCOVERY BLOCKED')
  assert.equal(feedStatus({ ...health, discovery_views: { '5m': { state: 'blocked' }, '1h': { state: 'healthy' } } }).label,
    'DISCOVERY PARTIAL')
  assert.equal(feedStatus(health, { offline: true }).label, 'SCANNER OFFLINE')
  assert.equal(feedStatus(health, { preview: true }).label, 'PREVIEW DATA')
})

test('unknown errors remain visible and quote delays have a distinct label', () => {
  assert.equal(feedStatus({ status: 'degraded', discovery_status: 'LIVE', errors: { intake: 'Unknown error' } }).label, 'FEED DEGRADED')
  assert.equal(feedStatus({ status: 'degraded', discovery_status: 'LIVE', errors: { market_stale: 'Stale quotes' } }).label, 'QUOTES DELAYED')
  assert.equal(feedStatus({ status: 'ok', discovery_status: 'LIVE', errors: {} }).label, 'SCANNER LIVE')
  assert.equal(feedStatus(null).label, 'SCANNER STARTING')
})

test('filtered tabs waiting for their first results report discovery starting', () => {
  const health = { status: 'starting', discovery_status: 'STALE',
    discovery_views: { '5m': { state: 'starting' }, '1h': { state: 'starting' } } }
  assert.equal(feedStatus(health).label, 'DISCOVERY STARTING')
})


test('saved sorts migrate separately and obsolete sorts fall back to each default', () => {
  const values = new Map([['scannerSort', JSON.stringify({key:'volume_h24', direction:'asc'})]])
  const storage = {getItem: key => values.get(key) ?? null}
  assert.deepEqual(readPanelSort(storage, 'unpinned'), {key:'volume_h24', direction:'asc'})
  assert.deepEqual(readPanelSort(storage, 'pinned'), {key:'pinned_at', direction:'desc'})
  values.set('scannerSort:unpinned', JSON.stringify({key:'rvol_5m', direction:'asc'}))
  values.set('scannerSort:pinned', JSON.stringify({key:'price_usd', direction:'desc'}))
  assert.deepEqual(readPanelSort(storage, 'unpinned'), {key:'qualified_at', direction:'desc'})
  assert.deepEqual(readPanelSort(storage, 'pinned'), {key:'pinned_at', direction:'desc'})
  values.set('scannerSort:pinned', 'broken')
  assert.deepEqual(readPanelSort(storage, 'pinned'), {key:'pinned_at', direction:'desc'})
})

test('compact changes fit while full values retain detail precision', () => {
  assert.equal(compactChange(12345.67), '+12.3K%')
  assert.equal(fullChange(12345.67), '+12345.7%')
  assert.equal(compactChange(-1234567), '-1.2M%')
  assert.equal(compactChange(null), '—')
})

test('signal panels search independently and preserve eligible trending pools even when pinned', () => {
  const rows = [
    { ...pairs[0], pinned_at: 1, distance: 5, ratio: 8, volume_m5: 1400 },
    { ...pairs[1], distance: 10, ratio: 4, volume_m5: 2800 },
    { ...pairs[2], distance: 1, ratio: 4, volume_m5: 3400 },
  ]
  const ids = (scope, query, sort) => selectScreener(rows, { scope, query, sort }).visiblePairs.map(row => row.id)
  assert.deepEqual(ids('above'), [2, 1, 3])
  assert.deepEqual(ids('surging'), [1, 3, 2])
  for (const scope of ['above', 'surging']) {
    assert.deepEqual(ids(scope, 'coin0'), [1])
    assert.deepEqual(ids(scope, 'NUMBER 1'), [2])
    assert.deepEqual(ids(scope, 'PoolXyZ2'), [3])
    assert.deepEqual(ids(scope, 'TokenAbC1'), [2])
    assert.deepEqual(ids(scope, 'tokenabc1'), [])
    const byVolume = nextSort(defaultSort(scope), 'volume_m5')
    assert.deepEqual(ids(scope, '', byVolume), [3, 2, 1])
    assert.deepEqual(ids(scope, '', nextSort(byVolume, 'volume_m5')), [1, 2, 3])
    assert.deepEqual(ids(scope, '', nextSort(byVolume, 'symbol')), [1, 2, 3])
  }
})

test('signal sort preferences validate against each table’s visible columns', () => {
  const saved = { key: 'ratio', direction: 'asc' }
  const storage = { getItem: key => key === 'scannerSort:surging' ? JSON.stringify(saved) : null }
  assert.deepEqual(readPanelSort(storage, 'surging'), saved)
  assert.deepEqual(readPanelSort(storage, 'above'), { key: 'distance', direction: 'desc' })
  assert.deepEqual(validSort(saved, 'above'), defaultSort('above'))
  assert.deepEqual(validSort(defaultSort('above'), 'surging'), { key: 'ratio', direction: 'desc' })
  for (const scope of ['above', 'surging']) {
    for (const { key } of columnsForScreener(scope)) {
      assert.deepEqual(validSort({ key, direction: 'asc' }, scope), { key, direction: 'asc' })
    }
    assert.deepEqual(validSort({ key: 'volume_h24', direction: 'desc' }, scope), defaultSort(scope))
  }
})
