import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { compact, dateTime } from '../formatting.js'

const step = 300000
const cache = new Map()
const price = value => '$' + Number(value.toPrecision(5)).toLocaleString('en-US', { maximumSignificantDigits: 5 })
const clock = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hourCycle: 'h23', hour: '2-digit', minute: '2-digit' })

export function chartTarget(pair) {
  const pool = pair.pair_address || pair.pairAddress
  if (!pool || pair.intake_pending) return {}
  return { 'data-chart-pool': pool, 'data-chart-chain': pair.chain || 'solana',
    'data-chart-name': pair.symbol || pair.name || pool, 'data-chart-label': pair.name }
}

function illustration() {
  const end = Math.floor(Date.now() / step) * step
  const values = [17, 20, 19, 21, 26, 25, 31, 38, 36, 34, 28, 29, 25, 24, 26, 29, 34, 32, 36, 42, 41, 38, 39, 43, 45]
  return { asof: end, bars: values.slice(1).map((v, i) => [end - (24 - i) * step, values[i] / 1e5,
    (Math.max(values[i], v) + 2) / 1e5, (Math.min(values[i], v) - 2) / 1e5, v / 1e5, Math.abs(values[i] - v) * 1300, false]) }
}

function Candles({ data }) {
  const { bars, asof } = data
  if (!bars.length) return <div className="mini-empty">No saved 5m candles or quotes yet</div>
  const low = Math.min(...bars.map(b => b[3]))
  const high = Math.max(...bars.map(b => b[2]))
  const last = bars.at(-1)
  const span = Math.max(6, (last[0] - bars[0][0]) / step + 1)
  const stride = 255 / span
  const width = Math.min(15, stride * .7)
  const x = t => 260 - stride * (.5 + (last[0] - t) / step)
  const y = n => high === low ? 60 : 111 - (n - low) / (high - low) * 102
  const peak = Math.max(0, ...bars.map(b => b[5] ?? 0))
  const sampled = bars.filter(b => b[6]).length
  const source = sampled === bars.length ? 'DEX quotes' : sampled ? 'OHLCV + quotes' : 'OHLCV'
  return <>
    <div className="mini-quote"><strong>{price(last[4])}</strong><span>{source}</span></div>
    <svg viewBox="0 0 336 166" role="img" aria-label={`Five-minute candles, low ${price(low)}, high ${price(high)}`}>
      {[9, 60, 111].map(v => <path key={v} d={`M5 ${v}H260`} stroke="var(--line)" strokeDasharray="3 3" />)}
      <text x="334" y="13" textAnchor="end">{price(high)}</text>
      {high !== low && <text x="334" y="114" textAnchor="end">{price(low)}</text>}
      {bars.map(([t, o, h, l, c, volume, estimate]) => {
        const mid = x(t)
        const top = Math.min(y(o), y(c))
        const height = Math.max(1.6, Math.abs(y(o) - y(c)))
        return <g key={t} fill={c === o ? 'var(--muted)' : c > o ? 'var(--positive)' : 'var(--negative)'}>
          <rect x={mid - .6} width="1.2" y={y(h)} height={y(l) - y(h)} />
          <rect x={mid - width / 2} width={width} y={top} height={height} opacity={estimate ? .77 : 1} />
          {estimate && <circle cx={mid} cy="120" r="1.5" fill="var(--accent)" />}
          {volume > 0 && <rect x={mid - width / 2} width={width} y={146 - 21 * volume / peak} height={21 * volume / peak} opacity=".55" />}
        </g>
      })}
      {peak > 0 && <text x="334" y="145" textAnchor="end">Vol ${compact(peak)}</text>}
      {bars.length > 1 && <text x={x(bars[0][0]) - 4} y="162">{clock.format(bars[0][0])}</text>}
      <text x="260" y="162" textAnchor="end">{clock.format(last[0])} ET</text>
    </svg>
    <div className="mini-time">{sampled > 0 && <span>• Sampled prices</span>}Last data · {dateTime(asof)} ET</div>
  </>
}

function useChart(api, preview, chain, pool) {
  const key = new URLSearchParams({ chain, pool }).toString()
  const [data, setData] = useState(() => preview ? illustration() : null)
  useEffect(() => {
    if (preview) return
    const controller = new AbortController()
    async function load() {
      const saved = cache.get(key)
      if (saved?.expires > Date.now()) return setData(saved.data)
      try {
        const result = await fetch(api + '/api/mini-chart?' + key, { signal: controller.signal, cache: 'no-store' })
        if (!result.ok) throw new Error()
        const chart = await result.json()
        if (controller.signal.aborted) return
        if (cache.size >= 100) cache.delete(cache.keys().next().value)
        cache.set(key, { data: chart, expires: Date.now() + 10000 })
        setData(chart)
      } catch {
        if (!controller.signal.aborted) setData({ error: true })
      }
    }
    const initial = setTimeout(load, 0)
    const timer = setInterval(load, 15000)
    return () => { controller.abort(); clearTimeout(initial); clearInterval(timer) }
  }, [key, api, preview])
  return data
}

function ChartBody({ data }) {
  return !data || data.error ? <div className="mini-empty">{data ? 'Chart unavailable' : 'Loading chart…'}</div> : <Candles data={data} />
}

export function InlineChart({ api, preview, pair }) {
  const data = useChart(api, preview, pair.chain || 'solana', pair.pair_address)
  return <div className="inline-chart"><ChartBody data={data} /></div>
}

function Panel({ target, api, preview }) {
  const ref = useRef(null)
  const { chartPool: pool, chartChain: chain, chartName: name, chartLabel: label } = target.dataset
  const data = useChart(api, preview, chain, pool)
  useLayoutEffect(() => {
    const box = target.getBoundingClientRect()
    const panel = ref.current
    const left = box.right + 12 + panel.offsetWidth <= window.innerWidth - 8 ? box.right + 12 : box.left - panel.offsetWidth - 12
    panel.style.left = Math.max(8, Math.min(window.innerWidth - panel.offsetWidth - 8, left)) + 'px'
    panel.style.top = Math.max(8, Math.min(window.innerHeight - panel.offsetHeight - 8, box.top - 24)) + 'px'
  }, [target, data])
  return createPortal(<aside className="mini-chart" ref={ref} role="tooltip">
    <div className="mini-heading"><strong>{name}{label && name !== label ? ' · ' + label : ''}</strong><span>{preview ? 'Preview · ' : ''}5M · USD</span></div>
    <ChartBody data={data} />
  </aside>, document.body)
}

export default function HoverChart({ api, preview }) {
  const [target, setTarget] = useState(null)
  useEffect(() => {
    let current, timer
    function hide() {
      if (!current) return
      clearTimeout(timer)
      current = null
      setTarget(null)
    }
    function enter(event) {
      if (event.pointerType === 'touch' || event.buttons || event.target.closest('.row-actions, [role="menu"]')) return hide()
      const next = event.target.closest('[data-chart-pool]')
      if (next === current) return
      hide()
      if (!next) return
      current = next
      timer = setTimeout(() => { if (next.isConnected) setTarget(next) }, 280)
    }
    function leave(event) {
      if (current && !current.contains(event.relatedTarget)) hide()
    }
    const escape = event => { if (event.key === 'Escape') hide() }
    const handlers = { pointerover: enter, pointerout: leave, focusin: enter, focusout: leave,
      pointerdown: hide, contextmenu: hide, scroll: hide, keydown: escape }
    for (const [event, fn] of Object.entries(handlers)) document.addEventListener(event, fn, true)
    window.addEventListener('resize', hide)
    window.addEventListener('blur', hide)
    return () => {
      clearTimeout(timer)
      for (const [event, fn] of Object.entries(handlers)) document.removeEventListener(event, fn, true)
      window.removeEventListener('resize', hide)
      window.removeEventListener('blur', hide)
    }
  }, [])
  if (!target || !target.isConnected || !target.getClientRects().length) return null
  return <Panel target={target} api={api} preview={preview} key={target.dataset.chartChain + '/' + target.dataset.chartPool} />
}
