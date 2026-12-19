export const IMAGE_ACCEPT = 'image/png,image/jpeg,image/webp'
export const MAX_IMAGE_SIZE = 8 * 1024 * 1024

export async function tradeRequest(api, path = '', { data, body, ...options } = {}) {
  const response = await fetch(`${api}/api/trade-examples${path}`, {
    cache: 'no-store',
    ...options,
    ...(data ? { body: JSON.stringify(data), headers: { 'Content-Type': 'application/json' } }
      : body ? { body, headers: { 'Content-Type': 'application/octet-stream' } } : {}),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' ? error.detail : 'Trade Examples request failed. Try again.')
  }
  return response.status === 204 ? null : response.json()
}

export function parsePairLink(input) {
  try {
    const url = new URL(input.trim())
    const match = url.pathname.match(/^\/([a-z0-9][a-z0-9-]{0,63})\/([a-zA-Z0-9_.:~-]{2,200})\/?$/)
    if (!match || url.protocol !== 'https:' || !['dexscreener.com', 'www.dexscreener.com'].includes(url.host)) return null
    return { chain: match[1], pair_address: match[2] }
  } catch {
    return null
  }
}

export function pairName(pair) {
  return pair.symbol && pair.symbol !== '…' ? pair.symbol : pair.name || `${pair.pair_address.slice(0, 6)}…${pair.pair_address.slice(-4)}`
}

export function tagKey(value) {
  return value.trim().replace(/\s+/g, ' ').toLowerCase()
}

export function libraryRows(examples, { search, filters, collection, statusFilter, sort }) {
  const term = tagKey(search)
  const rows = examples.filter(example =>
    filters.every(filter => example.tags.some(tag => tagKey(tag) === filter)) &&
    (!collection || example.collections.includes(Number(collection))) &&
    (statusFilter !== 'favorite' || example.favorite) && (statusFilter !== 'queue' || !example.reviewed_at) &&
    (statusFilter !== 'reviewed' || Boolean(example.reviewed_at)) &&
    (!term || [example.symbol, example.name, example.chain, example.dex_id, example.pair_address,
      example.token_address, ...example.tags].some(value => value?.toLowerCase().includes(term))))
  return rows.sort((a, b) => {
    const delta = sort.key === 'pair' ? pairName(a).localeCompare(pairName(b), undefined, { sensitivity: 'base' })
      : a[sort.key] - b[sort.key]
    return (sort.asc ? delta : -delta) || b.id - a.id
  })
}

export function selectedImage(images, id) {
  return images.find(image => image.id === id) || images.at(-1)
}
