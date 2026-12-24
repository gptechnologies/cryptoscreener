"""Discovery evidence that outlives the scanner's active rows."""

from contextlib import closing
import csv
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo


SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_history (
    chain TEXT NOT NULL, pool_address TEXT NOT NULL, identity_verified INTEGER NOT NULL DEFAULT 0,
    token_name TEXT, symbol TEXT, token_address TEXT, dex TEXT, pool_created_at INTEGER,
    discovered_at INTEGER, first_source TEXT,
    initial_quote_at INTEGER, initial_market_cap_usd REAL, initial_liquidity_usd REAL,
    initial_quote_captured INTEGER NOT NULL DEFAULT 0,
    first_1m_volume_usd REAL, first_5m_volume_usd REAL, first_1h_volume_usd REAL,
    admitted_at INTEGER, qualified_at INTEGER, qualification_reason TEXT,
    watchlist_at INTEGER, watchlist_reason TEXT,
    PRIMARY KEY (chain, pool_address)
);
CREATE INDEX IF NOT EXISTS idx_discovery_history_date ON discovery_history(discovered_at, chain, pool_address);
CREATE TABLE IF NOT EXISTS discovery_history_sources (
    chain TEXT NOT NULL, pool_address TEXT NOT NULL, source TEXT NOT NULL, first_seen_at INTEGER NOT NULL,
    PRIMARY KEY (chain, pool_address, source)
);
CREATE TABLE IF NOT EXISTS discovery_transitions (
    chain TEXT NOT NULL, pool_address TEXT NOT NULL, occurred_at INTEGER NOT NULL,
    kind TEXT NOT NULL, reason TEXT, last_quote TEXT
);
CREATE INDEX IF NOT EXISTS idx_discovery_transitions ON discovery_transitions(chain, pool_address, occurred_at);
CREATE TABLE IF NOT EXISTS discovery_history_aliases (
    chain TEXT NOT NULL, identifier TEXT NOT NULL, pool_address TEXT NOT NULL,
    PRIMARY KEY (chain, identifier)
);
CREATE INDEX IF NOT EXISTS idx_history_alias_pool ON discovery_history_aliases(chain, pool_address);
CREATE INDEX IF NOT EXISTS idx_observation_identity ON discovery_observations(identifier,last_seen_at);
"""


def nonnegative_number(value):
    return value if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


def signed_number(value):
    return value if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) else None


class DiscoveryHistory:
    def __init__(self, conn):
        self.conn = conn

    def see(self, chain, address, timestamp, source=None, symbol=None, *, verified=False):
        alias = self.conn.execute('SELECT pool_address FROM discovery_history_aliases WHERE chain=? AND identifier=?',
                                  (chain, address)).fetchone()
        if alias:
            address, verified = alias[0], True
        self.conn.execute('''INSERT INTO discovery_history(chain, pool_address, discovered_at, first_source, symbol, identity_verified)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(chain, pool_address) DO UPDATE SET
            first_source=CASE WHEN excluded.discovered_at < discovery_history.discovered_at
                OR discovery_history.discovered_at IS NULL THEN excluded.first_source
                WHEN excluded.discovered_at=discovery_history.discovered_at THEN COALESCE(discovery_history.first_source, excluded.first_source)
                ELSE discovery_history.first_source END,
            discovered_at=COALESCE(MIN(discovery_history.discovered_at, excluded.discovered_at),
                discovery_history.discovered_at, excluded.discovered_at),
            symbol=COALESCE(discovery_history.symbol, excluded.symbol),
            identity_verified=MAX(discovery_history.identity_verified, excluded.identity_verified)
            WHERE (discovery_history.discovered_at IS NULL AND excluded.discovered_at IS NOT NULL)
                OR excluded.discovered_at < discovery_history.discovered_at
                OR (excluded.discovered_at=discovery_history.discovered_at AND discovery_history.first_source IS NULL AND excluded.first_source IS NOT NULL)
                OR (discovery_history.symbol IS NULL AND excluded.symbol IS NOT NULL)
                OR excluded.identity_verified > discovery_history.identity_verified''',
                          (chain, address, timestamp, source, symbol if symbol and symbol != '…' else None, int(verified)))
        if source and timestamp is not None:
            self.conn.execute('''INSERT INTO discovery_history_sources VALUES (?, ?, ?, ?)
                ON CONFLICT(chain, pool_address, source) DO UPDATE SET first_seen_at=excluded.first_seen_at
                WHERE excluded.first_seen_at < discovery_history_sources.first_seen_at''', (chain, address, source, timestamp))
        return address

    def resolve(self, chain, identifier, address):
        if identifier != address:
            old = self.conn.execute('SELECT * FROM discovery_history WHERE chain=? AND pool_address=? AND identity_verified=0',
                                    (chain, identifier)).fetchone()
            if old:
                self.see(chain, address, old['discovered_at'], old['first_source'], old['symbol'], verified=True)
                for source, timestamp in self.conn.execute('''SELECT source, first_seen_at FROM discovery_history_sources
                        WHERE chain=? AND pool_address=?''', (chain, identifier)).fetchall():
                    self.see(chain, address, timestamp, source, verified=True)
                fields = {field: old[field] for field in (
                    'token_name', 'token_address', 'dex', 'pool_created_at', 'first_1m_volume_usd', 'first_5m_volume_usd',
                    'first_1h_volume_usd', 'admitted_at', 'qualified_at', 'qualification_reason', 'watchlist_at', 'watchlist_reason')}
                self.fill(chain, address, **fields)
                if old['initial_quote_captured']:
                    # An initial quote is one snapshot, including its missing values.
                    self.conn.execute('''UPDATE discovery_history SET initial_quote_captured=1,
                        initial_quote_at=:initial_quote_at, initial_market_cap_usd=:initial_market_cap_usd,
                        initial_liquidity_usd=:initial_liquidity_usd, initial_volume_h24=:initial_volume_h24,
                        initial_price_change_5m=:initial_price_change_5m, initial_price_change_1h=:initial_price_change_1h
                        WHERE chain=:chain AND pool_address=:target
                        AND (initial_quote_captured=0 OR :initial_quote_at < initial_quote_at)''',
                                      {**dict(old), 'target': address})
                self.conn.execute('UPDATE discovery_transitions SET pool_address=? WHERE chain=? AND pool_address=?',
                                  (address, chain, identifier))
                self.conn.execute('DELETE FROM discovery_history_sources WHERE chain=? AND pool_address=?', (chain, identifier))
                self.conn.execute('DELETE FROM discovery_history WHERE chain=? AND pool_address=?', (chain, identifier))
            self.conn.execute('INSERT OR IGNORE INTO discovery_history_aliases VALUES (?, ?, ?)', (chain, identifier, address))
        self.see(chain, address, None, verified=True)

    def transition(self, chain, address, stamp, kind, reason=None, last_quote=None):
        self.conn.execute('INSERT INTO discovery_transitions VALUES (?,?,?,?,?,?)',
                          (chain, address, stamp, kind, reason, last_quote))

    def fill(self, chain, address, **fields):
        fields = {field: value for field, value in fields.items() if value is not None}
        if fields:
            assignments = ', '.join(f'{field}=COALESCE({field}, ?)' for field in fields)
            missing = ' OR '.join(f'{field} IS NULL' for field in fields)
            self.conn.execute(f'UPDATE discovery_history SET {assignments} WHERE chain=? AND pool_address=? AND ({missing})',
                              (*fields.values(), chain, address))

    def market(self, chain, address, market, timestamp):
        base = market.get('baseToken') or {}
        liquidity = market.get('liquidity') or {}
        volume = market.get('volume') or {}
        change = market.get('priceChange') or {}
        created = nonnegative_number(market.get('pairCreatedAt'))
        self.fill(chain, address, token_name=base.get('name'), token_address=base.get('address'),
                  dex=market.get('dexId'), pool_created_at=int(created) if created and created <= timestamp + 60_000 else None)
        if base.get('symbol'):
            self.conn.execute('''UPDATE discovery_history SET symbol=? WHERE chain=? AND pool_address=?
                AND (symbol IS NULL OR symbol<>?)''', (base['symbol'], chain, address, base['symbol']))
        self.conn.execute('''UPDATE discovery_history SET initial_quote_at=?, initial_market_cap_usd=?, initial_liquidity_usd=?,
            initial_volume_h24=?, initial_price_change_5m=?, initial_price_change_1h=?, initial_quote_captured=1
            WHERE chain=? AND pool_address=? AND initial_quote_captured=0''',
                          (timestamp, nonnegative_number(market.get('marketCap')), nonnegative_number(liquidity.get('usd')),
                           nonnegative_number(volume.get('h24')), signed_number(change.get('m5')), signed_number(change.get('h1')),
                           chain, address))

    def candle(self, chain, address, timeframe, volume):
        field = {'1m': 'first_1m_volume_usd', '5m': 'first_5m_volume_usd', '1h': 'first_1h_volume_usd'}[timeframe]
        self.conn.execute(f'UPDATE discovery_history SET {field}=? WHERE chain=? AND pool_address=?', (volume, chain, address))

    def backfill(self):
        for sighting in self.conn.execute('SELECT * FROM discovery_observations ORDER BY first_seen_at, view'):
            chain, _, address = sighting['identifier'].rpartition('/')
            chain = chain or 'solana'
            self.see(chain, address, sighting['first_seen_at'], sighting['view'], sighting['symbol'])
            if sighting['canonical_address']:
                self.resolve(chain, address, sighting['canonical_address'])
        for chain, address, created, timestamp in self.conn.execute('''SELECT chain, pair_address, pair_created_at,
                first_trending_at FROM trending_pools'''):
            self.see(chain, address, timestamp, 'trending_24h', verified=True)
            self.fill(chain, address, pool_created_at=created)
        for address, source, timestamp in self.conn.execute('SELECT address, source, received_at FROM discovery_receipts'):
            self.see('solana', address, timestamp, source, verified=True)
        for pair in self.conn.execute('SELECT * FROM pairs'):
            chain, address = pair['chain'], pair['pair_address']
            address = self.see(chain, address, pair['first_seen_at'], symbol=pair['symbol'], verified=bool(pair['identity_verified']))
            self.fill(chain, address, token_name=pair['name'], token_address=pair['token_address'], dex=pair['dex_id'],
                      pool_created_at=pair['pair_created_at'], admitted_at=pair['admitted_at'] or pair['qualified_at'],
                      qualified_at=pair['qualified_at'], qualification_reason=pair['qualification_trigger'])
        for chain, address, timeframe, volume in self.conn.execute('''SELECT p.chain, p.pair_address, c.timeframe, c.volume_usd
                FROM candidate_candles c JOIN pairs p ON p.id=c.pair_id WHERE c.timeframe IN ('1m','5m','1h')'''):
            self.candle(chain, address, timeframe, volume)
        # Legacy snapshots hold the latest quote. Its fields cannot stand in for the first one.
        self.conn.execute('''UPDATE discovery_history SET initial_quote_captured=1 WHERE (chain, pool_address) IN (
            SELECT p.chain, p.pair_address FROM pairs p JOIN qualified_market_snapshot m ON m.pair_id=p.id)''')
        for watch in self.conn.execute('SELECT * FROM watchlist'):
            chain, address = watch['chain'], watch['pair_address']
            snapshot = json.loads(watch['snapshot'])
            self.see(chain, address, None, symbol=snapshot.get('symbol'), verified=True)
            self.fill(chain, address, token_name=snapshot.get('name'), token_address=snapshot.get('token_address'),
                      dex=snapshot.get('dex_id'), pool_created_at=snapshot.get('pair_created_at'),
                      admitted_at=snapshot.get('qualified_at'), qualified_at=snapshot.get('qualified_at'),
                      qualification_reason=snapshot.get('qualification_trigger'),
                      watchlist_at=watch['added_at'], watchlist_reason=watch['reason'])
            if snapshot.get('market_updated_at') is not None:
                self.conn.execute('UPDATE discovery_history SET initial_quote_captured=1 WHERE chain=? AND pool_address=?',
                                  (chain, address))


CSV_COLUMNS = (
    'discovered_date_ny', 'discovered_time_ny',
    'token_name', 'symbol', 'token_address', 'pool_address', 'chain', 'dex', 'identity_verified',
    'pool_created_at', 'discovered_at', 'first_source', 'discovery_sources', 'discovery_delay_seconds',
    'initial_quote_at', 'initial_market_cap_usd', 'initial_liquidity_usd',
    'first_1m_volume_usd', 'first_5m_volume_usd', 'first_1h_volume_usd',
    'volume_screener_admitted', 'admitted_at', 'volume_screener_qualified', 'qualified_at', 'qualification_reason',
    'watchlist_promoted', 'watchlist_at', 'watchlist_reason', 'screener_removed_at', 'screener_removal_reason',
)


def csv_chunks(connection, start, end):
    new_york = ZoneInfo('America/New_York')
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    yield buffer.getvalue()
    clauses, params = [], []
    for operator, value in (('>=', start), ('<=', end)):
        if value is not None:
            clauses.append(f'h.discovered_at {operator} ?')
            params.append(value)
    where = 'WHERE ' + ' AND '.join(clauses) if clauses else ''
    rows = connection.execute(f'''SELECT h.*, (SELECT group_concat(source, '|') FROM (
        SELECT source FROM discovery_history_sources s WHERE s.chain=h.chain AND s.pool_address=h.pool_address
        ORDER BY first_seen_at, source)) AS discovery_sources
        FROM discovery_history h {where} ORDER BY h.discovered_at, h.chain, h.pool_address''', params)
    while batch := rows.fetchmany(256):
        buffer.seek(0)
        buffer.truncate(0)
        for row in batch:
            data = dict(row)
            created, discovered = row['pool_created_at'], row['discovered_at']
            if discovered is not None:
                local_discovery = datetime.fromtimestamp(discovered / 1000, new_york)
                data['discovered_date_ny'] = local_discovery.date().isoformat()
                data['discovered_time_ny'] = local_discovery.time().isoformat(timespec='milliseconds')
            data['discovery_delay_seconds'] = (discovered - created) / 1000 if created and discovered and discovered >= created else None
            for flag, field in (('volume_screener_admitted', 'admitted_at'), ('volume_screener_qualified', 'qualified_at'),
                                ('watchlist_promoted', 'watchlist_at')):
                data[flag] = 'Yes' if row[field] is not None else 'No'
            data['identity_verified'] = 'Yes' if row['identity_verified'] else 'No'
            for field in ('pool_created_at', 'discovered_at', 'initial_quote_at', 'admitted_at', 'qualified_at', 'watchlist_at', 'screener_removed_at'):
                if row[field] is not None:
                    data[field] = datetime.fromtimestamp(row[field] / 1000, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
            for field in ('token_name', 'symbol'):
                if data[field] and data[field].lstrip().startswith(('=', '+', '-', '@')):
                    data[field] = "'" + data[field]
            writer.writerow(data.get(field) for field in CSV_COLUMNS)
        yield buffer.getvalue()


def history_reader(path):
    connection = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    return closing(connection)


def history_csv(path, start, end):
    with history_reader(path) as connection:
        yield from csv_chunks(connection, start, end)


HISTORY_SORT_FIELDS = {
    'symbol': "COALESCE(NULLIF(symbol, ''), token_name, pool_address) COLLATE NOCASE",
    'discovered_at': 'discovered_at', 'pair_age': 'pair_age',
    'volume_h24': 'initial_volume_h24', 'market_cap': 'initial_market_cap_usd',
    'liquidity_usd': 'initial_liquidity_usd', 'price_change_5m': 'initial_price_change_5m',
    'price_change_1h': 'initial_price_change_1h',
}


def history_page(path, query, sort, direction, page, limit):
    where = ''
    params = {}
    if term := query.strip():
        where = '''WHERE instr(lower(symbol), lower(:q)) OR instr(lower(token_name), lower(:q))
            OR instr(token_address, :q) OR instr(pool_address, :q) OR instr(lower(chain), lower(:q))
            OR instr(lower(dex), lower(:q))'''
        params['q'] = term
    order = HISTORY_SORT_FIELDS[sort]
    direction_sql = 'ASC' if direction == 'asc' else 'DESC'
    with history_reader(path) as connection:
        connection.execute('BEGIN')
        total = connection.execute(f'SELECT count(*) FROM discovery_history {where}', params).fetchone()[0]
        page = min(page, max(1, (total + limit - 1) // limit))
        rows = connection.execute(f'''SELECT chain, pool_address AS pair_address, token_address,
            symbol, token_name AS name, dex AS dex_id, discovered_at, initial_quote_at,
            CASE WHEN discovered_at >= pool_created_at THEN discovered_at - pool_created_at END AS pair_age,
            initial_volume_h24 AS volume_h24, initial_market_cap_usd AS market_cap,
            initial_liquidity_usd AS liquidity_usd, initial_price_change_5m AS price_change_5m,
            initial_price_change_1h AS price_change_1h
            FROM discovery_history {where}
            ORDER BY {order} {direction_sql} NULLS LAST, discovered_at DESC, chain, pool_address
            LIMIT :limit OFFSET :offset''', {**params, 'limit': limit, 'offset': (page - 1) * limit})
        return {'pairs': [dict(row) for row in rows], 'total': total, 'page': page}
