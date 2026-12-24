import { chartTarget } from './HoverChart.jsx'
import React from 'react'
import { useNow } from '../renderHooks.js'
import { useTriage } from './DiscoveryTools.jsx'
import { signalRows } from '../signals.js'
import { compactChange, fullChange } from '../screener.js'
import { externalChart, pairKey } from '../triage.js'
import { amount, shortAge } from './AppSidebar.jsx'
import { RowActionsMenu } from './RowInteraction.jsx'
import { Card } from './ui.jsx'

function SignalTable({ above, rows, now, moveHandle, caption, empty, pendingAction }) {
  const title = above ? 'Above 5M VWAP' : '5M Highs + Volume'
  const explanation = above
    ? 'Volume and 24H Trending pools above estimated 5-minute VWAP. Uses DEX samples or recent 1-minute candles. New pools can use history since launch.'
    : 'New 5-minute sampled high with positive 5m change and at least $1K traded at twice the preceding 55-minute pace or better. Minimum pool age 10 minutes.'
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
          <td {...chartTarget(pair)}><a href={externalChart(pair)} target="_blank" rel="noreferrer">{pair.symbol}</a>
            <RowActionsMenu id={pair.id} token={pair.symbol} pair={pair} scope="signal" disabled={!!pendingAction} /></td>
          <td>{shortAge(pair, now)}</td>
          <td>{amount(pair.volume_m5)}</td>
          <td>{amount(pair.liquidity_usd)}</td>
          <td className={pair.price_change_5m > 0 ? 'up' : pair.price_change_5m < 0 ? 'down' : ''}>{compactChange(pair.price_change_5m)}</td>
          <td className={above ? 'up' : 'volume-ratio'} title={above
            ? `${pair.vwap_source} · ${Math.round(pair.vwap_span_ms / 1000)}s estimated VWAP $${pair.vwap_5m.toPrecision(5)} · Price $${pair.price_usd.toPrecision(5)}`
            : `Previous 5m high $${pair.prior_high_5m.toPrecision(5)} · Price $${pair.price_usd.toPrecision(5)} · ${explanation}`}>{above ? pair.distance < .05 ? '<+0.1%' : fullChange(pair.distance) : pair.ratio.toFixed(1) + '×'}</td>
        </tr>)}</tbody>
      </table>
      {!rows.length && <p className="rail-empty">{empty}</p>}
    </div>
  </Card>
}

export default function SignalScreeners({ trending, qualified, loading, offline, pendingAction, moveHandle }) {
  const now = useNow()
  const triage = useTriage()
  const { above, surging, covered, total } = signalRows(trending, qualified, now, triage?.hidden)
  const status = offline ? 'Feed unavailable' : loading ? 'Loading pairs…' : null
  return <div className="volume-stack">
    <SignalTable above rows={offline ? [] : above} now={now} pendingAction={pendingAction} moveHandle={moveHandle}
      caption={`Est. · ${offline ? 0 : covered}/${total} checked`}
      empty={status || (!total ? 'Waiting for Volume or 24H Trending pairs.' : covered ? 'No checked pairs above VWAP.' : 'Collecting up to 5 minutes of price and volume data.')} />
    <SignalTable rows={offline ? [] : surging} now={now} pendingAction={pendingAction}
      caption="≥ $1K · RVOL ≥ 2×" empty={status || 'No new 5-minute highs with qualifying volume yet.'} />
  </div>
}
