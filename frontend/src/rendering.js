// Preserve unchanged JSON rows across snapshots so React can skip their renders.
// Compare nested audit data as well: an unchanged quote does not imply an unchanged row.
export function sameJson(left, right) {
  if (Object.is(left, right)) return true
  if (!left || !right || typeof left !== 'object' || typeof right !== 'object') return false
  if (Array.isArray(left) !== Array.isArray(right)) return false
  const keys = Object.keys(left)
  return keys.length === Object.keys(right).length && keys.every(key =>
    Object.hasOwn(right, key) && sameJson(left[key], right[key]))
}

export function reconcileRows(previous, incoming) {
  if (!previous?.length || !incoming.length) return previous?.length === incoming.length ? previous : incoming
  const byId = new Map(previous.map(row => [row.id, row]))
  const next = incoming.map(row => {
    const old = byId.get(row.id)
    return sameJson(old, row) ? old : row
  })
  return next.length === previous.length && next.every((row, i) => row === previous[i]) ? previous : next
}
