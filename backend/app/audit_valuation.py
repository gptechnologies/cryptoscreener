"""Value verified reserve claims with a nearby DexScreener quote for the exact pool."""
from decimal import Decimal, DecimalException
import math

MAX_PRICE_GAP_MS = 60_000


def positive_decimal(value):
    try:
        parsed = Decimal(str(value))
        return parsed if parsed.is_finite() and parsed > 0 else None
    except DecimalException:
        return None


def dexscreener_quote(pair, quoted_at):
    if pair.get('chainId') != 'solana' or not pair.get('pairAddress'):
        return None
    base_token, quote_token = pair.get('baseToken'), pair.get('quoteToken')
    if not isinstance(base_token, dict) or not isinstance(quote_token, dict):
        return None
    base, quote = base_token.get('address'), quote_token.get('address')
    base_usd = positive_decimal(pair.get('priceUsd'))
    base_in_quote = positive_decimal(pair.get('priceNative'))
    if (not isinstance(base, str) or not base or not isinstance(quote, str) or not quote or
            base == quote or base_usd is None or base_in_quote is None):
        return None
    return {'pool': pair['pairAddress'], 'base_mint': base, 'quote_mint': quote,
            'base_usd': str(base_usd), 'base_in_quote': str(base_in_quote), 'quoted_at': quoted_at}


def matching_quotes(evidence, observed_at, quotes):
    if type(observed_at) is not int:
        return []
    mints = {evidence.get('base_mint'), evidence.get('quote_mint')}
    matches = [quote for quote in quotes if quote and quote['pool'] == evidence.get('pool') and
               {quote['base_mint'], quote['quote_mint']} == mints and
               abs(quote['quoted_at'] - observed_at) <= MAX_PRICE_GAP_MS]
    return sorted(matches, key=lambda quote: abs(quote['quoted_at'] - observed_at))


def add_usd_valuation(result, quotes):
    """Return False when a fresh matching quote could fill a positive claim."""
    creator = result.get('creator_withdrawal', {})
    claims = [
        (result, 'withdrawable_usd', result.get('withdrawable_base_raw'), result.get('withdrawable_quote_raw')),
        (creator, 'usd', creator.get('base_raw'), creator.get('quote_raw')),
    ]
    positive = []
    for target, field, base, quote in claims:
        if base is None or quote is None:
            continue
        if base == quote == '0':
            target[field] = 0
        else:
            positive.append((target, field, int(base), int(quote)))

    evidence = result.get('evidence') or {}
    base_decimals, quote_decimals = evidence.get('base_decimals'), evidence.get('quote_decimals')
    if not positive or base_decimals is None or quote_decimals is None:
        return True
    for quote in matching_quotes(evidence, result.get('observed_at'), quotes):
        try:
            dex_base_usd = Decimal(quote['base_usd'])
            prices = {
                quote['base_mint']: dex_base_usd,
                quote['quote_mint']: dex_base_usd / Decimal(quote['base_in_quote']),
            }
            base_price = prices[evidence['base_mint']]
            quote_price = prices[evidence['quote_mint']]
            values = [float(Decimal(base).scaleb(-base_decimals) * base_price +
                            Decimal(quote_raw).scaleb(-quote_decimals) * quote_price)
                      for _, _, base, quote_raw in positive]
            if not all(math.isfinite(value) and value > 0 for value in values):
                continue
        except (DecimalException, OverflowError):
            continue
        for (target, field, _, _), value in zip(positive, values):
            target[field] = value
        result['valuation'] = {'source': 'DexScreener', 'quoted_at': quote['quoted_at'],
                               'base_usd_per_token': str(base_price), 'quote_usd_per_token': str(quote_price)}
        return True
    return False
