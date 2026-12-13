"""PumpSwap withdrawal accounting pinned to @pump-fun/pump-swap-sdk 2.1.0.

See src/sdk/{offlinePumpAmm,pda,withdraw}.ts and the accompanying pump_amm IDL.
"""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import hashlib

from .db import now_ms
from .providers.programs import ALPHABET, ADDRESS, decode58

PUMPSWAP = 'pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA'
PUMP = '6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P'
GLOBAL = 'ADyA8hdefvWN2dbGGWFotbzWxrAvLW83WG6QCVXvJKqw'
SYSTEM = '11111111111111111111111111111111'
TOKEN = 'TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA'
TOKEN_2022 = 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'
POOL_DISCRIMINATOR = bytes((241, 154, 109, 4, 17, 177, 109, 188))
GLOBAL_DISCRIMINATOR = bytes((149, 8, 156, 202, 160, 252, 176, 217))
POOL_LEGACY_SIZES = (211, 243, 244, 245, 261, 270, 271)
POOL_SIZE = 287
MINT_EXTENSIONS = {'metadataPointer', 'tokenMetadata', 'mintCloseAuthority'}
ACCOUNT_EXTENSIONS = {'immutableOwner'}
COMMITMENT = 'finalized'
METHOD_VERSION = 'pumpswap-sdk-2.1.0-v1'
HOLDER_PAGE_SIZE = 15
HOLDER_PAGES = 3
ED25519_FIELD = 2**255 - 19
ED25519_D = -121665 * pow(121666, -1, ED25519_FIELD) % ED25519_FIELD


class Unverified(ValueError):
    """A sanitized evidence failure suitable for the public report."""


def pubkey(value):
    if not isinstance(value, str) or not ADDRESS.fullmatch(value):
        raise Unverified('invalid_address')
    raw = decode58(value)
    if len(raw) != 32:
        raise Unverified('invalid_address')
    return raw


def encode58(raw):
    number = int.from_bytes(raw, 'big')
    digits = []
    while number:
        number, digit = divmod(number, 58)
        digits.append(ALPHABET[digit])
    return '1' * (len(raw) - len(raw.lstrip(b'\0'))) + ''.join(reversed(digits))


def on_curve(key):
    encoded = int.from_bytes(key, 'little')
    y = encoded & ((1 << 255) - 1)
    if y >= ED25519_FIELD:
        return False
    yy = y * y % ED25519_FIELD
    numerator, denominator = yy - 1, (ED25519_D * yy + 1) % ED25519_FIELD
    # x² = (y² − 1) / (d y² + 1). Test for a square without inversion.
    if numerator == 0:
        return encoded >> 255 == 0
    return pow(numerator * denominator % ED25519_FIELD, (ED25519_FIELD - 1) // 2, ED25519_FIELD) == 1


def pda_hash(program, seeds, bump):
    return hashlib.sha256(b''.join((*seeds, bytes([bump]), pubkey(program), b'ProgramDerivedAddress'))).digest()


def pda(program, *seeds):
    for bump in range(255, -1, -1):
        key = pda_hash(program, seeds, bump)
        if not on_curve(key):
            return encode58(key)
    raise Unverified('invalid_pool_identity')


def raw_account(account, owner, discriminator):
    if not isinstance(account, dict) or account.get('owner') != owner or account.get('executable') is not False:
        raise Unverified('invalid_linked_account')
    data = account.get('data')
    if not isinstance(data, list) or len(data) != 2 or data[1] != 'base64':
        raise Unverified('unrecognized_layout')
    try:
        raw = base64.b64decode(data[0], validate=True)
    except (binascii.Error, TypeError, ValueError):
        raise Unverified('unrecognized_layout') from None
    if not raw.startswith(discriminator):
        raise Unverified('unrecognized_layout')
    return raw


def uint(raw, start):
    return int.from_bytes(raw[start:start + 8], 'little')


@dataclass(frozen=True)
class Pool:
    base: str
    quote: str
    lp: str
    base_vault: str
    quote_vault: str
    creator: str
    migrated: bool
    lp_supply: int
    quote_fees: int

    @property
    def accounts(self):
        return (self.base, self.quote, self.lp, self.base_vault, self.quote_vault)

    @classmethod
    def read(cls, address, account):
        raw = raw_account(account, PUMPSWAP, POOL_DISCRIMINATOR)
        if len(raw) not in POOL_LEGACY_SIZES and (len(raw) < POOL_SIZE or any(raw[POOL_SIZE:])):
            raise Unverified('unrecognized_layout')
        creator, base, quote, lp, base_vault, quote_vault = (raw[i:i+32] for i in range(11, 203, 32))
        index = raw[9:11]
        expected = pda(PUMPSWAP, b'pool', index, creator, base, quote)
        if expected != address or pda(PUMPSWAP, b'pool_lp_mint', pubkey(address)) != encode58(lp):
            raise Unverified('invalid_pool_identity')
        if len({base, quote, lp, base_vault, quote_vault}) != 5:
            raise Unverified('invalid_pool_identity')
        migrated = index == b'\0\0' and encode58(creator) == pda(PUMP, b'pool-authority', base)
        fees = uint(raw, 271) + uint(raw, 279) if len(raw) >= POOL_SIZE else 0
        return cls(encode58(base), encode58(quote), encode58(lp), encode58(base_vault),
                   encode58(quote_vault), encode58(creator), migrated, uint(raw, 203), fees)


def token_info(account, kind, expected_program=None):
    if not isinstance(account, dict) or account.get('executable') is not False:
        raise Unverified('invalid_linked_account')
    program = account.get('owner')
    if program not in (TOKEN, TOKEN_2022) or (expected_program and program != expected_program):
        raise Unverified('invalid_linked_account')
    data = account.get('data')
    parsed = data.get('parsed') if isinstance(data, dict) else None
    info = parsed.get('info') if isinstance(parsed, dict) and parsed.get('type') == kind else None
    if not isinstance(info, dict):
        raise Unverified('invalid_linked_account')
    return program, info


def extensions_supported(info, allowed):
    extensions = info.get('extensions', [])
    return isinstance(extensions, list) and all(
        isinstance(extension, dict) and extension.get('extension') in allowed for extension in extensions
    )


def amount(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 20:
        raise Unverified('invalid_linked_account')
    parsed = int(value)
    if parsed >= 2**64:
        raise Unverified('invalid_linked_account')
    return parsed


def vault_amount(account, program, mint, pool_address):
    _, info = token_info(account, 'account', program)
    if (info.get('mint') != mint or info.get('owner') != pool_address or
            info.get('state') != 'initialized' or info.get('delegate') or
            not extensions_supported(info, ACCOUNT_EXTENSIONS)):
        raise Unverified('unsupported_token_rules')
    return amount(info.get('tokenAmount', {}).get('amount'))


@dataclass(frozen=True)
class Reserves:
    base: int
    quote: int
    mint_supply: int
    withdrawals_paused: bool
    base_decimals: int | None
    quote_decimals: int | None

    @classmethod
    def read(cls, address, pool, linked):
        global_config, base, quote, lp, base_vault, quote_vault = linked
        global_raw = raw_account(global_config, PUMPSWAP, GLOBAL_DISCRIMINATOR)
        if len(global_raw) <= 56:
            raise Unverified('unrecognized_layout')
        base_program, base_info = token_info(base, 'mint')
        quote_program, quote_info = token_info(quote, 'mint')
        _, lp_info = token_info(lp, 'mint', TOKEN_2022)
        for info in (base_info, quote_info, lp_info):
            if info.get('isInitialized') is not True or not extensions_supported(info, MINT_EXTENSIONS):
                raise Unverified('unsupported_token_rules')
        if lp_info.get('mintAuthority') != address:
            raise Unverified('invalid_linked_account')
        mint_supply = amount(lp_info.get('supply'))
        base_reserve = vault_amount(base_vault, base_program, pool.base, address)
        quote_reserve = vault_amount(quote_vault, quote_program, pool.quote, address) - pool.quote_fees
        if quote_reserve < 0 or mint_supply > pool.lp_supply or not pool.lp_supply:
            raise Unverified('inconsistent_supply')
        decimals = [info.get('decimals') for info in (base_info, quote_info)]
        return cls(base_reserve, quote_reserve, mint_supply, bool(global_raw[56] & 4),
                   *(value if type(value) is int and 0 <= value <= 255 else None for value in decimals))


def holder_evidence(address, account, mint, authorities):
    if account is None:
        return None
    _, info = token_info(account, 'account', TOKEN_2022)
    if info.get('mint') != mint:
        raise Unverified('inconsistent_supply')
    balance = amount(info.get('tokenAmount', {}).get('amount'))
    if not balance:
        return None
    owner = info.get('owner')
    owner_key = pubkey(owner)
    delegate = info.get('delegate')
    delegated = amount(info.get('delegatedAmount', {}).get('amount')) if delegate else 0
    if delegate:
        pubkey(delegate)
    owner_account = authorities.get(owner)
    ordinary_owner = (owner in authorities and owner != SYSTEM and on_curve(owner_key) and
                      (owner_account is None or
                       (owner_account.get('owner') == SYSTEM and owner_account.get('executable') is False)))
    redeemable = (ordinary_owner and info.get('state') == 'initialized' and
                  extensions_supported(info, ACCOUNT_EXTENSIONS))
    return {'address': address, 'owner': owner, 'delegate': delegate, 'delegated_raw': str(delegated),
            'balance_raw': str(balance), 'verified_redeemable': redeemable}


def result_for(pool, reserves, holders):
    total_seen = sum(int(holder['balance_raw']) for holder in holders)
    if total_seen > reserves.mint_supply:
        raise Unverified('inconsistent_supply')
    verified = sum(int(holder['balance_raw']) for holder in holders if holder['verified_redeemable'])
    complete = verified == reserves.mint_supply
    if reserves.withdrawals_paused and reserves.mint_supply:
        return 'unknown', 'withdrawals_paused', {'coverage_complete': False}
    if reserves.base == reserves.quote == 0:
        return 'unknown', 'empty_reserves', {'coverage_complete': False}

    # PumpSwap withdrawInputs uses floor(vault reserve * LP / Pool.lp_supply).
    share = verified * 100 / pool.lp_supply
    metrics = {
        'coverage_complete': complete,
        'withdrawable_pct': share if complete else None,
        'withdrawable_lower_bound_pct': share if verified and not complete else None,
        'withdrawable_base_raw': str(reserves.base * verified // pool.lp_supply) if complete or verified else None,
        'withdrawable_quote_raw': str(reserves.quote * verified // pool.lp_supply) if complete or verified else None,
        'creator_control_pct': None,
    }
    if complete and not pool.migrated and pool.creator != SYSTEM and on_curve(pubkey(pool.creator)):
        # Report the direct pool-creator holdings. A separate delegated authority
        # prevents a complete attribution under the supported withdrawal model.
        if not any(holder['delegate'] for holder in holders):
            creator_lp = sum(int(holder['balance_raw']) for holder in holders if holder['owner'] == pool.creator)
            metrics['creator_control_pct'] = creator_lp * 100 / pool.lp_supply

    if not complete:
        return 'unknown', 'unverified_lp_control' if total_seen == reserves.mint_supply else 'incomplete_lp_scan', metrics
    if verified == 0:
        return 'complete', 'zero_outstanding_lp', {**metrics, 'classification': 'protected_from_lp_withdrawal'}
    return 'complete', 'outstanding_redeemable_lp', {
        **metrics, 'classification': 'withdrawable' if verified == pool.lp_supply else 'partially_withdrawable',
    }


def creator_withdrawal(result, reason):
    """Describe the recorded pool creator's verified direct withdrawal rights."""
    evidence = result.get('evidence') or {}
    if ((reason == 'withdrawals_paused' and evidence.get('withdrawals_paused') is True) or
            (reason == 'zero_outstanding_lp' and result.get('withdrawable_pct') == 0)):
        return {'status': 'no', 'pct': 0, 'base_raw': '0', 'quote_raw': '0', 'basis': reason}

    exact = result.get('creator_control_pct')
    if exact == 0:
        return {'status': 'no', 'pct': 0, 'base_raw': '0', 'quote_raw': '0', 'basis': 'direct_pool_creator'}

    creator = evidence.get('pool_creator')
    verified_pool_share = result.get('withdrawable_pct')
    if verified_pool_share is None:
        verified_pool_share = result.get('withdrawable_lower_bound_pct')
    if creator and evidence.get('canonical_migration_pool') is False and verified_pool_share:
        direct_lp = sum(int(holder['balance_raw']) for holder in evidence.get('holders', [])
                        if holder.get('owner') == creator and holder.get('verified_redeemable') is True)
        if direct_lp:
            try:
                pool_supply = int(evidence['protocol_lp_supply_raw'])
                base = int(evidence['base_reserve_raw']) * direct_lp // pool_supply
                quote = int(evidence['quote_reserve_raw']) * direct_lp // pool_supply
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                return {'status': 'unknown'}
            if base or quote:
                return {'status': 'yes', 'pct': direct_lp * 100 / pool_supply,
                        'lower_bound': exact is None, 'base_raw': str(base), 'quote_raw': str(quote),
                        'basis': 'direct_pool_creator'}
            if exact is not None:
                return {'status': 'no', 'pct': 0, 'base_raw': '0', 'quote_raw': '0', 'basis': 'below_withdrawal_unit'}
    return {'status': 'unknown'}


class PumpSwapAudit:
    def __init__(self, rpc):
        self.rpc = rpc
        self.slots = []
        self.result = {'commitment': COMMITMENT, 'method_version': METHOD_VERSION}

    async def read(self, method, params):
        result = await self.rpc.call(method, params)
        slot = result.get('context', {}).get('slot')
        if type(slot) is not int or slot < 0 or (self.slots and slot < max(self.slots)):
            raise Unverified('inconsistent_slot')
        self.slots.append(slot)
        return result.get('value')

    def config(self):
        return {'encoding': 'jsonParsed', 'commitment': COMMITMENT,
                **({'minContextSlot': max(self.slots)} if self.slots else {})}

    async def accounts(self, addresses):
        values = await self.read('getMultipleAccounts', [addresses, self.config()])
        if not isinstance(values, list) or len(values) != len(addresses):
            raise Unverified('invalid_linked_account')
        return values

    async def holder_addresses(self, mint):
        accounts = {}
        cursor = None
        for _ in range(HOLDER_PAGES):
            config = {**self.config(), 'withContext': True, 'limit': HOLDER_PAGE_SIZE,
                      'filters': [{'memcmp': {'offset': 0, 'bytes': mint}}]}
            if cursor:
                config['paginationKey'] = cursor
            page = await self.read('getProgramAccountsV2', [TOKEN_2022, config])
            items = page.get('accounts') if isinstance(page, dict) else None
            if not isinstance(items, list) or len(items) > HOLDER_PAGE_SIZE:
                raise Unverified('incomplete_lp_scan')
            for item in items:
                address = item.get('pubkey') if isinstance(item, dict) else None
                pubkey(address)
                _, info = token_info(item.get('account'), 'account', TOKEN_2022)
                owner = info.get('owner')
                pubkey(owner)
                accounts[address] = owner
            next_cursor = page.get('paginationKey')
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        return accounts

    async def inspect(self, address):
        pubkey(address)
        account = await self.read('getAccountInfo', [address, self.config()])
        if account is None:
            raise Unverified('pool_account_missing')
        program = account.get('owner')
        pubkey(program)
        self.result['program'] = program
        if program != PUMPSWAP:
            return 'unsupported', 'unsupported_program'
        self.result['protocol'] = 'PumpSwap'
        initial = Pool.read(address, account)
        addresses = [address, GLOBAL, *initial.accounts]
        pool_account, *linked = await self.accounts(addresses)
        pool = Pool.read(address, pool_account)
        if pool.accounts != initial.accounts:
            raise Unverified('invalid_pool_identity')
        reserves = Reserves.read(address, pool, linked)
        holders = []
        if reserves.mint_supply and not reserves.withdrawals_paused:
            accounts = await self.holder_addresses(pool.lp)
            owners = list(dict.fromkeys(accounts.values()))
            # Re-read supply, reserves, selected balances, and the expected
            # authorities in one bank. Changed owners are left unresolved.
            pool_account, *values = await self.accounts([*addresses, *accounts, *owners])
            pool = Pool.read(address, pool_account)
            if pool.accounts != initial.accounts:
                raise Unverified('invalid_pool_identity')
            reserves = Reserves.read(address, pool, values[:len(linked)])
            holder_values = values[len(linked):len(linked) + len(accounts)]
            authorities = dict(zip(owners, values[len(linked) + len(accounts):]))
            for account_address, value in zip(accounts, holder_values):
                holder = holder_evidence(account_address, value, pool.lp, authorities)
                if holder is not None:
                    holders.append(holder)

        self.result['evidence'] = {
            'pool': address, 'global_config': GLOBAL, 'lp_mint': pool.lp, 'base_mint': pool.base,
            'quote_mint': pool.quote, 'base_vault': pool.base_vault, 'quote_vault': pool.quote_vault,
            'pool_creator': pool.creator, 'canonical_migration_pool': pool.migrated,
            'protocol_lp_supply_raw': str(pool.lp_supply), 'mint_lp_supply_raw': str(reserves.mint_supply),
            'base_reserve_raw': str(reserves.base), 'quote_reserve_raw': str(reserves.quote),
            'base_decimals': reserves.base_decimals, 'quote_decimals': reserves.quote_decimals,
            'quote_fees_excluded_raw': str(pool.quote_fees), 'withdrawals_paused': reserves.withdrawals_paused,
            'holders': holders,
        }
        status, reason, metrics = result_for(pool, reserves, holders)
        self.result.update(metrics)
        return status, reason

    async def run(self, address):
        try:
            status, reason = await self.inspect(address)
        except Unverified as exc:
            status, reason = 'unknown', str(exc)
        if self.slots:
            self.result.update(observed_at=now_ms(), first_slot=min(self.slots), last_slot=max(self.slots))
        return status, reason, self.result
