"""Compact liquidity indicators derived from saved audit evidence."""
from collections import defaultdict

WSOL = 'So11111111111111111111111111111111111111112'
HOUR_MS = 3_600_000


def percent(value):
    return value if type(value) in (int, float) and 0 <= value <= 100 else None


def summarize_audit(status, result):
    if status != 'complete' or not result or result.get('coverage_complete') is not True:
        return None

    summary = {'observed_at': result.get('observed_at')}
    withdrawal = percent(result.get('withdrawable_pct'))
    creator = percent(result.get('creator_control_pct'))
    if withdrawal is not None:
        summary['withdrawable'] = {'pct': withdrawal}
        if result.get('withdrawable_usd') is not None:
            summary['withdrawable']['usd'] = result['withdrawable_usd']
    if creator is not None:
        summary['creator'] = {'pct': creator}
        permission = result.get('creator_withdrawal') or {}
        if permission.get('pct') == creator and permission.get('usd') is not None:
            summary['creator']['usd'] = permission['usd']

    unlock = result.get('next_unlock')
    observed_at = summary['observed_at']
    if (isinstance(unlock, dict) and unlock.get('verified') is True and
            type(unlock.get('at')) is int and type(observed_at) is int and unlock['at'] >= observed_at):
        summary['next_unlock'] = {
            'kind': 'scheduled', 'at': unlock['at'], 'pct': percent(unlock.get('pct')),
        }

    evidence = result.get('evidence') or {}
    # Reconcile owner totals against the mint before claiming an exact ranking
    # or absence of locks. Multiple token accounts can share a single owner.
    holders = evidence.get('holders')
    if not isinstance(holders, list):
        return summary
    try:
        supply = int(evidence['mint_lp_supply_raw'])
        pool_supply = int(evidence['protocol_lp_supply_raw'])
        owners = defaultdict(int)
        for holder in holders:
            if holder.get('verified_redeemable') is not True or not holder.get('owner'):
                return summary
            balance = int(holder['balance_raw'])
            if balance <= 0:
                return summary
            owners[holder['owner']] += balance
    except (KeyError, TypeError, ValueError):
        return summary
    if not 0 <= supply <= pool_supply or not pool_supply or sum(owners.values()) != supply:
        return summary

    largest = max(owners.values(), default=0)
    summary['largest_owner'] = {
        'pct': 100 * largest / supply if supply else 0,
        'pool_pct': 100 * largest / pool_supply,
    }

    if unlock is None:
        # Every outstanding LP unit was verified redeemable at the snapshot.
        summary['next_unlock'] = {'kind': 'none'}

    sol_side = next((side for side in ('base', 'quote') if evidence.get(f'{side}_mint') == WSOL), None)
    if sol_side:
        if withdrawal is not None:
            raw = result.get(f'withdrawable_{sol_side}_raw')
            if isinstance(raw, str) and raw.isascii() and raw.isdecimal():
                summary['withdrawable']['sol_raw'] = raw
        if creator is not None:
            try:
                reserve = int(evidence[f'{sol_side}_reserve_raw'])
                direct_lp = owners.get(evidence.get('pool_creator'), 0)
                summary['creator']['sol_raw'] = str(reserve * direct_lp // pool_supply)
            except (KeyError, TypeError, ValueError):
                pass
    return summary


def colored_indicators(summary, settings):
    if not summary:
        return None
    indicators = {}
    for key, (green, yellow) in (
        ('withdrawable', settings.audit_withdrawable_thresholds),
        ('creator', settings.audit_creator_thresholds),
        ('largest_owner', settings.audit_largest_owner_thresholds),
    ):
        value = summary.get(key)
        if value:
            pct = value['pct']
            indicators[key] = {**value, 'color': 'green' if pct <= green else 'yellow' if pct <= yellow else 'red'}

    unlock = summary.get('next_unlock')
    if unlock:
        if unlock['kind'] == 'none':
            indicators['next_unlock'] = {**unlock, 'color': 'green'}
        else:
            hours = (unlock['at'] - summary['observed_at']) / HOUR_MS
            red, yellow = settings.audit_unlock_hours
            color = 'red' if hours < red else 'yellow' if hours <= yellow else 'green'
            indicators['next_unlock'] = {**unlock, 'hours': hours, 'color': color}
    return indicators
