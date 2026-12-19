export async function tradingRequest(api, path, { data, ...options } = {}) {
  const response = await fetch(`${api}/api/${path}`, {
    cache: 'no-store', ...options,
    ...(data ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) } : {}),
  })
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    const issue = Array.isArray(result?.detail) ? result.detail[0] : null
    throw new Error(typeof result?.detail === 'string' ? result.detail
      : issue ? `${issue.loc.at(-1)} · ${issue.msg}` : 'Request failed. Try again.')
  }
  return response.status === 204 ? null : response.json()
}

export function localDay(iso) {
  if (!iso) return ''
  const date = new Date(iso)
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map((part, index) => String(part).padStart(index === 0 ? 4 : 2, '0')).join('-')
}

export function dateBoundary(day, following = false) {
  if (!day) return ''
  const date = new Date(`${day}T00:00:00`)
  if (following) date.setDate(date.getDate() + 1)
  return date.toISOString()
}

const valueFormat = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 8 })
const summaryFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 })
const smallFormat = new Intl.NumberFormat(undefined, { notation: 'scientific', maximumSignificantDigits: 5 })

export function displayValue(value, suffix = '', signed = false, summary = false) {
  if (value == null) return 'N/A'
  const n = Number(value)
  const magnitude = Math.abs(n)
  const format = magnitude < 1e-6 && n !== 0 ? smallFormat
    : summary && magnitude >= 0.01 ? summaryFormat : valueFormat
  return `${signed && n > 0 ? '+' : ''}${format.format(n)}${suffix}`
}

export function outcomeClass(value) {
  return Number(value) > 0 ? 'up' : Number(value) < 0 ? 'down' : undefined
}

export function formatTimestamp(value) {
  return value ? new Date(value).toLocaleString() : '—'
}
