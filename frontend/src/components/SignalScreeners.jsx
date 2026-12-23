import React from 'react'
import { useNow } from '../renderHooks.js'
import { signalRows } from '../signals.js'
import { compactChange, fullChange } from '../screener.js'
import { externalChart, pairKey } from '../triage.js'
import { amount, shortAge } from './AppSidebar.jsx'
import { RowActionsMenu } from './RowInteraction.jsx'
import { Card } from './ui.jsx'

function SignalTable({ above, rows, now, moveHandle, caption, empty, pendingAction }) {
  const title = above ? 'Trending Above VWAP' : '5M Volume Spikes'
  const explanation = above
    ? 'Trending pairs above estimated VWAP for the last 60 completed minutes, or since launch for younger pairs.'
    : 'Latest 5m volume divided by the average 5m pace over the preceding 55 minutes or since launch. Minimum 10 minutes of history.'
  return <Card as="section" className="signal-panel" aria-label={title}>
    <div className="rail-heading" title={explanation}>
      <div className="screener-heading">{moveHandle}<h2>{title}</h2></div>
      <span>{rows.length}</span><small>{caption}</small>
    </div>
    <div className="rail-scroll">
      <table className="compact-pools" aria-label={title}>
        <thead><tr><th>Token</th><th>Age</th><th>5M Vol</th><th>Liq.</th><th>5M %</th>
          <th title={explanation}>{above ? 'vs VWAP' : 'RVOL'} ↓</th></tr></thead>
        <tbody>{rows.map(pair => <tr className="screener-summary-row" key={pairKey(pair)}>
          <td><a href={externalChart(pair)} target="_blank" rel="noreferrer" title={pair.pair_address}>{pair.symbol}</a>
            <RowActionsMenu id={pair.id} token={pair.symbol} pair={pair} scope="signal" disabled={!!pendingAction} /></td>
          <td>{shortAge(pair, now)}</td>
          <td>{amount(pair.volume_m5)}</td>
          <td>{amount(pair.liquidity_usd)}</td>
          <td className={pair.price_change_5m > 0 ? 'up' : pair.price_change_5m < 0 ? 'down' : ''}>{compactChange(pair.price_change_5m)}</td>
          <td className={above ? 'up' : 'volume-ratio'} title={above
            ? `Estimated ${pair.vwap_minutes}m VWAP $${pair.vwap.toPrecision(5)} · Price $${pair.price_usd.toPrecision(5)}`
            : explanation}>{above ? pair.distance < .05 ? '<+0.1%' : fullChange(pair.distance) : pair.ratio.toFixed(1) + '×'}</td>
        </tr>)}</tbody>
      </table>
      {!rows.length && <p className="rail-empty">{empty}</p>}
    </div>
  </Card>
}

export default function SignalScreeners({ trending, qualified, tracked, staleAfterSeconds, trendingStale, loading, offline, pendingAction, moveHandle }) {
  const now = useNow()
  const { above, surging, covered } = signalRows(trending, qualified, tracked, now, staleAfterSeconds, trendingStale)
  const status = offline ? 'Feed unavailable' : loading ? 'Loading pairs…' : null
  return <div className="volume-stack">
    <SignalTable above rows={offline ? [] : above} now={now} pendingAction={pendingAction} moveHandle={moveHandle}
      caption={`1H · ${covered}/${trending.length} checked`}
      empty={status || (!trending.length ? 'Waiting for trending pairs.' : covered ? 'No checked pairs above VWAP.' : 'Waiting for fresh quotes and completed candles.')} />
    <SignalTable rows={offline ? [] : surging} now={now} pendingAction={pendingAction}
      caption="RVOL ≥ 2×" empty={status || 'No pairs at twice their usual volume yet.'} />
  </div>
}
