import React, { useState } from 'react'
import { chartTarget } from './HoverChart.jsx'
import { useNow } from '../renderHooks.js'
import { useTriage } from './DiscoveryTools.jsx'
import { signalRows } from '../signals.js'
import { compactChange, fullChange } from '../screener.js'
import { externalChart } from '../triage.js'
import { amount, shortAge } from './AppSidebar.jsx'
import { RowActionsMenu, RowCheckbox } from './RowInteraction.jsx'
import { TableCell, TableRow } from './ui.jsx'
import ScreenerTable, { initialPanelState } from './ScreenerTable.jsx'

function SignalPairRow({ pair, scope, selected, onSelect, pendingAction, pausedAt, highlighted }) {
  const now = useNow()
  const above = scope === 'above'
  const change = pair.price_change_5m
  const detail = above
    ? `${pair.vwap_source} · ${Math.round(pair.vwap_span_ms / 1000)}s estimated VWAP $${pair.vwap_5m.toPrecision(5)}`
    : `Previous 5m high $${pair.prior_high_5m.toPrecision(5)}`
  return <TableRow className="screener-summary-row" data-selected={selected || undefined} data-alert-match={highlighted || undefined}>
    <TableCell className="screener-selection">
      <RowCheckbox checked={selected} onChange={() => onSelect(pair.id)} label={`Select ${pair.symbol}`} disabled={pendingAction} />
    </TableCell>
    <TableCell className="screener-token" {...chartTarget(pair)}>
      <a href={externalChart(pair)} target="_blank" rel="noreferrer">{pair.symbol}</a>
      <RowActionsMenu id={pair.id} token={pair.symbol} pair={pair} scope="signal" disabled={pendingAction} />
    </TableCell>
    <TableCell className="screener-age">{shortAge(pair, pausedAt ?? now)}</TableCell>
    <TableCell>{amount(pair.volume_m5)}</TableCell>
    <TableCell>{amount(pair.liquidity_usd)}</TableCell>
    <TableCell className={change > 0 ? 'up' : change < 0 ? 'down' : ''}>{compactChange(change)}</TableCell>
    <TableCell className={above ? 'up' : 'volume-ratio'} title={`${detail} · Price $${pair.price_usd.toPrecision(5)}`}>
      {above ? pair.distance < .05 ? '<+0.1%' : fullChange(pair.distance) : pair.ratio.toFixed(1) + '×'}
    </TableCell>
  </TableRow>
}

function SignalTable({ scope, ...props }) {
  const [state, setState] = useState(() => initialPanelState(scope))
  return <div className="screener-workspace">
    <div className="qualified-screeners">
      <ScreenerTable {...props} scope={scope} compact Row={SignalPairRow} staleAfterSeconds={60}
        state={state} onStateChange={(_, update) => setState(current => ({ ...current, ...update }))} />
    </div>
  </div>
}

export default function SignalScreeners({ trending, qualified, loading, offline, pendingAction, moveHandle, selectionKey, hiddenRows, onClear }) {
  const now = useNow()
  const triage = useTriage()
  const { above, surging, covered, total } = signalRows(trending, qualified, now, triage?.hidden)
  const status = offline ? 'Feed unavailable' : loading ? 'Loading pairs…' : null
  return <div className="volume-stack">
    <SignalTable scope="above" dismissed={hiddenRows.above} onClear={onClear} pairs={offline ? [] : above} sortAt={now} selectionKey={selectionKey}
      pendingAction={pendingAction} moveHandle={moveHandle} coverage={`${offline ? 0 : covered} of ${total} pools checked`}
      empty={status || (!total ? 'Waiting for Volume or 24H Trending pairs.' : covered ? 'No checked pairs above VWAP.' : 'Collecting up to 5 minutes of price and volume data.')} />
    <SignalTable scope="surging" dismissed={hiddenRows.surging} onClear={onClear} pairs={offline ? [] : surging} sortAt={now} selectionKey={selectionKey}
      pendingAction={pendingAction} empty={status || 'No new 5-minute highs with qualifying volume yet.'} />
  </div>
}
