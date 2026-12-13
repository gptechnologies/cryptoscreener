// Intl constructors are expensive. Reuse the same formatters across rows/ticks.
const integers = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 })
const decimals = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 })
const time = new Intl.DateTimeFormat(undefined, { hour12: false, hour: 'numeric', minute: 'numeric', second: 'numeric' })
const newYorkClock = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', hourCycle: 'h23', hour: '2-digit', minute: '2-digit',
})
const historyTimestamp = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', year: 'numeric', month: 'short', day: 'numeric',
  hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit', timeZoneName: 'short',
})

export function discoveryTime(value) {
  return value == null ? '—' : historyTimestamp.format(value)
}
const timestamp = new Intl.DateTimeFormat(undefined, {
  timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: '2-digit',
  minute: '2-digit', second: '2-digit', hour12: false,
})

export function compact(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  if (Math.abs(n) >= 1e9) return `${(n / 1e9).toFixed(1)}B`
  if (Math.abs(n) >= 1e6) return `${(n / 1e6).toFixed(1)}M`
  if (Math.abs(n) >= 1e3) return `${(n / 1e3).toFixed(1)}K`
  return (n < 10 ? decimals : integers).format(n)
}

export function clock(value) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? time.format(date) : 'Invalid Date'
}

export function dateTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? timestamp.format(date) : '—'
}

export function addedTime(value) {
  return newYorkClock.format(value)
}
