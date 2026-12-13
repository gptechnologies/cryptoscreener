import React from 'react'
import { observationAge } from '../screener.js'

const metrics = [
  ['volume_1m', '1M Volume', 'usd'],
  ['average_5m', '5M Avg. Volume', 'usd'],
  ['average_10m', '10M Avg. Volume', 'usd'],
  ['average_30m', '30M Avg. Volume', 'usd'],
  ['median_10m', '10M Median Volume', 'usd'],
  ['minimum_10m', '10M Min. Volume', 'usd'],
  ['maximum_10m', '10M Max. Volume', 'usd'],
  ['rvol_1m', '1M RVOL', 'ratio'],
  ['rvol_5m', '5M RVOL', 'ratio'],
  ['rvol_10m', '10M RVOL', 'ratio'],
  ['trend_5m', '5M Volume Trend', 'ratio'],
  ['participation_10m', '10M Volume Participation', 'percent'],
  ['participation_30m', '30M Volume Participation', 'percent'],
  ['variability_10m', '10M Volume Variability', 'percent'],
]

const formatters = {
  usd: new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 }),
  ratio: new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }),
  percent: new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 1 }),
}

function metricValue(value, unit) {
  if (!Number.isFinite(value)) return 'N/A'
  const formatted = formatters[unit].format(value)
  return unit === 'ratio' ? `${formatted}×` : formatted
}

export default function VolumeAnalytics({ data, now, available, preview, formatTime }) {
  const sources = data?.sources || []
  const usesCoinGecko = sources.some(source => source.startsWith('CoinGecko'))
  const usesGeckoTerminal = sources.includes('GeckoTerminal')
  return <section className="volume-analytics" aria-label="Volume Analytics">
    <div className="volume-analytics-heading">
      <h3>Volume Analytics</h3>
      {data && <time dateTime={new Date(data.refreshed_at).toISOString()}
        title={`Last successful candle refresh ${formatTime(data.refreshed_at)} (New York time)`}>
        {observationAge(data.refreshed_at, now)}
      </time>}
    </div>
    {data ? <>
      <dl className="volume-analytics-metrics">
        {metrics.map(([key, label, unit]) => <div key={key}>
          <dt>{label}</dt><dd>{metricValue(data.metrics[key], unit)}</dd>
        </div>)}
      </dl>
      <p className="volume-analytics-source">
        Data from {usesGeckoTerminal && 'GeckoTerminal'}{usesGeckoTerminal && usesCoinGecko && ' and '}
        {usesCoinGecko && <a href="https://www.coingecko.com/en/api" target="_blank" rel="noreferrer">CoinGecko</a>}
        <br />Latest completed candle · {formatTime(data.latest_candle_at)} (New York time)
      </p>
    </> : <p className="volume-analytics-source">{preview ? 'Candle history is unavailable in preview.'
        : available ? 'Awaiting completed candles…' : 'Available for Solana pools.'}</p>}
  </section>
}
