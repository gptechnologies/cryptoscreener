"""One durable Solana liquidity snapshot per newly qualified pool."""
import asyncio
from contextlib import suppress
import logging
import time

import httpx

from .audit_valuation import add_usd_valuation
from .db import now_ms
from .providers.budget import Budget, Deferred
from .pumpswap_audit import PumpSwapAudit, creator_withdrawal

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 4
AUDIT_TIMEOUT = 45
RPC_CREDITS = {'getAccountInfo': 1, 'getMultipleAccounts': 1, 'getProgramAccountsV2': 1}


class AuditRpcError(RuntimeError):
    def __init__(self, reason, *, retry=True, delay=0):
        super().__init__(reason)
        self.reason = reason
        self.retry = retry
        self.delay = delay


class AuditRpc:
    def __init__(self, settings, budget):
        self.settings = settings
        self.budget = budget
        self.client = httpx.AsyncClient(timeout=8)
        self.spacing = 1 / max(.1, min(3, settings.helius_requests_per_second))
        self.next_request_at = 0

    def remaining_credits(self):
        return self.budget.remaining('helius', self.settings.helius_daily_credits,
                                     self.settings.helius_monthly_credits) - self.settings.helius_credit_reserve

    async def call(self, method, params):
        loop = asyncio.get_running_loop()
        await asyncio.sleep(max(0, self.next_request_at - loop.time()))
        credits = RPC_CREDITS[method]
        if self.remaining_credits() < credits:
            raise Deferred('rpc_budget', 60)
        self.budget.charge('helius', credits)
        self.budget.charge('liquidity_audit_credits', credits)
        self.budget.charge('liquidity_audit_requests')
        self.next_request_at = loop.time() + self.spacing
        try:
            response = await self.client.post(self.settings.helius_http_url, json={
                'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params,
            })
        except httpx.RequestError:
            raise AuditRpcError('rpc_unavailable') from None
        if response.status_code == 429:
            try:
                delay = min(600, max(0, int(response.headers.get('Retry-After', '0'))))
            except ValueError:
                delay = 0
            raise AuditRpcError('rpc_rate_limit', delay=delay)
        if response.is_error:
            reason = 'rpc_credentials' if response.status_code in (401, 403) else 'rpc_unavailable'
            raise AuditRpcError(reason, retry=response.status_code >= 500)
        try:
            payload = response.json()
        except ValueError:
            raise AuditRpcError('rpc_invalid_response') from None
        if not isinstance(payload, dict):
            raise AuditRpcError('rpc_invalid_response')
        if isinstance(payload.get('error'), dict):
            code = payload['error'].get('code')
            if code in (-32005, -32016, -32029, 429):
                raise AuditRpcError('rpc_rate_limit' if code in (-32029, 429) else 'rpc_unavailable')
            raise AuditRpcError('rpc_method_unavailable', retry=False)
        result = payload.get('result')
        if not isinstance(result, dict) or not isinstance(result.get('context'), dict) or 'value' not in result:
            raise AuditRpcError('rpc_invalid_response')
        return result

    async def close(self):
        await self.client.aclose()


class LiquidityAudits:
    def __init__(self, settings, db, events, quote_lookup=None):
        self.settings = settings
        self.db = db
        self.events = events
        self.quote_lookup = quote_lookup
        self.budget = Budget(db)
        self.rpc = AuditRpc(settings, self.budget) if settings.helius_api_key else None
        self.task = None

    def start(self):
        self.db.recover_liquidity_audits()
        if self.rpc is not None:
            self.task = asyncio.create_task(self.work(), name='liquidity-audits')

    async def stop(self):
        try:
            if self.task is not None:
                self.task.cancel()
                with suppress(asyncio.CancelledError):
                    await self.task
        finally:
            if self.rpc is not None:
                await self.rpc.close()

    def report(self, pair_id):
        report = self.db.liquidity_audit(pair_id)
        if report and report['status'] == 'pending' and self.rpc is None:
            return {**report, 'reason': 'rpc_key_missing'}
        if report and report.get('protocol') == 'PumpSwap' and 'creator_withdrawal' not in report:
            report['creator_withdrawal'] = creator_withdrawal(report, report['reason'])
        return report

    def health(self):
        pending, oldest = self.db.conn.execute("""SELECT COUNT(*), MIN(requested_at)
            FROM liquidity_audits WHERE status IN ('pending','auditing')""").fetchone()
        row = self.db.conn.execute("""SELECT reason FROM liquidity_audits
            WHERE status IN ('pending','error') AND reason IS NOT NULL
            ORDER BY next_attempt_at DESC LIMIT 1""").fetchone()
        day, month = self.budget.periods()
        return {
            'configured': self.rpc is not None,
            'queue_depth': pending,
            'oldest_pending_seconds': max(0, (now_ms() - oldest) // 1000) if oldest is not None else None,
            'last_error': 'rpc_key_missing' if pending and self.rpc is None else row['reason'] if row else None,
            'rpc_requests_today': self.budget.used('liquidity_audit_requests', day),
            'estimated_credits_today': self.budget.used('liquidity_audit_credits', day),
            'estimated_credits_month': self.budget.used('liquidity_audit_credits', month),
        }

    async def work(self):
        while True:
            cooldown = self.budget.state('liquidity_audit:blocked') - time.time()
            if cooldown > 0 or self.rpc.remaining_credits() <= 0:
                await asyncio.sleep(min(cooldown, 60) if cooldown > 0 else 60)
                continue
            job = self.db.claim_liquidity_audit()
            if job is None:
                await asyncio.sleep(1)
                continue
            self.events.publish('qualified_audit_updated')
            await self.audit(job)

    async def audit(self, job):
        inspector = PumpSwapAudit(self.rpc)
        try:
            initial_quote = self.db.audit_market_quote(job['pair_id'])
            status, reason, result = await asyncio.wait_for(inspector.run(job['pool_address']), AUDIT_TIMEOUT)
            if result.get('protocol') == 'PumpSwap':
                result['creator_withdrawal'] = creator_withdrawal(result, reason)
                quotes = [initial_quote, self.db.audit_market_quote(job['pair_id'])]
                if (not add_usd_valuation(result, quotes) and self.quote_lookup is not None and
                        self.db.get_pair(job['pair_id']) is not None):
                    try:
                        quote = await asyncio.wait_for(self.quote_lookup(job['pool_address']), 5)
                    except (asyncio.TimeoutError, httpx.HTTPError, RuntimeError, ValueError, TypeError, AttributeError):
                        quote = None
                    add_usd_valuation(result, [self.db.audit_market_quote(job['pair_id']), quote])
            saved = self.db.save_liquidity_audit(job, status, reason=reason, result=result)
        except Deferred as exc:
            saved = self.db.save_liquidity_audit(job, 'pending', reason='rpc_budget',
                                                delay=exc.seconds, deferred=True)
        except (AuditRpcError, asyncio.TimeoutError) as exc:
            reason = exc.reason if isinstance(exc, AuditRpcError) else 'rpc_timeout'
            retryable = exc.retry if isinstance(exc, AuditRpcError) else True
            delay = max(5 * 2 ** (job['attempt_count'] - 1), getattr(exc, 'delay', 0))
            if reason == 'rpc_rate_limit':
                self.budget.set_state('liquidity_audit:blocked', time.time() + delay)
            if retryable and job['attempt_count'] < MAX_ATTEMPTS:
                saved = self.db.save_liquidity_audit(job, 'pending', reason=reason, delay=delay)
            else:
                saved = self.db.save_liquidity_audit(job, 'error', reason=reason)
        except Exception:
            # Keep provider payloads and credential-bearing URLs out of logs.
            logger.error('Liquidity audit failed unexpectedly for pair id %s', job['pair_id'])
            saved = self.db.save_liquidity_audit(job, 'error', reason='audit_failed')
        if saved:
            self.events.publish('qualified_audit_updated')
