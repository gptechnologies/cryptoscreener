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
