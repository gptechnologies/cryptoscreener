"""Pool-creation allowlist, verified with Helius describeProgram 2026-10-04.

Only creation instructions are subscribed, never swaps or all-program logs.
Names and decoded roles are from https://www.helius.dev/docs/parsed-streams/quickstart.
Program addresses are public mainnet deployments. Unknown schemas fail closed.
"""
import json
from pathlib import Path
import re

# program: (display name, pool account role, creation instruction names)
PROGRAMS = {
    'pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA':
        ('PumpSwap', 'pool', ('create_pool',)),
    'cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG':
        ('Meteora DAMM v2', 'pool', ('initialize_pool', 'initialize_customizable_pool', 'initialize_pool_with_dynamic_config')),
    'LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo':
        ('Meteora DLMM', 'lb_pair', ('initialize_lb_pair', 'initialize_lb_pair2', 'initialize_customizable_permissionless_lb_pair', 'initialize_customizable_permissionless_lb_pair2', 'initialize_permission_lb_pair')),
    'CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C':
        ('Raydium CPMM', 'pool_state', ('initialize', 'initialize_with_permission')),
    'CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK':
        ('Raydium CLMM', 'pool_state', ('create_pool', 'create_customizable_pool', 'create_permissioned_pool')),
    'whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc':
        ('Orca Whirlpool', 'whirlpool', ('initialize_pool', 'initialize_pool_v2', 'initialize_pool_with_adaptive_fee')),
    'Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB':
        ('Meteora DAMM v1', 'pool', ('initialize_customizable_permissionless_constant_product_pool', 'initialize_permissioned_pool', 'initialize_permissionless_constant_product_pool_with_config', 'initialize_permissionless_constant_product_pool_with_config2', 'initialize_permissionless_pool', 'initialize_permissionless_pool_with_fee_tier')),
    '6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P':
        ('Pump.fun', 'bonding_curve', ('create', 'create_v2')),
}
ADDRESS = re.compile(r'^[1-9A-HJ-NP-Za-km-z]{32,44}$')
ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
RAW_LAYOUTS = json.loads(Path(__file__).with_name('pump-layouts.json').read_text())


def decode58(value):
    number = 0
    for char in value:
        number = number * 58 + ALPHABET.index(char)
    return b'\0' * (len(value) - len(value.lstrip('1'))) + number.to_bytes((number.bit_length() + 7) // 8, 'big')


def pool_address(instruction):
    program = instruction.get('programId')
    spec = PROGRAMS.get(program)
    if not spec or instruction.get('instructionName') not in spec[2]:
        return None
    accounts = (instruction.get('decoded') or {}).get('accounts') or []
    address = next((a.get('pubkey') for a in accounts if a.get('name') == spec[1]), None)
    # Official pinned layout snapshots are used only after an exact program,
    # instruction discriminator and minimum account-count check.
    layout = RAW_LAYOUTS.get(program, {}).get('instructions', {}).get(instruction.get('instructionName'))
    if not address and layout:
        raw = instruction.get('rawAccounts') or []
        try:
            data = decode58(instruction.get('rawData', ''))
            if len(raw) >= layout['account_count'] and data[:8] == bytes(layout['discriminator']):
                address = raw[layout['pool_index']]
        except (ValueError, TypeError):
            pass
    return address if isinstance(address, str) and ADDRESS.fullmatch(address) else None
