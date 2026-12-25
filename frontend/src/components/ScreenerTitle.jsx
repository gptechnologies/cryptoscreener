import React, { useId } from 'react'
import Icon from './Icon.jsx'

const dollars = value => '$' + Number(value).toLocaleString('en-US')

function discoveryVolume(health, period, field, fallback) {
  const url = health?.discovery_views?.[period]?.url
  const minimum = new URLSearchParams(url?.split('?')[1]).get(field)
  return dollars(Number(minimum) || fallback)
}

function Criteria({ scope, health, coverage }) {
  if (scope === 'unpinned') {
    const thresholds = health?.thresholds
    const five = discoveryVolume(health, '5m', 'min5MVol', 10000)
    const hour = discoveryVolume(health, '1h', 'min1HVol', 100000)
    return <>
      <p>Finds high-volume launches on your selected chains.</p>
      {health?.discovery_source !== 'helius' && <p><strong>Entry</strong> The scanner looks for $5,000 or more in liquidity and at least {five} traded in the first 5 minutes or {hour} in the first hour. New listings can appear before the first quote arrives.</p>}
      <p><strong>Verification</strong> First-candle checks run in order until one passes. The minimums are {dollars(thresholds?.['1m'] ?? 5000)} for 1 minute, {dollars(thresholds?.['5m'] ?? 10000)} for 5 minutes and {dollars(thresholds?.['1h'] ?? 100000)} for 1 hour.</p>
      <p><strong>What happens next</strong> Below $5,000 in liquidity, pools drop out. Eligible pools move to Tracked Pools at $1M in 24-hour volume or to the Watchlist if they pass the one-hour liquidity check.</p>
    </>
  }
  if (scope === 'trending') return <>
    <p>Tracks Solana pools spotted on the 24-hour trending list.</p>
    <p><strong>Entry</strong> A pool must be less than 24 hours old and have more than $100,000 in rolling 24-hour volume.</p>
    <p><strong>What happens next</strong> A pool can stay here after it leaves the trending list. It drops out at 24 hours old or when volume falls to $100,000 or less. It can reappear if volume recovers before the age limit.</p>
  </>
  return <>
    {scope === 'above' ? <>
      <p>Shows pools trading above their estimated 5-minute volume-weighted average price (VWAP).</p>
      <p><strong>Calculation</strong> The scanner weights prices by trading volume using sampled quotes or recent 1-minute candles. Newly launched pools can use a shorter history.</p>
      <p><strong>Ranking</strong> The largest percentage above VWAP comes first by default. A pool drops out when price reaches or falls below VWAP, or the estimate is over 90 seconds old.</p>
    </> : <>
      <p>Finds new 5-minute highs on unusually strong volume.</p>
      <p><strong>Entry</strong> Pools must be at least 10 minutes old. Price must beat every prior sample in the last 5 minutes, with positive 5-minute change, at least $1,000 traded and relative volume (RVOL) of 2× or more.</p>
      <p><strong>Ranking</strong> RVOL divides 5-minute volume by the average per 5 minutes over the prior 55 minutes, or less for newer pools. Highest RVOL ranks first by default. Higher volume breaks ties.</p>
    </>}
    <p><strong>Live checks</strong> The scanner combines New Pair Volume and 24H Trending Pairs, removes duplicates and drops quotes older than 60 seconds.</p>
    {coverage && <small>{coverage} for a recent VWAP estimate</small>}
  </>
}

export default function ScreenerTitle({ id, scope, title, health, coverage, phone, onNavigate, children }) {
  const helpId = useId()
  const hasHelp = ['unpinned', 'trending', 'above', 'surging'].includes(scope)
  const button = <button type="button" className={phone ? 'phone-title' : 'screener-title'}
    popoverTarget={hasHelp ? helpId : undefined} onClick={hasHelp ? undefined : onNavigate}
    aria-haspopup={hasHelp ? 'dialog' : undefined} title={hasHelp ? 'How this screener works' : undefined}>
    <span aria-live={phone ? 'polite' : undefined}>{title}{hasHelp && <Icon name="info" size={13} />}</span>
    {children}
  </button>
  return <>
    {phone ? button : <h2 id={id} tabIndex={-1}>{hasHelp ? button : title}</h2>}
    {hasHelp && <div id={helpId} popover="auto" role="dialog" aria-label={`How ${title} works`} className="screener-help">
      <header><strong>{title}</strong>
        <button type="button" aria-label="Close explanation" popoverTarget={helpId} popoverTargetAction="hide"><Icon name="close" /></button>
      </header>
      <Criteria scope={scope} health={health} coverage={coverage} />
    </div>}
  </>
}
