export const RESET_VIEW = { zoom: 1, x: 0, y: 0 }
const clamp = (value, min, max) => Math.min(max, Math.max(min, value))

export function fittedImage(viewport, image) {
  const scale = Math.min(viewport.width / image.width, viewport.height / image.height)
  return { width: image.width * scale, height: image.height * scale }
}

export function limitPan(view, viewport, fit) {
  const h = Math.max(0, (fit.width * view.zoom - viewport.width) / 2)
  const v = Math.max(0, (fit.height * view.zoom - viewport.height) / 2)
  return { ...view, x: clamp(view.x, -h, h), y: clamp(view.y, -v, v) }
}

export function zoomAt(view, factor, anchor, viewport, fit, shift = { x: 0, y: 0 }) {
  const zoom = clamp(view.zoom * factor, 1, 12)
  const ratio = zoom / view.zoom
  return limitPan({
    zoom,
    x: anchor.x - (anchor.x - view.x) * ratio + shift.x,
    y: anchor.y - (anchor.y - view.y) * ratio + shift.y,
  }, viewport, fit)
}

export function imagePoint(point, view, fit) {
  if (!fit.width || !fit.height) return null
  const x = (point.x - view.x) / (fit.width * view.zoom) + .5
  const y = (point.y - view.y) / (fit.height * view.zoom) + .5
  return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? { x, y } : null
}

export function revealPoint(point, view, viewport, fit) {
  const zoom = Math.max(view.zoom, 1.5)
  return limitPan({ zoom, x: (.5 - point.x) * fit.width * zoom, y: (.5 - point.y) * fit.height * zoom }, viewport, fit)
}
