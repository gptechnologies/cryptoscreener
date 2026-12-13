export const GRID_SIZE = 72
const MIN_WIDTH = GRID_SIZE / 4
const MIN_HEIGHT = GRID_SIZE / 3
const STORAGE_KEY = 'scannerWorkspace:v2'
const LEGACY_SCALE = GRID_SIZE / 12

export const DEFAULT_WORKSPACE_LAYOUT = {
  volume: { x: 0, y: 0, w: GRID_SIZE / 2, h: GRID_SIZE },
  watchlist: { x: GRID_SIZE / 2, y: 0, w: GRID_SIZE / 2, h: GRID_SIZE },
}

const clamp = (value, min, max) => Math.min(max, Math.max(min, value))
const right = rect => rect.x + rect.w
const bottom = rect => rect.y + rect.h
const overlaps = (a, b) => a.x < right(b) && b.x < right(a) && a.y < bottom(b) && b.y < bottom(a)
const inBounds = rect => rect && [rect.x, rect.y, rect.w, rect.h].every(Number.isInteger)
  && rect.x >= 0 && rect.y >= 0 && rect.w >= MIN_WIDTH && rect.h >= MIN_HEIGHT
  && right(rect) <= GRID_SIZE && bottom(rect) <= GRID_SIZE

function validLayout(layout, ids) {
  const panels = ids.map(id => layout?.[id])
  return panels.every((rect, index) => inBounds(rect) && panels.slice(0, index).every(other => !overlaps(rect, other)))
}

export function loadWorkspaceLayout(defaults) {
  try {
    const ids = Object.keys(defaults)
    const saved = localStorage.getItem(STORAGE_KEY)
    let stored
    if (saved === null) {
      const legacy = JSON.parse(localStorage.getItem('scannerWorkspace:v1'))
      if (!legacy) return defaults
      stored = Object.fromEntries(ids.map(id => [id, Object.fromEntries(
        ['x', 'y', 'w', 'h'].map(key => [key, Number.isInteger(legacy[id]?.[key]) ? legacy[id][key] * LEGACY_SCALE : NaN])
      )]))
    } else {
      stored = JSON.parse(saved)
    }
    if (validLayout(stored, ids)) return Object.fromEntries(ids.map(id => [id, stored[id]]))
  } catch {}
  return defaults
}

export function saveWorkspaceLayout(layout) {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(layout)) } catch {}
}

function swapPositions(rect, other) {
  if (right(rect) <= other.x) return [{ ...rect, x: right(other) - rect.w }, { ...other, x: rect.x }]
  if (right(other) <= rect.x) return [{ ...rect, x: other.x }, { ...other, x: right(rect) - other.w }]
  if (bottom(rect) <= other.y) return [{ ...rect, y: bottom(other) - rect.h }, { ...other, y: rect.y }]
  return [{ ...rect, y: other.y }, { ...other, y: bottom(rect) - other.h }]
}

export function adjustWorkspaceLayout(layout, id, mode, dx, dy) {
  const rect = layout[id]
  const ids = Object.keys(layout)
  const next = { ...rect }
  if (mode === 'move') {
    next.x = clamp(rect.x + dx, 0, GRID_SIZE - rect.w)
    next.y = clamp(rect.y + dy, 0, GRID_SIZE - rect.h)
    const collisions = ids.filter(key => key !== id && overlaps(next, layout[key]))
    if (!collisions.length) return { ...layout, [id]: next }
    if (collisions.length > 1) return layout
    const otherId = collisions[0]
    const [moved, other] = swapPositions(rect, layout[otherId])
    const swapped = { ...layout, [id]: moved, [otherId]: other }
    return validLayout(swapped, ids) ? swapped : layout
  }

  const fromLeft = mode === 'resize-left' || mode === 'edge-left'
  const horizontalEdge = mode === 'edge-left' || mode === 'edge-right'
  if (horizontalEdge) dy = 0
  if (mode === 'edge-bottom') dx = 0
  if (fromLeft) {
    next.x = clamp(rect.x + dx, 0, right(rect) - MIN_WIDTH)
    next.w = right(rect) - next.x
  } else {
    next.w = clamp(rect.w + dx, MIN_WIDTH, GRID_SIZE - rect.x)
  }
  next.h = clamp(rect.h + dy, MIN_HEIGHT, GRID_SIZE - rect.y)
  // Resize a neighboring panel at a shared edge, down to its minimum size.
  const resized = { ...layout, [id]: next }
  for (const otherId of ids) {
    if (otherId === id) continue
    const other = resized[otherId]
    const sharedSide = horizontalEdge && rect.y === other.y && rect.h === other.h
      && (fromLeft ? right(other) === rect.x : right(rect) === other.x)
    if (!sharedSide && !overlaps(next, other)) continue
    if (fromLeft && right(other) <= rect.x) {
      next.x = Math.max(next.x, other.x + MIN_WIDTH)
      next.w = right(rect) - next.x
      resized[otherId] = { ...other, w: next.x - other.x }
    } else if (!fromLeft && other.x >= right(rect)) {
      next.w = Math.min(next.w, right(other) - MIN_WIDTH - rect.x)
      resized[otherId] = { ...other, x: right(next), w: right(other) - right(next) }
    } else if (other.y >= bottom(rect)) {
      next.h = Math.min(next.h, bottom(other) - MIN_HEIGHT - rect.y)
      resized[otherId] = { ...other, y: bottom(next), h: bottom(other) - bottom(next) }
    }
  }
  return validLayout(resized, ids) ? resized : layout
}
