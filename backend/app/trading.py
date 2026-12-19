import csv
from pathlib import Path
import sqlite3
from contextlib import closing
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .db import now_ms
from .trade_records import (
    CSV_FIELDS, METADATA, TEMPLATE_ROWS, TradeInput, analyze, csv_output, csv_records,
    normalize_trade, timestamp, trade_result,
)

router = APIRouter(prefix='/api')
TRADE_FIELDS = (*CSV_FIELDS, *METADATA)
MIGRATION = 'trading-workspace-v1'
SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS trading_migrations (name TEXT PRIMARY KEY)''',
    '''CREATE TABLE IF NOT EXISTS trading_plan (
        id INTEGER PRIMARY KEY CHECK(id=1), created_at INTEGER NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS trading_plan_revisions (
        id INTEGER PRIMARY KEY, plan_id INTEGER NOT NULL REFERENCES trading_plan(id),
        plan TEXT NOT NULL, risk TEXT NOT NULL, created_at INTEGER NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS trade_imports (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER NOT NULL,
        inserted INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0,
        skipped INTEGER NOT NULL DEFAULT 0, rejected INTEGER NOT NULL DEFAULT 0)''',
    '''CREATE TABLE IF NOT EXISTS recorded_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, trade_ref TEXT UNIQUE,
        pair TEXT NOT NULL, side TEXT NOT NULL, quantity TEXT NOT NULL,
        entry TEXT NOT NULL, exit TEXT, tp TEXT, sl TEXT, entry_time TEXT NOT NULL, exit_time TEXT,
        quote_currency TEXT NOT NULL, account TEXT, chain TEXT, token_mint TEXT, pool_address TEXT,
        strategy TEXT, notes TEXT, costs TEXT, plan_revision_id INTEGER REFERENCES trading_plan_revisions(id),
        example_id INTEGER REFERENCES trade_examples(id) ON DELETE SET NULL,
        source TEXT NOT NULL, import_id INTEGER REFERENCES trade_imports(id),
        version INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)''',
    '''CREATE INDEX IF NOT EXISTS recorded_trades_exit ON recorded_trades(quote_currency, exit_time)''',
)


def migration_applied(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name='trading_migrations'").fetchone() and (
        conn.execute('SELECT 1 FROM trading_migrations WHERE name=?', (MIGRATION,)).fetchone())


def backup_before_trading_migration(path):
    path = Path(path)
    if not path.is_file() or not path.stat().st_size or path.name == ':memory:':
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as source:
        if migration_applied(source):
            return
        backup = path.with_name(path.name + '.pre-trading-v1.bak')
        if not backup.exists():
            # SQLite's backup includes committed WAL contents and screenshot BLOBs.
            pending = backup.with_suffix('.tmp')
            with closing(sqlite3.connect(pending)) as destination:
                source.backup(destination)
            pending.replace(backup)


class PlanUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    plan: str = Field(max_length=100000)
    risk: str = Field(max_length=100000)
    revision_id: Optional[int] = None


class TradeEdit(TradeInput):
    version: int = Field(gt=0)


class ImportInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    content: str = Field(max_length=2_000_000)
    currency: str = Field('', max_length=24)
    source_timezone: str = Field('', max_length=120)
    approved_updates: dict[int, str] = Field(default_factory=dict, max_length=2000)


class Trading:
    def __init__(self, db):
        self.db = db
        self.conn = db.conn
        if not migration_applied(self.conn):
            with db.transaction():
                for statement in SCHEMA:
                    self.conn.execute(statement)
                if not any(row['name'] == 'plan_revision_id' for row in self.conn.execute('PRAGMA table_info(trade_examples)')):
                    self.conn.execute('ALTER TABLE trade_examples ADD COLUMN plan_revision_id INTEGER REFERENCES trading_plan_revisions(id)')
                self.conn.execute('INSERT OR IGNORE INTO trading_plan VALUES (1, ?)', (now_ms(),))
                self.conn.execute('INSERT INTO trading_migrations VALUES (?)', (MIGRATION,))

    def plan(self):
        row = self.conn.execute('''SELECT p.id, p.created_at, r.id AS revision_id,
            COALESCE(r.plan,'') AS plan, COALESCE(r.risk,'') AS risk, r.created_at AS updated_at
            FROM trading_plan p LEFT JOIN trading_plan_revisions r ON r.id=(
                SELECT MAX(id) FROM trading_plan_revisions WHERE plan_id=p.id)''').fetchone()
        return dict(row)

    def save_plan(self, data):
        with self.db.transaction():
            current = self.plan()
            if current['revision_id'] != data.revision_id:
                raise HTTPException(409, 'The plan changed in another session. Reload it before saving.')
            if current['plan'] != data.plan or current['risk'] != data.risk:
                self.conn.execute('''INSERT INTO trading_plan_revisions (plan_id, plan, risk, created_at)
                    VALUES (1, ?, ?, ?)''', (data.plan, data.risk, now_ms()))
            return self.plan()

    def all_trades(self):
        return [dict(row) for row in self.conn.execute('SELECT * FROM recorded_trades ORDER BY entry_time DESC, id DESC')]

    def trade(self, trade_id):
        row = self.conn.execute('SELECT * FROM recorded_trades WHERE id=?', (trade_id,)).fetchone()
        if row is None:
            raise HTTPException(404, 'Trade not found.')
        return dict(row)

    def validate_links(self, data):
        for key, table in (('plan_revision_id', 'trading_plan_revisions'), ('example_id', 'trade_examples')):
            if data[key] and not self.conn.execute(f'SELECT 1 FROM {table} WHERE id=?', (data[key],)).fetchone():
                raise HTTPException(422, f'The selected {key.replace("_id", "").replace("_", " ")} does not exist.')

    def write(self, data, *, trade_id=None, source='manual', import_id=None):
        values = [data[key] for key in TRADE_FIELDS]
        timestamp_ms = now_ms()
        if trade_id is None:
            columns = ', '.join((*TRADE_FIELDS, 'source', 'import_id', 'created_at', 'updated_at'))
            placeholders = ', '.join('?' for _ in range(len(values) + 4))
            cursor = self.conn.execute(f'INSERT INTO recorded_trades ({columns}) VALUES ({placeholders})',
                                       (*values, source, import_id, timestamp_ms, timestamp_ms))
            trade_id = cursor.lastrowid
        else:
            assignments = ', '.join(f'{key}=?' for key in TRADE_FIELDS)
            self.conn.execute(f'''UPDATE recorded_trades SET {assignments}, updated_at=?,
                import_id=COALESCE(?, import_id), version=version+1 WHERE id=?''',
                (*values, timestamp_ms, import_id, trade_id))
        return self.trade(trade_id)

    def manual_trade(self, payload, trade_id=None):
        try:
            data = normalize_trade(payload)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        try:
            with self.db.transaction():
                if trade_id is not None and self.trade(trade_id)['version'] != payload.version:
                    raise HTTPException(409, 'This trade changed in another session. Reopen it before saving.')
                self.validate_links(data)
                return trade_result(self.write(data, trade_id=trade_id))
        except sqlite3.IntegrityError:
            raise HTTPException(409, 'That trade reference is already in use.') from None

    def delete(self, trade_id, version):
        with self.db.transaction():
            self.trade(trade_id)
            if not self.conn.execute('DELETE FROM recorded_trades WHERE id=? AND version=?', (trade_id, version)).rowcount:
                raise HTTPException(409, 'This trade changed in another session. Reopen it before deleting.')

    def import_csv(self, request, commit=False):
        try:
            mapping, rows, zone = csv_records(request.content, request.source_timezone)
        except (ValueError, csv.Error) as error:
            raise HTTPException(422, str(error)) from None
        with self.db.transaction():
            existing = self.all_trades()
            by_ref = {row['trade_ref']: row for row in existing if row['trade_ref']}
            fingerprints = {tuple(row[key] for key in CSV_FIELDS[1:]) for row in existing}
            possible = {(row['pair'].casefold(), row['side'], row['entry_time']) for row in existing}
            seen_refs, seen_inputs = {}, set()
            counts = dict(inserted=0, updated=0, skipped=0, rejected=0)
            batch = self.conn.execute('INSERT INTO trade_imports (created_at) VALUES (?)',
                                      (now_ms(),)).lastrowid if commit else None
            preview = []
            for line, raw in rows:
                row = {'line': line, 'status': 'insert'}
                try:
                    if len(raw) != len(mapping):
                        raise ValueError('Number of cells does not match the header.')
                    data = {key: value.strip() for (_, key), value in zip(mapping, raw) if key}
                    for key in ('pair', 'trade_ref'):
                        value = data.get(key, '')
                        if len(value) > 1 and value[0] == "'" and value[1] in "=+-@'":
                            data[key] = value[1:]
                    data['side'] = data.get('side', '').lower()
                    data['quote_currency'] = data.get('quote_currency') or request.currency
                    trade = normalize_trade(TradeInput(**data), zone)
                    row['inputs'] = {key: trade[key] for key in CSV_FIELDS}
                    fingerprint = tuple(trade[key] for key in CSV_FIELDS[1:])
                    ref = trade['trade_ref']
                    prior = by_ref.get(ref)
                    identity = (trade['pair'].casefold(), trade['side'], trade['entry_time'])
                    if ref and ref in seen_refs:
                        if seen_refs[ref] != fingerprint:
                            raise ValueError('This reference has conflicting rows in the file.')
                        row.update(status='skip', message='Repeated reference in this file.')
                    elif prior:
                        if fingerprint == tuple(prior[key] for key in CSV_FIELDS[1:]):
                            row.update(status='skip', message='This trade is already recorded.')
                        else:
                            row.update(status='review', message='Existing trade has different inputs.',
                                       approval=f"{prior['id']}:{prior['version']}",
                                       existing={key: prior[key] for key in CSV_FIELDS})
                    elif not ref and (fingerprint in fingerprints or fingerprint in seen_inputs):
                        row.update(status='skip', message='Possible duplicate with identical inputs. Supply a distinct reference for a separate trade.')
                    elif not ref and identity in possible:
                        row['message'] = 'Possible duplicate with the same pair, side and entry time.'
                    if ref:
                        seen_refs[ref] = fingerprint
                    seen_inputs.add(fingerprint)
                    possible.add(identity)
                    if row['status'] == 'insert':
                        if commit:
                            self.write(trade, source='csv', import_id=batch)
                        counts['inserted'] += 1
                    elif row['status'] == 'review':
                        if commit and request.approved_updates.get(line) == row['approval']:
                            self.write({**prior, **row['inputs']}, trade_id=prior['id'], import_id=batch)
                            counts['updated'] += 1
                        elif commit:
                            counts['skipped'] += 1
                    else:
                        counts['skipped'] += 1
                except ValidationError as error:
                    issue = error.errors()[0]
                    row.update(status='reject', message=f"{issue['loc'][0]} · {issue['msg']}")
                    counts['rejected'] += 1
                except ValueError as error:
                    row.update(status='reject', message=str(error))
                    counts['rejected'] += 1
                if not commit:
                    preview.append(row)
            if commit:
                self.conn.execute('''UPDATE trade_imports SET inserted=?, updated=?, skipped=?, rejected=? WHERE id=?''',
                                  (*counts.values(), batch))
                return {**counts, 'batch_id': batch}
            return {'mapping': mapping, 'rows': preview, **counts}


def store(request):
    return request.app.state.trading


@router.get('/trading-plan')
async def get_plan(request: Request):
    return store(request).plan()


@router.patch('/trading-plan')
async def save_plan(request: Request, data: PlanUpdate):
    return store(request).save_plan(data)


@router.get('/trades')
async def list_trades(request: Request):
    return {'trades': [trade_result(trade) for trade in store(request).all_trades()]}


def download(name, content):
    return Response(content, media_type='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{name}.csv"', 'Cache-Control': 'no-store'})


@router.get('/trades/template.csv')
async def trade_template():
    return download('chainideas-trade-template', csv_output(TEMPLATE_ROWS))


@router.get('/trades/export.csv')
async def export_trades(request: Request):
    return download('chainideas-trades', csv_output(
        tuple(row[key] for key in CSV_FIELDS) for row in store(request).all_trades()))


@router.post('/trades/import/preview')
async def preview_import(request: Request, data: ImportInput):
    return store(request).import_csv(data)


@router.post('/trades/import')
async def commit_import(request: Request, data: ImportInput):
    return store(request).import_csv(data, commit=True)


@router.post('/trades', status_code=201)
async def create_trade(request: Request, data: TradeInput):
    return store(request).manual_trade(data)


@router.patch('/trades/{trade_id}')
async def edit_trade(request: Request, trade_id: int, data: TradeEdit):
    return store(request).manual_trade(data, trade_id)


@router.delete('/trades/{trade_id}', status_code=204)
async def delete_trade(request: Request, trade_id: int, version: int):
    store(request).delete(trade_id, version)
    return Response(status_code=204)


@router.get('/trade-analysis')
async def trade_analysis(request: Request, currency: str = '', account: str = '', strategy: str = '',
                         start: str = '', end: str = '', basis: Literal['gross', 'net'] = 'gross'):
    try:
        start = timestamp(start) if start else None
        end = timestamp(end) if end else None
        if start and end and start >= end:
            raise ValueError('Choose an end date on or after the start date.')
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    rows = store(request).all_trades()
    currencies = sorted({row['quote_currency'] for row in rows})
    currency = currency or (currencies[0] if currencies else '')
    eligible = [row for row in rows if row['exit_time'] and row['quote_currency'] == currency
                and (not account or row['account'] == account) and (not strategy or row['strategy'] == strategy)
                and (not start or row['exit_time'] >= start) and (not end or row['exit_time'] < end)]
    eligible.sort(key=lambda row: (row['exit_time'], row['id']))
    return {**analyze(eligible, basis), 'currency': currency, 'currencies': currencies,
            'accounts': sorted({row['account'] for row in rows if row['account']}),
            'strategies': sorted({row['strategy'] for row in rows if row['strategy']})}
