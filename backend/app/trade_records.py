import csv
from datetime import datetime, timezone
from decimal import Context, Decimal, InvalidOperation, localcontext
from io import StringIO
import re
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field

CSV_FIELDS = ('trade_ref', 'pair', 'side', 'quantity', 'entry', 'exit', 'tp', 'sl',
              'entry_time', 'exit_time', 'quote_currency')
METADATA = ('account', 'chain', 'token_mint', 'pool_address', 'strategy', 'notes',
            'costs', 'plan_revision_id', 'example_id')
ALIASES = {
    'symbol': 'pair', 'token': 'pair', 'direction': 'side', 'qty': 'quantity', 'size': 'quantity',
    'entry_price': 'entry', 'exit_price': 'exit', 'take_profit': 'tp', 'stop_loss': 'sl',
    'initial_stop_loss': 'sl', 'entry_date_time': 'entry_time', 'exit_date_time': 'exit_time',
    'entry_timestamp': 'entry_time', 'exit_timestamp': 'exit_time',
    'currency': 'quote_currency', 'reference': 'trade_ref', 'trade_reference': 'trade_ref',
}
TEMPLATE_ROWS = (
    ('T1', 'ABC/USD', 'long', '10', '5', '6', '7', '4.5',
     '2026-12-18T10:00:00Z', '2026-12-18T10:30:00Z', 'USD'),
    ('T2', 'DEF/USD', 'short', '5', '8', '9', '6', '9',
     '2026-12-18T11:00:00Z', '2026-12-18T11:45:00Z', 'USD'),
    ('T3', 'GHI/USD', 'long', '2', '4', '', '5', '3', '2026-12-18T12:00:00Z', '', 'USD'),
)


class TradeInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    trade_ref: Optional[str] = Field(None, max_length=120)
    pair: str = Field(max_length=120)
    side: Literal['long', 'short']
    quantity: str
    entry: str
    exit: Optional[str] = None
    tp: Optional[str] = None
    sl: Optional[str] = None
    entry_time: str
    exit_time: Optional[str] = None
    quote_currency: str = Field(max_length=24)
    account: Optional[str] = Field(None, max_length=120)
    chain: Optional[str] = Field(None, max_length=64)
    token_mint: Optional[str] = Field(None, max_length=200)
    pool_address: Optional[str] = Field(None, max_length=200)
    strategy: Optional[str] = Field(None, max_length=120)
    notes: Optional[str] = Field(None, max_length=10000)
    costs: Optional[str] = None
    plan_revision_id: Optional[int] = Field(None, gt=0)
    example_id: Optional[int] = Field(None, gt=0)


def timestamp(value, source_zone=None):
    try:
        if not re.match(r'^\d{4}-\d\d-\d\d[T ]\d\d:\d\d', value):
            raise ValueError
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('Use a date and time in ISO format.') from None
    if parsed.tzinfo is None:
        if source_zone is None:
            raise ValueError('Select a timezone for timestamps without an offset.')
        choices = [parsed.replace(tzinfo=source_zone, fold=fold) for fold in (0, 1)]
        if choices[0].utcoffset() != choices[1].utcoffset():
            raise ValueError('Use an explicit offset for this daylight-saving transition.')
        parsed = choices[0]
    try:
        return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except OverflowError:
        raise ValueError('Timestamp falls outside the supported range.') from None


def decimal_text(value):
    if value is None:
        return None
    if not value:
        return '0'
    formatted = format(value, 'f')
    return formatted.rstrip('0').rstrip('.') if '.' in formatted else formatted


def normalize_trade(payload, source_zone=None):
    trade = payload.model_dump()
    for key, value in trade.items():
        if isinstance(value, str):
            trade[key] = value.strip() or None
    if not trade['pair']:
        raise ValueError('Pair is required.')
    currency = (trade['quote_currency'] or '').upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9._-]{0,23}', currency):
        raise ValueError('Enter a quote currency, such as USD or USDC.')
    trade['quote_currency'] = currency

    for key in ('quantity', 'entry', 'exit', 'tp', 'sl', 'costs'):
        value = trade[key]
        if value is None and key not in ('quantity', 'entry'):
            continue
        try:
            if value is None or len(value) > 80 or not re.fullmatch(r'[+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?', value):
                raise InvalidOperation
            number = Decimal(value)
            if len(number.as_tuple().digits) > 38 or abs(number.as_tuple().exponent) > 38 or number.adjusted() > 30:
                raise InvalidOperation
        except InvalidOperation:
            raise ValueError(f'{key.capitalize()} must be a decimal within the supported precision.') from None
        if number < 0 or (not number and key != 'costs'):
            raise ValueError(f'{key.capitalize()} must be {"nonnegative" if key == "costs" else "positive"}.')
        trade[key] = decimal_text(number)

    if bool(trade['exit']) != bool(trade['exit_time']):
        raise ValueError('Enter both exit price and exit time to close the trade.')
    trade['entry_time'] = timestamp(trade['entry_time'] or '', source_zone)
    if trade['exit_time']:
        trade['exit_time'] = timestamp(trade['exit_time'], source_zone)
        if trade['exit_time'] < trade['entry_time']:
            raise ValueError('Exit time must be on or after entry time.')
    return trade


def calculate(trade):
    entry, quantity = Decimal(trade['entry']), Decimal(trade['quantity'])
    direction = 1 if trade['side'] == 'long' else -1
    risk = (entry - Decimal(trade['sl'])) * quantity * direction if trade['sl'] else None
    reward = (Decimal(trade['tp']) - entry) * quantity * direction if trade['tp'] else None
    risk = risk if risk and risk > 0 else None
    reward = reward if reward and reward > 0 else None
    gross = (Decimal(trade['exit']) - entry) * quantity * direction if trade['exit'] else None
    net = gross - Decimal(trade['costs']) if gross is not None and trade['costs'] is not None else None
    duration = None
    if trade['exit_time']:
        elapsed = datetime.fromisoformat(trade['exit_time']) - datetime.fromisoformat(trade['entry_time'])
        duration = elapsed.total_seconds()
    return {'risk': risk, 'reward': reward, 'reward_risk': reward / risk if reward and risk else None,
            'gross': gross, 'net': net, 'holding_seconds': duration,
            'gross_r': gross / risk if gross is not None and risk else None,
            'net_r': net / risk if net is not None and risk else None}


def trade_result(trade):
    with localcontext(Context(prec=96)):
        metrics = {key: decimal_text(value) if isinstance(value, Decimal) else value
                   for key, value in calculate(trade).items()}
    return {**trade, **metrics, 'status': 'closed' if trade['exit_time'] else 'open'}


def metrics(outcomes, multiples):
    count = len(outcomes)
    wins = [value for value in outcomes if value > 0]
    losses = [value for value in outcomes if value < 0]
    return {key: decimal_text(value) if isinstance(value, Decimal) else value for key, value in {
        'closed': count, 'wins': len(wins), 'losses': len(losses), 'breakeven': count - len(wins) - len(losses),
        'total': sum(outcomes, Decimal(0)) if count else None,
        'win_rate': Decimal(len(wins)) * 100 / count if count else None,
        'average_win': sum(wins) / len(wins) if wins else None,
        'average_loss': abs(sum(losses)) / len(losses) if losses else None,
        'expectancy': sum(outcomes) / count if count else None,
        'average_r': sum(multiples) / len(multiples) if multiples else None,
        'risk_count': len(multiples),
        'profit_factor': sum(wins, Decimal(0)) / abs(sum(losses)) if losses else None,
    }.items()}


def analyze(trades, basis):
    with localcontext(Context(prec=96)):
        results = [(trade, calculate(trade)) for trade in trades]
        net_available = bool(results) and all(result['net'] is not None for _, result in results)
        basis = basis if net_available else 'gross'
        outcomes, multiples, curve, setups = [], [], [], {}
        running = Decimal(0)
        for trade, result in results:
            pnl, multiple = result[basis], result[f'{basis}_r']
            outcomes.append(pnl)
            running += pnl
            curve.append({'time': trade['exit_time'], 'total': decimal_text(running)})
            if multiple is not None:
                multiples.append(multiple)
            if trade['strategy']:
                values, ratios = setups.setdefault(trade['strategy'], ([], []))
                values.append(pnl)
                if multiple is not None:
                    ratios.append(multiple)
        return {'basis': basis, 'net_available': net_available, 'metrics': metrics(outcomes, multiples),
                'curve': curve, 'setups': [{'strategy': name, **metrics(*samples)}
                                           for name, samples in sorted(setups.items())]}


def csv_records(content, source_timezone):
    zone = None
    if source_timezone:
        try:
            zone = ZoneInfo(source_timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('Use a timezone such as UTC or America/New_York.') from None
    reader = csv.reader(StringIO(content.lstrip('\ufeff'), newline=''), strict=True)
    headings = next(reader, [])
    keys = [re.sub(r'[^a-z0-9]+', '_', col.strip().lower()).strip('_') for col in headings]
    mapping = [ALIASES.get(key, key) if ALIASES.get(key, key) in CSV_FIELDS else None for key in keys]
    mapped = [key for key in mapping if key]
    if len(set(mapped)) != len(mapped):
        raise ValueError('Multiple columns map to the same trade field.')
    if not {'pair', 'side', 'quantity', 'entry', 'entry_time'}.issubset(mapped):
        raise ValueError('The CSV must include pair, side, quantity, entry and entry time columns.')
    rows = []
    for row in reader:
        if row and any(value.strip() for value in row):
            rows.append((reader.line_num, row))
        if len(rows) > 2000:
            raise ValueError('Import at most 2,000 trades at a time.')
    return list(zip(headings, mapping)), rows, zone


def spreadsheet_text(value):
    # Protect text cells when the CSV is opened in a spreadsheet.
    return "'" + value if value and value.startswith(('=', '+', '-', '@', "'")) else value


def csv_output(rows):
    buffer = StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(CSV_FIELDS)
    writer.writerows([spreadsheet_text(value) if key in ('pair', 'trade_ref') else value
                      for key, value in zip(CSV_FIELDS, row)] for row in rows)
    return buffer.getvalue()
