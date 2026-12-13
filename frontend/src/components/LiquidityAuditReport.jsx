import React, { useEffect, useState } from 'react'
import { auditPercent, auditUsd, observationAge } from '../screener.js'

const verdicts = {
  loading: 'Loading report',
  no_snapshot: 'No audit snapshot',
  pending: 'Pending',
  auditing: 'Auditing',
  unknown: 'Unknown',
  unsupported: 'Unsupported',
  error: 'Audit unavailable',
  protected_from_lp_withdrawal: 'Low Removal Risk',
  withdrawable: 'Withdrawable',
  partially_withdrawable: 'Partially Withdrawable',
}

const explanations = {
  no_snapshot: 'This pool qualified before automatic audits were enabled.',
  pending: 'The audit is queued.',
  auditing: 'Checking the pool and its liquidity withdrawal rights on Solana.',
  rpc_key_missing: 'Waiting for the scanner’s Helius API key.',
  rpc_budget: 'Waiting for the scanner’s Helius credit allowance.',
  retry: 'The audit will retry automatically.',
  error: 'The audit could not finish. See scanner diagnostics for details.',
  unsupported_program: 'This Solana program is outside the PumpSwap audit.',
  invalid_address: 'The qualified pool address could not be verified.',
  pool_account_missing: 'The pool account was unavailable at the observed commitment.',
  unrecognized_layout: 'The on-chain account layout could not be verified.',
  invalid_pool_identity: 'The on-chain addresses could not be matched to this pool.',
  invalid_linked_account: 'A required mint, vault, or LP account could not be verified.',
  unsupported_token_rules: 'A token restriction or extension prevents a verified withdrawal estimate.',
  inconsistent_supply: 'The pool, vaults, and LP balances could not be reconciled.',
  inconsistent_slot: 'The RPC responses could not be reconciled at the required slot.',
  incomplete_lp_scan: 'The observed LP accounts cover only part of the outstanding supply.',
  unverified_lp_control: 'Some outstanding LP is held by authorities whose withdrawal rights are unverified.',
  withdrawals_paused: 'PumpSwap withdrawals were paused when the pool was observed.',
  empty_reserves: 'The pool had no LP reserves at the observed slot.',
  zero_outstanding_lp: 'The LP mint had zero outstanding supply at audit time.',
  outstanding_redeemable_lp: 'Verified LP holders can redeem the displayed share of pool reserves.',
}

function lowerBound(value) {
  return value < .01 ? 'Some verified (<0.01%)' : `At least ${auditPercent(Math.floor(value * 100) / 100)}`
}

function withUsd(value, usd) {
  return usd == null ? value : `${value} · ${auditUsd(usd)}`
}

function creatorPermission(permission) {
  if (permission?.status === 'yes') {
    const share = permission.lower_bound ? lowerBound(permission.pct) : auditPercent(permission.pct)
    return `Yes · ${share}`
  }
  if (permission?.status === 'no') return permission.basis === 'direct_pool_creator' ? 'No · 0% direct' : 'No · 0%'
  return 'Unknown'
}

function ExplorerLink({ address, children }) {
  return <a href={`https://solscan.io/account/${encodeURIComponent(address)}`} target="_blank" rel="noreferrer">{children}</a>
}

function AuditEvidence({ report, formatTime }) {
  const evidence = report.evidence
  const links = evidence && [
    ['LP mint', evidence.lp_mint],
    ['Base vault', evidence.base_vault],
    ['Quote vault', evidence.quote_vault],
    ['Pool creator', evidence.pool_creator],
  ]
  return <details className="audit-evidence">
    <summary>On-chain evidence</summary>
    <dl className="audit-fields">
      {report.program && <div><dt>Program</dt><dd><ExplorerLink address={report.program}>{report.program}</ExplorerLink></dd></div>}
      {report.first_slot != null && <div><dt>Observed slot{report.first_slot === report.last_slot ? '' : 's'}</dt><dd>
        {report.first_slot.toLocaleString()}{report.first_slot !== report.last_slot ? `–${report.last_slot.toLocaleString()}` : ''} · {report.commitment}
      </dd></div>}
      {links?.map(([label, address]) => <div key={label}><dt>{label}</dt><dd><ExplorerLink address={address}>{address}</ExplorerLink></dd></div>)}
      {report.valuation && <div><dt>USD price received</dt><dd>
        {report.valuation.source} · {formatTime(report.valuation.quoted_at)} New York time
      </dd></div>}
      {evidence && <>
        <div><dt>Pool origin</dt><dd>{evidence.canonical_migration_pool ? 'Canonical Pump.fun migration' : 'PumpSwap pool'}</dd></div>
        <div><dt>LP supply (raw)</dt><dd>{evidence.mint_lp_supply_raw} outstanding / {evidence.protocol_lp_supply_raw} used by PumpSwap</dd></div>
        {report.withdrawable_base_raw != null && <div><dt>Withdrawal amounts (raw)</dt><dd>
          {report.withdrawable_base_raw} base / {report.withdrawable_quote_raw} quote
        </dd></div>}
        <div><dt>LP accounts checked</dt><dd>{evidence.holders.length}</dd></div>
      </>}
    </dl>
    {evidence?.holders.length > 0 && <ul className="audit-holders">
      {evidence.holders.map(holder => <li key={holder.address}>
        <ExplorerLink address={holder.address}>LP account</ExplorerLink>
        {' · '}<ExplorerLink address={holder.owner}>Owner</ExplorerLink>
        {holder.delegate && <> · <ExplorerLink address={holder.delegate}>Delegate</ExplorerLink></>}
        {' · '}{holder.balance_raw} raw · {holder.verified_redeemable ? 'Redeemable' : 'Unverified'}
      </li>)}
    </ul>}
    {report.method_version && <small>Method {report.method_version}</small>}
  </details>
}

export default function LiquidityAuditReport({ pairId, revision, api, now, formatTime, preview }) {
  const [response, setResponse] = useState(null)
  useEffect(() => {
    if (revision == null || preview) return undefined
    const controller = new AbortController()
    let retryTimer
    async function loadReport(retries) {
      const request = new AbortController()
      const timeout = window.setTimeout(() => request.abort(), 8000)
      const abortRequest = () => request.abort()
      controller.signal.addEventListener('abort', abortRequest, { once: true })
      try {
        const result = await fetch(`${api}/api/qualified/${pairId}/liquidity-audit`, {
          cache: 'no-store', signal: request.signal,
        })
        if (!result.ok) throw new Error('Report unavailable')
        const report = await result.json()
        if (!controller.signal.aborted) setResponse({ revision, report })
      } catch {
        if (!controller.signal.aborted) {
          setResponse({ revision, report: { status: 'error', reason: 'report_fetch' } })
          if (retries > 0) retryTimer = window.setTimeout(() => loadReport(retries - 1), 4000)
        }
      } finally {
        window.clearTimeout(timeout)
        controller.signal.removeEventListener('abort', abortRequest)
      }
    }
    loadReport(2)
    return () => {
      controller.abort()
      window.clearTimeout(retryTimer)
    }
  }, [api, pairId, preview, revision])

  const report = revision == null || preview
    ? { status: 'no_snapshot' }
    : response?.revision === revision ? response.report : { status: 'loading' }
  const protectedLp = report.classification === 'protected_from_lp_withdrawal'
  const verdict = verdicts[report.classification || report.status]
  const lpStatus = protectedLp ? 'Non-withdrawable'
    : report.status === 'complete' || report.withdrawable_lower_bound_pct != null ? 'Redeemable LP outstanding'
      : report.evidence?.mint_lp_supply_raw && report.evidence.mint_lp_supply_raw !== '0' ? 'LP outstanding' : '—'
  const exposure = report.withdrawable_pct != null ? auditPercent(report.withdrawable_pct)
    : report.withdrawable_lower_bound_pct != null ? lowerBound(report.withdrawable_lower_bound_pct) : '—'
  const permission = report.creator_withdrawal
  const creatorUsd = permission?.pct === report.creator_control_pct ? permission?.usd : null
  const explanation = preview ? 'Audit reports are available for live qualified pools.'
    : report.reason === 'report_fetch' ? 'The saved audit report could not be loaded.'
      : explanations[report.reason || report.status]
        || explanations[report.status === 'pending' ? 'retry' : 'error']
  const fields = [
    ['DEX Type', report.protocol || '—'],
    ['LP Status', lpStatus],
    ['Can Pool Creator Withdraw Now?', report.protocol ? creatorPermission(permission) : '—'],
    ['Creator Control', report.creator_control_pct != null
      ? withUsd(`${auditPercent(report.creator_control_pct)} direct`, creatorUsd)
      : permission?.status === 'yes' ? withUsd(`${lowerBound(permission.pct)} direct`, permission.usd) : report.protocol ? 'Unverified' : '—'],
    ['Withdrawable Liquidity', withUsd(exposure, report.withdrawable_usd)],
    ['Audit Source', report.protocol ? 'On-chain + protocol rules' : report.program ? 'On-chain' : '—'],
    ['Last Audit', report.observed_at
      ? <time dateTime={new Date(report.observed_at).toISOString()} title={`${formatTime(report.observed_at)} New York time`}>{observationAge(report.observed_at, now)}</time> : '—'],
  ]

  return <section className="liquidity-audit" aria-label="Liquidity Audit Report" data-verdict={report.classification || report.status}>
    <header className="audit-header">
      <strong>Liquidity Audit Report</strong><span className="audit-verdict" role="status">{verdict}</span>
    </header>
    {report.status === 'loading'
      ? <div className="audit-placeholder" aria-hidden="true"><span /><span /><span /></div>
      : <>
        {report.program || report.protocol ? <dl className="audit-fields">{fields.map(([label, value]) =>
          <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl> : null}
        <p className="audit-explanation">{explanation}</p>
        {report.observed_at && <div className="audit-footer">
          <em>Snapshot at audit time.</em><AuditEvidence report={report} formatTime={formatTime} />
        </div>}
      </>}
  </section>
}
