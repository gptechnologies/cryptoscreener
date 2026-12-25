from __future__ import annotations

import sqlite3
import time
import json
import re
from contextlib import contextmanager
import math
from pathlib import Path

from .audit_indicators import summarize_audit
from .audit_valuation import dexscreener_quote
from .config import DEFAULT_QUALIFIED_REFRESH_SECONDS, MIN_LIQUIDITY_USD
from .discovery_history import DiscoveryHistory, SCHEMA as HISTORY_SCHEMA, nonnegative_number


MARKET_BATCH_SIZE = 30
TRENDING_24H = 'trending_24h'
TRENDING_MAX_AGE_MS = 24 * 3600000
STAGING_AGE_MS = 3_600_000
LOW_LIQUIDITY_REASON = f'liquidity_below_{MIN_LIQUIDITY_USD}'
UNAVAILABLE_WATCHLIST_REASON = 'quote_unavailable_age_24h'
WATCHLIST_VOLUME_USD = 1_000_000
TRENDING_FILTER = 't.pair_created_at > ? AND t.pair_created_at <= ? AND m.volume_h24 > 100000'
STAGING_GRACE_MS = 10 * 60_000
STAGING_QUOTE_MAX_AGE_MS = 180_000
INTAKE_AGE_MISMATCH = 'Pool age conflicts with observed filtered view'
INTAKE_LOW_LIQUIDITY = f'Waiting for liquidity of at least ${MIN_LIQUIDITY_USD:,}'


def screener_membership(alias=''):
    prefix = f'{alias}.' if alias else ''
    return f"({prefix}status='QUALIFIED' OR {prefix}admitted_at IS NOT NULL)"


SCREENER_MEMBERSHIP = screener_membership()


def visible_screener(alias=''):
    prefix = f'{alias}.' if alias else ''
    return f'{screener_membership(alias)} AND {prefix}exceptional_volume_at IS NULL AND {prefix}staging_removed_at IS NULL'


VISIBLE_SCREENER = visible_screener()
ACTIVE_WATCHLIST = """EXISTS (SELECT 1 FROM watchlist w WHERE w.chain=pairs.chain
    AND w.pair_address=pairs.pair_address AND w.removed_at IS NULL)"""
MARKET_MEMBERSHIP = f'(({VISIBLE_SCREENER}) OR {ACTIVE_WATCHLIST})'
# Start the two sides of the union from their respective active sets. Checking
# Watchlist membership for every historical pool blocks the HTTP event loop.
MARKET_PAIR_IDS = f"""SELECT id FROM pairs INDEXED BY idx_pairs_visible WHERE {VISIBLE_SCREENER}
    UNION SELECT p.id FROM watchlist w CROSS JOIN pairs p
    WHERE w.removed_at IS NULL AND p.chain=w.chain AND p.pair_address=w.pair_address"""
MARKET_ELIGIBLE = f"""({SCREENER_MEMBERSHIP} OR status IN (
    'WATCHING_1M', 'WATCHING_5M', 'WATCHING_1H', 'NEW', 'ERROR', 'SCREENING'))
    AND staging_removed_at IS NULL"""
WATCHLIST_PAIR_JOIN = """LEFT JOIN pairs p ON p.chain=w.chain AND p.pair_address=w.pair_address
    AND p.identity_verified=1"""
WATCHLIST_QUOTE_WORK = 'w.removed_at IS NULL AND p.id IS NULL'
CANDLE_VERIFICATION = """CASE p.status WHEN 'QUALIFIED' THEN 'verified' WHEN 'FAILED' THEN 'below_thresholds'
    WHEN 'UNVERIFIED' THEN 'unavailable' ELSE 'pending' END"""
WATCHLIST_FIELDS = """p.chain, p.pair_address, p.token_address, p.symbol, p.name, p.dex_id, p.dexscreener_url,
    p.pair_created_at, p.qualified_at, p.qualification_trigger, p.qualification_volume, p.survival_status,
    p.market_unavailable_since, m.updated_at AS market_updated_at, m.price_usd, m.market_cap,
    m.volume_h24, m.volume_h1, m.volume_m5, m.fdv, m.txns_m5, m.liquidity_usd, m.price_change_5m, m.price_change_1h,
    """ + CANDLE_VERIFICATION + ' AS candle_verification'


def now_ms() -> int:
    return int(time.time() * 1000)


class Database:
    def __init__(self, path: Path | str = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.ignored_pairs: set[tuple[str, str]] = set()
        self.conn = sqlite3.connect(str(path), timeout=10)
        self.conn.row_factory = sqlite3.Row
        self._transaction_serial = 0
        self._next_sample_cleanup = 0
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=10000")
        old_columns = {row['name'] for row in self.conn.execute('PRAGMA table_info(pairs)')}
        if old_columns and 'identity_verified' not in old_columns and str(path) != ':memory:':
            backup_path = Path(str(path) + '.pre-browser.bak')
            if not backup_path.exists():
                with sqlite3.connect(str(backup_path)) as backup:
                    self.conn.backup(backup)
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pairs (
                id INTEGER PRIMARY KEY,
                chain TEXT NOT NULL,
                discovery_key TEXT NOT NULL,
                pair_address TEXT NOT NULL,
                token_address TEXT,
                quote_address TEXT,
                dex_id TEXT,
                symbol TEXT NOT NULL DEFAULT '…',
                name TEXT,
                dexscreener_url TEXT NOT NULL,
                first_seen_at INTEGER NOT NULL,
                pair_created_at INTEGER,
                status TEXT NOT NULL DEFAULT 'NEW',
                stage TEXT NOT NULL DEFAULT '1m',
                next_check_at INTEGER NOT NULL,
                error_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                qualified_at INTEGER,
                qualification_trigger TEXT,
                qualification_volume REAL,
                next_market_refresh_at INTEGER,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                UNIQUE(chain, discovery_key),
                UNIQUE(chain, pair_address)
            );
            CREATE INDEX IF NOT EXISTS idx_pair_candidate_due ON pairs(status, next_check_at);
            CREATE INDEX IF NOT EXISTS idx_pair_market_due ON pairs(status, next_market_refresh_at);
            CREATE TABLE IF NOT EXISTS candidate_candles (
                pair_id INTEGER NOT NULL REFERENCES pairs(id),
                timeframe TEXT NOT NULL,
                first_candle_timestamp INTEGER NOT NULL,
                volume_usd REAL NOT NULL,
                is_closed INTEGER NOT NULL,
                last_checked_at INTEGER NOT NULL,
                PRIMARY KEY(pair_id, timeframe)
            );
            CREATE TABLE IF NOT EXISTS qualified_market_snapshot (
                pair_id INTEGER PRIMARY KEY REFERENCES pairs(id),
                price_usd REAL,
                market_cap REAL,
                fdv REAL,
                volume_m5 REAL,
                volume_h1 REAL,
                volume_h24 REAL,
                liquidity_usd REAL,
                price_change_5m REAL,
                price_change_1h REAL,
                txns_m5 INTEGER,
                audit_quote_json TEXT,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chart_candles (
                chain TEXT NOT NULL, pool_address TEXT NOT NULL, minutes INTEGER NOT NULL,
                candle_at INTEGER NOT NULL, open_usd REAL, high_usd REAL, low_usd REAL, close_usd REAL,
                volume_usd REAL, source TEXT NOT NULL, retrieved_at INTEGER NOT NULL,
                PRIMARY KEY(chain, pool_address, minutes, candle_at)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS pool_samples (
                pair_id INTEGER NOT NULL REFERENCES pairs(id),
                sampled_at INTEGER NOT NULL,
                price_usd REAL NOT NULL,
                volume_h24 REAL,
                PRIMARY KEY(pair_id, sampled_at)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS idx_sample_expiry ON pool_samples(sampled_at);
            CREATE TABLE IF NOT EXISTS qualified_rvol (
                pair_id INTEGER NOT NULL REFERENCES pairs(id),
                timeframe TEXT NOT NULL CHECK(timeframe IN ('1m', '5m', '1h')),
                current_candle_timestamp INTEGER,
                current_volume_usd REAL,
                avg_volume_9 REAL,
                rvol REAL,
                last_checked_at INTEGER,
                next_check_at INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                chart_json TEXT,
                PRIMARY KEY(pair_id, timeframe)
            );
            CREATE INDEX IF NOT EXISTS idx_rvol_due ON qualified_rvol(next_check_at);
            CREATE TABLE IF NOT EXISTS liquidity_audits (
                pair_id INTEGER PRIMARY KEY REFERENCES pairs(id),
                chain TEXT NOT NULL,
                pool_address TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                requested_at INTEGER NOT NULL,
                next_attempt_at INTEGER NOT NULL,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                revision INTEGER NOT NULL DEFAULT 1,
                reason TEXT,
                result_json TEXT,
                indicators_json TEXT,
                UNIQUE(chain, pool_address)
            );
            CREATE INDEX IF NOT EXISTS idx_audits_due ON liquidity_audits(status, next_attempt_at, pair_id);
            CREATE TABLE IF NOT EXISTS ignored_pairs (
                chain TEXT NOT NULL,
                discovery_key TEXT NOT NULL,
                ignored_at INTEGER NOT NULL,
                PRIMARY KEY(chain, discovery_key)
            );
            CREATE TABLE IF NOT EXISTS scanner_state (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS scanner_preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS discovery_receipts (
                address TEXT PRIMARY KEY, source TEXT NOT NULL, signature TEXT,
                received_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS candle_cache (
                key TEXT PRIMARY KEY, payload TEXT NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS gecko_recent_requests (sent_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_gecko_recent_requests ON gecko_recent_requests(sent_at);
            CREATE TABLE IF NOT EXISTS watchlist_candles (
                chain TEXT NOT NULL, pool_address TEXT NOT NULL, candle_at INTEGER NOT NULL,
                open_usd REAL NOT NULL, high_usd REAL NOT NULL, low_usd REAL NOT NULL, close_usd REAL NOT NULL,
                volume_usd REAL NOT NULL, source TEXT NOT NULL, retrieved_at INTEGER NOT NULL,
                PRIMARY KEY(chain, pool_address, candle_at));
            CREATE TABLE IF NOT EXISTS watchlist_volume_analytics (
                chain TEXT NOT NULL, pool_address TEXT NOT NULL, refreshed_at INTEGER NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(chain, pool_address));
            CREATE TABLE IF NOT EXISTS discovery_observations (
                view TEXT NOT NULL, identifier TEXT NOT NULL, symbol TEXT NOT NULL,
                first_seen_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL,
                pair_id INTEGER, canonical_address TEXT, status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0, next_retry_at INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                PRIMARY KEY(view, identifier));
            CREATE INDEX IF NOT EXISTS idx_observation_due ON discovery_observations(status,next_retry_at);
            CREATE TABLE IF NOT EXISTS trending_pools (
                chain TEXT NOT NULL, pair_address TEXT NOT NULL, pair_created_at INTEGER NOT NULL,
                first_trending_at INTEGER NOT NULL, last_trending_at INTEGER NOT NULL,
                PRIMARY KEY(chain, pair_address));
            CREATE TABLE IF NOT EXISTS watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT, chain TEXT NOT NULL, pair_address TEXT NOT NULL,
                added_at INTEGER NOT NULL, reason TEXT NOT NULL, snapshot TEXT NOT NULL, removed_at INTEGER,
                UNIQUE(chain, pair_address));
            INSERT OR IGNORE INTO scanner_state(key, value)
                SELECT 'last_pair_id', COALESCE(MAX(id), 0) FROM pairs;
            """ + HISTORY_SCHEMA
        )
        # Upgrade databases created before canonical-address recovery was added.
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(pairs)")}
        with self.transaction():
            if 'pinned_at' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN pinned_at INTEGER')
            if 'history_incomplete' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN history_incomplete INTEGER NOT NULL DEFAULT 0')
            if 'market_unavailable_since' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN market_unavailable_since INTEGER')
            if 'admitted_at' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN admitted_at INTEGER')
            if 'survival_status' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN survival_status TEXT')
            if 'trending_only' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN trending_only INTEGER NOT NULL DEFAULT 0')
            if 'exceptional_volume_at' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN exceptional_volume_at INTEGER')
            if 'staging_removed_at' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN staging_removed_at INTEGER')
            if 'staging_review_until' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN staging_review_until INTEGER')
            for table, fields in (
                ('discovery_history', {'screener_removed_at': 'INTEGER', 'screener_removal_reason': 'TEXT',
                                       'initial_volume_h24': 'REAL', 'initial_price_change_5m': 'REAL',
                                       'initial_price_change_1h': 'REAL'}),
                ('qualified_market_snapshot', {'market_json': 'TEXT'})
            ):
                existing = {row['name'] for row in self.conn.execute(f'PRAGMA table_info({table})')}
                for field, kind in fields.items():
                    if field not in existing:
                        self.conn.execute(f'ALTER TABLE {table} ADD COLUMN {field} {kind}')
            watchlist_columns = {row['name'] for row in self.conn.execute('PRAGMA table_info(watchlist)')}
            if 'next_market_refresh_at' not in watchlist_columns:
                self.conn.execute('ALTER TABLE watchlist ADD COLUMN next_market_refresh_at INTEGER')
            if 'observation' not in watchlist_columns:
                self.conn.execute("ALTER TABLE watchlist ADD COLUMN observation TEXT NOT NULL DEFAULT ''")
            if 'removal_reason' not in watchlist_columns:
                self.conn.execute('ALTER TABLE watchlist ADD COLUMN removal_reason TEXT')
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_observation_pending_pair ON discovery_observations(pair_id) WHERE status='pending'")
        if "discovery_key" not in columns:
            with self.transaction():
                self.conn.execute("ALTER TABLE pairs ADD COLUMN discovery_key TEXT")
                self.conn.execute("UPDATE pairs SET discovery_key=lower(pair_address)")
                self.conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pair_discovery_key ON pairs(chain, discovery_key)")
        with self.transaction():
            if 'identity_verified' not in columns:
                self.conn.execute('ALTER TABLE pairs ADD COLUMN identity_verified INTEGER NOT NULL DEFAULT 1')
                if old_columns:
                    self.conn.execute("UPDATE pairs SET identity_verified=0")
                    rows = self.conn.execute('SELECT id,pair_address FROM pairs WHERE dex_id IS NOT NULL AND token_address IS NOT NULL AND quote_address IS NOT NULL').fetchall()
                    for row in rows:
                        if re.fullmatch(r'[1-9A-HJ-NP-Za-km-z]{32,44}', row['pair_address']):
                            self.conn.execute('UPDATE pairs SET discovery_key=?,identity_verified=1 WHERE id=?', (row['pair_address'], row['id']))
            ignored_columns = {row['name'] for row in self.conn.execute('PRAGMA table_info(ignored_pairs)')}
            if 'legacy_casefold' not in ignored_columns:
                self.conn.execute('ALTER TABLE ignored_pairs ADD COLUMN legacy_casefold INTEGER NOT NULL DEFAULT 0')
                self.conn.execute('UPDATE ignored_pairs SET legacy_casefold=1')
        self.ignored_pairs = {(row['chain'], row['discovery_key']) for row in
                              self.conn.execute('SELECT chain,discovery_key FROM ignored_pairs WHERE legacy_casefold=0')}
        self.legacy_ignored_pairs = {(row['chain'], row['discovery_key']) for row in
                                    self.conn.execute('SELECT chain,discovery_key FROM ignored_pairs WHERE legacy_casefold=1')}
        rvol_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(qualified_rvol)")}
        if "chart_json" not in rvol_columns:
            with self.transaction():
                self.conn.execute("ALTER TABLE qualified_rvol ADD COLUMN chart_json TEXT")
        market_columns = {row['name'] for row in self.conn.execute('PRAGMA table_info(qualified_market_snapshot)')}
        if 'audit_quote_json' not in market_columns:
            with self.transaction():
                self.conn.execute('ALTER TABLE qualified_market_snapshot ADD COLUMN audit_quote_json TEXT')
        audit_columns = {row['name'] for row in self.conn.execute('PRAGMA table_info(liquidity_audits)')}
        if 'indicators_json' not in audit_columns:
            with self.transaction():
                self.conn.execute('ALTER TABLE liquidity_audits ADD COLUMN indicators_json TEXT')
                saved = self.conn.execute("""SELECT pair_id, result_json FROM liquidity_audits
                    WHERE status='complete' AND result_json IS NOT NULL""")
                self.conn.executemany('UPDATE liquidity_audits SET indicators_json=? WHERE pair_id=?', (
                    (json.dumps(summarize_audit('complete', json.loads(row['result_json']))), row['pair_id'])
                    for row in saved
                ))
        # Older installations acquire the columns used by these indexes above.
        self.conn.executescript(f"""
            CREATE INDEX IF NOT EXISTS idx_pairs_visible ON pairs(chain, id) WHERE {VISIBLE_SCREENER};
            CREATE INDEX IF NOT EXISTS idx_pairs_eligible ON pairs(chain, next_market_refresh_at) WHERE {MARKET_ELIGIBLE};
            CREATE INDEX IF NOT EXISTS idx_pairs_counts ON pairs(chain, status);
            CREATE INDEX IF NOT EXISTS idx_pairs_unresolved ON pairs(identity_verified) WHERE identity_verified=0;
        """)
        self.watched_chains = None
        self.conn.execute('CREATE TEMP TABLE watched_chains (chain TEXT PRIMARY KEY)')
        self.history = DiscoveryHistory(self.conn)
        with self.transaction():
            if self.conn.execute("INSERT OR IGNORE INTO scanner_state VALUES ('discovery_history_backfilled',1)").rowcount:
                self.history.backfill()

    def watch_clause(self, column='chain'):
        # Column names are internal constants; values live in a parameterized table.
        return f' AND {column} IN (SELECT chain FROM watched_chains)' if self.watched_chains is not None else ''

    def is_chain_watched(self, chain):
        return self.watched_chains is None or chain in self.watched_chains

    def load_watched_chains(self):
        row = self.conn.execute("SELECT value FROM scanner_preferences WHERE key='watched_chains'").fetchone()
        return json.loads(row['value']) if row else ['solana']

    def set_watched_chains(self, chains, *, persist=True):
        chains = sorted(set(chains))
        with self.transaction():
            if persist:
                self.conn.execute("INSERT INTO scanner_preferences VALUES ('watched_chains',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(chains),))
            self.conn.execute('DELETE FROM watched_chains')
            self.conn.executemany('INSERT INTO watched_chains VALUES (?)', [(chain,) for chain in chains])
        self.watched_chains = frozenset(chains)

    @contextmanager
    def transaction(self):
        # SAVEPOINTs make durable intake atomic even when helpers nest.
        self._transaction_serial += 1
        name = f'db_{self._transaction_serial}'
        self.conn.execute('SAVEPOINT ' + name)
        try:
            yield
        except BaseException:
            self.conn.execute('ROLLBACK TO ' + name)
            self.conn.execute('RELEASE ' + name)
            raise
        else:
            self.conn.execute('RELEASE ' + name)

    def close(self):
        self.conn.close()

    def observe(self, view: str, identifier: str, symbol: str, capacity: int, *, seen_at=None) -> bool:
        """Keep intake durable before metadata requests; repeated reads retain retry state."""
        chain, _, address = identifier.rpartition('/')
        chain = chain or 'solana'
        if not self.is_chain_watched(chain):
            return False
        timestamp = seen_at if seen_at is not None else now_ms()
        with self.transaction():
            canonical = self.history.see(chain, address, timestamp, view, symbol)
            existing = self.conn.execute('SELECT 1 FROM discovery_observations WHERE view=? AND identifier=?', (view, identifier)).fetchone()
            # Seeing an already admitted pool on a second regular tab adds provenance without a second lookup.
            if not existing and view != TRENDING_24H:
                admitted = self.conn.execute('''SELECT id FROM pairs WHERE chain=? AND pair_address=?
                    AND identity_verified=1 AND admitted_at IS NOT NULL''', (chain, canonical)).fetchone()
                if admitted:
                    self.conn.execute('''INSERT INTO discovery_observations
                        (view, identifier, symbol, first_seen_at, last_seen_at, pair_id, canonical_address, status)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'resolved')''',
                                      (view, identifier, symbol[:40], timestamp, timestamp, admitted['id'], canonical))
                    return True
            observation_chain = "CASE WHEN instr(identifier,'/')>0 THEN substr(identifier,1,instr(identifier,'/')-1) ELSE 'solana' END"
            if not existing and self.conn.execute("SELECT COUNT(*) FROM discovery_observations WHERE status='pending'"
                    " AND (view=?)=?" + self.watch_clause(observation_chain),
                    (TRENDING_24H, view == TRENDING_24H)).fetchone()[0] >= capacity:
                self.conn.execute("INSERT INTO scanner_state VALUES ('browser_overflow',1) ON CONFLICT(key) DO UPDATE SET value=value+1")
                return False
            self.conn.execute('''INSERT INTO discovery_observations(view,identifier,symbol,first_seen_at,last_seen_at)
                VALUES (?,?,?,?,?) ON CONFLICT(view,identifier) DO UPDATE SET last_seen_at=excluded.last_seen_at,symbol=excluded.symbol''',
                (view, identifier, symbol[:40], timestamp, timestamp))
            if view == TRENDING_24H and existing:
                self.update_trending_sighting(identifier, timestamp)
        return not existing

    def due_observations(self, limit: int = MARKET_BATCH_SIZE, *, trending: bool = False):
        with self.transaction():
            self.conn.execute("UPDATE discovery_observations SET status='expired',last_error='Metadata resolution deadline elapsed' WHERE status='pending' AND first_seen_at<?", (now_ms() - 6*3600000,))
            self.conn.execute("DELETE FROM discovery_observations WHERE status!='pending' AND last_seen_at<?", (now_ms() - 7*86400000,))
        chain = "CASE WHEN instr(identifier,'/')>0 THEN substr(identifier,1,instr(identifier,'/')-1) ELSE 'solana' END"
        view_filter = 'view=?' if trending else 'view!=?'
        return [dict(row) for row in self.conn.execute(f"SELECT * FROM discovery_observations WHERE {view_filter}"
            " AND status='pending' AND next_retry_at<=?" + self.watch_clause(chain) + " ORDER BY first_seen_at LIMIT ?",
            (TRENDING_24H, now_ms(), limit))]

    def pending_screener_sightings(self, freshness_ms: int):
        """Show recent filtered sightings while the first quote resolves their identity."""
        sightings = self.conn.execute(f"""WITH recent AS (
            SELECT CASE WHEN instr(identifier,'/')>0 THEN substr(identifier,1,instr(identifier,'/')-1)
                        ELSE 'solana' END AS chain,
                   CASE WHEN instr(identifier,'/')>0 THEN substr(identifier,instr(identifier,'/')+1)
                        ELSE identifier END AS address,
                   symbol, first_seen_at
            FROM discovery_observations
            WHERE view IN ('5m','1h') AND status='pending' AND last_seen_at>=?
            AND (last_error IS NULL OR last_error NOT IN (?,?))
        ), identities AS (
            SELECT r.chain, COALESCE(a.pool_address,r.address) AS address,
                   MIN(r.first_seen_at) AS first_seen_at, r.symbol
            FROM recent r LEFT JOIN discovery_history_aliases a ON a.chain=r.chain AND a.identifier=r.address
            WHERE 1=1 {self.watch_clause('r.chain')}
            GROUP BY r.chain, COALESCE(a.pool_address,r.address)
        )
        SELECT i.* FROM identities i WHERE NOT EXISTS (
            SELECT 1 FROM pairs p WHERE p.chain=i.chain AND p.pair_address=i.address
            AND {screener_membership('p')}
        ) ORDER BY first_seen_at DESC""", (now_ms() - freshness_ms, INTAKE_AGE_MISMATCH, INTAKE_LOW_LIQUIDITY))
        return [{
            'id': f"sighting:{row['chain']}/{row['address']}",
            'chain': row['chain'], 'pair_address': row['address'], 'symbol': row['symbol'],
            'first_seen_at': row['first_seen_at'], 'intake_pending': True, 'candle_verification': 'pending',
        } for row in sightings if not self.is_ignored(row['chain'], row['address'])]

    def retry_observation(self, view: str, identifier: str, reason: str):
        with self.transaction():
            self.conn.execute('''UPDATE discovery_observations SET attempts=attempts+1,
                next_retry_at=? + MIN(3600000, 30000 * (1 << MIN(attempts,7))), last_error=?
                WHERE view=? AND identifier=? AND status='pending' ''', (now_ms(), reason[:300], view, identifier))

    def requeue_browser_candidates(self, max_age_hours):
        with self.transaction():
            self.conn.execute("""UPDATE discovery_observations SET status='pending', attempts=0, next_retry_at=0
                WHERE view!=? AND status='resolved' AND pair_id IN (
                    SELECT id FROM pairs WHERE admitted_at IS NULL AND first_seen_at>=?
                    AND status IN ('SCREENING','NEW','WATCHING_1M','WATCHING_5M','WATCHING_1H','ERROR'))""",
                (TRENDING_24H, now_ms() - int(max_age_hours * 3600000)))

    def record_discovery_identity(self, observation, chain, address, *, market=None, created=None):
        identifier = observation['identifier'].rsplit('/', 1)[-1]
        with self.transaction():
            self.history.see(chain, identifier, observation['first_seen_at'], observation['view'], observation.get('symbol'))
            self.history.resolve(chain, identifier, address)
            if created is not None:
                self.history.fill(chain, address, pool_created_at=created)
            if market is not None:
                self.history.market(chain, address, market, now_ms())

    def resolve_observation(self, observation: dict, market: dict,
                            market_refresh: float = DEFAULT_QUALIFIED_REFRESH_SECONDS):
        """Admit a resolved Chrome pool together with its initial market snapshot."""
        address = market['pairAddress']
        chain = market['chainId']
        with self.transaction():
            self.record_discovery_identity(observation, chain, address, market=market)
            receipts = self.conn.execute("""SELECT MIN(first_seen_at), SUM(status='pending')
                FROM discovery_observations WHERE identifier=? AND view!=?""",
                (observation['identifier'], TRENDING_24H)).fetchone()
            first_seen, pending = receipts
            if not pending:
                return None
            ignored = self.is_ignored(chain, address)
            pair = self.get_pair_by_address(chain, address)
            if not ignored and not pair:
                self.add_discovered(chain, address, observation['symbol'], 'SCREENING', first_seen)
                pair = self.get_pair_by_address(chain, address)
            if pair and not ignored:
                self.set_metadata(pair['id'], market)
                self.set_market(pair['id'], market, market_refresh)
                self.conn.execute("""UPDATE pairs SET admitted_at=COALESCE(admitted_at, qualified_at,
                    (SELECT updated_at FROM qualified_market_snapshot WHERE pair_id=pairs.id)), trending_only=0
                    WHERE id=?""", (pair['id'],))
                admitted = self.get_pair(pair['id'])['admitted_at']
                self.history.fill(chain, address, admitted_at=admitted)
                self.evaluate_staging_quote(pair['id'])
                if pair['trending_only'] and pair['status'] == 'QUALIFIED':
                    self.queue_liquidity_audit(pair['id'], now_ms())
            self.conn.execute('''UPDATE discovery_observations SET status=?,pair_id=?,canonical_address=?,last_error=NULL
                WHERE identifier=? AND status='pending' AND view!=?''',
                ('ignored' if ignored else 'resolved', pair['id'] if pair and not ignored else None, address,
                 observation['identifier'], TRENDING_24H))
        return pair['id'] if pair and not ignored else None

    def known_trending_identity(self, identifier, address):
        return self.conn.execute("""SELECT p.pair_address, p.pair_created_at FROM pairs p
            WHERE p.chain='solana' AND p.identity_verified=1 AND p.pair_created_at IS NOT NULL
            AND (p.pair_address=? OR p.id IN (SELECT pair_id FROM discovery_observations
                WHERE identifier=? AND status='resolved' AND view!=?))
            ORDER BY p.pair_address=? DESC LIMIT 1""", (address, identifier, TRENDING_24H, address)).fetchone()

    def update_trending_sighting(self, identifier, timestamp):
        """Refresh the last sighting of a resolved alias without another API call."""
        self.conn.execute("""UPDATE trending_pools SET last_trending_at=MAX(last_trending_at, ?) WHERE chain='solana'
            AND pair_created_at>? AND pair_address=(SELECT canonical_address FROM discovery_observations
                WHERE view=? AND identifier=? AND status='resolved')""",
            (timestamp, timestamp - TRENDING_MAX_AGE_MS, TRENDING_24H, identifier))

    def resolve_trending(self, observation, address, created, market=None, market_refresh=DEFAULT_QUALIFIED_REFRESH_SECONDS):
        with self.transaction():
            receipt = self.conn.execute("""SELECT first_seen_at, last_seen_at FROM discovery_observations
                WHERE view=? AND identifier=? AND status='pending'""", (TRENDING_24H, observation['identifier'])).fetchone()
            if not receipt or not self.is_chain_watched('solana'):
                return None
            first, last = receipt
            self.record_discovery_identity({**observation, 'first_seen_at': first}, 'solana', address,
                                           market=market, created=created)
            if created > first:
                self.retry_observation(TRENDING_24H, observation['identifier'], 'Waiting for a valid pool creation time')
                return None
            ignored = self.is_ignored('solana', address)
            accepted = not ignored and 0 <= first - created < TRENDING_MAX_AGE_MS
            pair = None
            if accepted:
                pair = self.get_pair_by_address('solana', address)
                if not pair and market:
                    self.add_discovered('solana', address, observation['symbol'], 'SCREENING', first)
                    pair = self.get_pair_by_address('solana', address)
                    self.conn.execute('UPDATE pairs SET trending_only=1 WHERE id=?', (pair['id'],))
                    self.set_metadata(pair['id'], market)
                    self.set_market(pair['id'], market, market_refresh)
                self.conn.execute("""INSERT INTO trending_pools VALUES ('solana', ?, ?, ?, ?)
                    ON CONFLICT(chain, pair_address) DO UPDATE SET first_trending_at=MIN(first_trending_at, excluded.first_trending_at),
                    last_trending_at=MAX(last_trending_at, excluded.last_trending_at)""",
                    (address, created, first, last if last - created < TRENDING_MAX_AGE_MS else first))
            self.conn.execute("""UPDATE discovery_observations SET status=?, canonical_address=?, last_error=?
                WHERE view=? AND identifier=? AND status='pending'""",
                ('ignored' if ignored else 'resolved' if accepted else 'expired',
                 address, None if accepted or ignored else 'Pool was 24 hours old or older when seen',
                 TRENDING_24H, observation['identifier']))
            return pair['id'] if pair else None

    def _watchlist_snapshot(self, pair_id):
        row = self.conn.execute(f"""SELECT {WATCHLIST_FIELDS}, m.market_json
            FROM pairs p LEFT JOIN qualified_market_snapshot m ON m.pair_id=p.id WHERE p.id=?""", (pair_id,)).fetchone()
        snapshot = dict(row)
        snapshot['market'] = json.loads(snapshot.pop('market_json') or 'null')
        return snapshot

    def _add_watchlist(self, pair_id, reason):
        snapshot = self._watchlist_snapshot(pair_id)
        now = now_ms()
        added = self.conn.execute("""INSERT INTO watchlist(chain, pair_address, added_at, reason, snapshot)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT(chain, pair_address) DO NOTHING""",
            (snapshot['chain'], snapshot['pair_address'], now, reason, json.dumps(snapshot))).rowcount
        if added:
            self.history.fill(snapshot['chain'], snapshot['pair_address'], watchlist_at=now, watchlist_reason=reason)

    def prepare_staging_schedule(self):
        # Allow a fresh quote and outstanding verification on older rows when
        # staging cleanup first takes effect.
        with self.transaction():
            if not self.conn.execute("INSERT OR IGNORE INTO scanner_state VALUES ('dynamic_market_enrolled',1)").rowcount:
                return
            self.conn.execute(f"""UPDATE pairs SET staging_review_until=?
                WHERE {VISIBLE_SCREENER} AND pinned_at IS NULL AND pair_created_at <= ?""",
                (now_ms() + STAGING_GRACE_MS, now_ms() - STAGING_AGE_MS))

    def exit_staging(self, pair_id, reason, *, promoted=False):
        with self.transaction():
            timestamp = now_ms()
            column = 'exceptional_volume_at' if promoted else 'staging_removed_at'
            row = self.conn.execute(f"""UPDATE pairs SET {column}=? WHERE id=? AND {VISIBLE_SCREENER}
                AND pinned_at IS NULL RETURNING chain,pair_address""", (timestamp, pair_id)).fetchone()
            if not row:
                return False
            self.history.fill(row['chain'], row['pair_address'], screener_removed_at=timestamp, screener_removal_reason=reason)
            return True

    def evaluate_staging_quote(self, pair_id, *, review_age=False):
        row = self.conn.execute(f"""SELECT m.liquidity_usd, m.volume_h24, m.updated_at AS quote_at,
            p.identity_verified, p.market_unavailable_since, p.pair_created_at,
            EXISTS (SELECT 1 FROM watchlist w WHERE w.chain=p.chain AND w.pair_address=p.pair_address
                AND w.removed_at IS NOT NULL) AS dismissed
            FROM pairs p JOIN qualified_market_snapshot m ON m.pair_id=p.id
            WHERE p.id=? AND {visible_screener('p')} AND p.pinned_at IS NULL""", (pair_id,)).fetchone()
        if not row or row['market_unavailable_since'] or now_ms() - row['quote_at'] > STAGING_QUOTE_MAX_AGE_MS:
            return False
        volume = nonnegative_number(row['volume_h24'])
        liquidity = nonnegative_number(row['liquidity_usd'])
        if liquidity is None:
            return False
        if liquidity < MIN_LIQUIDITY_USD:
            return self.exit_staging(pair_id, LOW_LIQUIDITY_REASON)
        if not row['identity_verified'] or row['dismissed']:
            return False
        # The first post-hour quote takes precedence if it also crosses $1M.
        exceptional = volume is not None and volume >= WATCHLIST_VOLUME_USD
        created = row['pair_created_at']
        if (review_age or exceptional) and created and created > 0 and row['quote_at'] >= created + STAGING_AGE_MS:
            with self.transaction():
                if not self.exit_staging(pair_id, 'hour_liquidity_passed'):
                    return False
                self._add_watchlist(pair_id, 'survival')
                return True
        if exceptional:
            with self.transaction():
                self._add_watchlist(pair_id, 'exceptional_volume')
                return self.exit_staging(pair_id, 'promoted_to_watchlist', promoted=True)
        return False

    def expired_staging_rows(self):
        return self.conn.execute(f"""SELECT p.id, p.pair_created_at, p.staging_review_until,
            p.market_unavailable_since, m.updated_at AS quote_at, m.liquidity_usd, p.identity_verified
            FROM pairs p INDEXED BY idx_pairs_visible LEFT JOIN qualified_market_snapshot m ON m.pair_id=p.id
            WHERE {visible_screener('p')} AND p.pinned_at IS NULL AND p.pair_created_at>0
            AND p.pair_created_at <= ?""" + self.watch_clause('p.chain'),
            (now_ms() - STAGING_AGE_MS,)).fetchall()

    def watchlist_rows(self):
        rows = self.conn.execute(f"""SELECT {WATCHLIST_FIELDS}, w.id, w.added_at AS watchlist_added_at,
            w.reason AS watchlist_reason, w.observation, t.first_trending_at, t.last_trending_at,
            CASE WHEN p.exceptional_volume_at IS NOT NULL OR p.staging_removed_at IS NOT NULL THEN p.id END AS audit_pool_id,
            a.revision AS liquidity_audit_revision, p.id AS source_pair_id, p.id AS pool_id, w.snapshot, va.payload AS volume_analytics
            FROM watchlist w LEFT JOIN trending_pools t USING(chain, pair_address)
            {WATCHLIST_PAIR_JOIN}
            LEFT JOIN qualified_market_snapshot m ON m.pair_id=p.id
            LEFT JOIN liquidity_audits a ON a.pair_id=p.id
            LEFT JOIN watchlist_volume_analytics va ON va.chain=w.chain AND va.pool_address=w.pair_address
            WHERE w.removed_at IS NULL ORDER BY w.added_at DESC, w.id DESC""")
        result = []
        for row in rows:
            fields = dict(row)
            snapshot = fields.pop('snapshot')
            if fields.pop('pool_id') is None:
                fields.update(json.loads(snapshot), watchlist_archived=True)
            fields['pool_id'] = fields.pop('audit_pool_id')
            fields['volume_analytics'] = json.loads(fields['volume_analytics']) if fields['volume_analytics'] else None
            result.append(fields)
        return result

    def add_to_watchlist(self, pair_id):
        with self.transaction():
            pair = self.conn.execute(f"""SELECT id FROM pairs WHERE id=? AND identity_verified=1
                AND (({VISIBLE_SCREENER}) OR {ACTIVE_WATCHLIST} OR EXISTS (
                    SELECT 1 FROM trending_pools t JOIN qualified_market_snapshot m ON m.pair_id=pairs.id
                    WHERE t.chain=pairs.chain AND t.pair_address=pairs.pair_address AND {TRENDING_FILTER}
                ))""" + self.watch_clause(), (pair_id, now_ms() - TRENDING_MAX_AGE_MS, now_ms())).fetchone()
            if pair is None:
                return False
            self._add_watchlist(pair_id, 'manual')
            snapshot = self._watchlist_snapshot(pair_id)
            timestamp = now_ms()
            # Preserve the previous membership before restoration overwrites its dates.
            previous = self.conn.execute("""SELECT * FROM watchlist WHERE chain=? AND pair_address=?
                AND (removed_at IS NOT NULL OR reason!='manual')""", (snapshot['chain'], snapshot['pair_address'])).fetchone()
            if previous:
                key = previous['chain'], previous['pair_address']
                self.history.transition(*key, previous['added_at'], 'tracked', previous['reason'])
                if previous['removed_at']:
                    self.history.transition(*key, previous['removed_at'], 'untracked', previous['removal_reason'])
            restored = self.conn.execute("""UPDATE watchlist SET removed_at=NULL, removal_reason=NULL,
                added_at=?, reason='manual', snapshot=?, next_market_refresh_at=0
                WHERE chain=? AND pair_address=? AND (removed_at IS NOT NULL OR reason!='manual')""",
                (timestamp, json.dumps(snapshot), snapshot['chain'], snapshot['pair_address'])).rowcount
            if restored:
                self.history.fill(snapshot['chain'], snapshot['pair_address'], watchlist_at=timestamp, watchlist_reason='manual')
        return True

    def save_watchlist_observation(self, entry_id, observation):
        with self.transaction():
            return bool(self.conn.execute("""UPDATE watchlist SET observation=?
                WHERE id=? AND removed_at IS NULL""", (observation, entry_id)).rowcount)

    def remove_watchlist(self, entry_id):
        with self.transaction():
            return bool(self.conn.execute("UPDATE watchlist SET removed_at=?, removal_reason='manual' WHERE id=? AND removed_at IS NULL",
                                          (now_ms(), entry_id)).rowcount)

    def _remove_illiquid_watchlist(self, chain, pair_address, quote_liquidity, timestamp):
        liquidity = nonnegative_number(quote_liquidity)
        if liquidity is not None and liquidity < MIN_LIQUIDITY_USD:
            self.conn.execute('''UPDATE watchlist SET removed_at=?, removal_reason=?
                WHERE chain=? AND pair_address=? AND removed_at IS NULL''',
                (timestamp, LOW_LIQUIDITY_REASON, chain, pair_address))

    def discovery_diagnostics(self):
        counts = {row['status']: row['n'] for row in self.conn.execute('SELECT status,COUNT(*) AS n FROM discovery_observations GROUP BY status')}
        return {
            'observations': counts,
            'views': {row['view']: row['n'] for row in self.conn.execute("SELECT view,COUNT(DISTINCT canonical_address) AS n FROM discovery_observations WHERE status='resolved' GROUP BY view")},
            'overflow_count': (self.conn.execute("SELECT value FROM scanner_state WHERE key='browser_overflow'").fetchone() or [0])[0],
            'legacy_identity_count': self.conn.execute('SELECT COUNT(*) FROM pairs WHERE identity_verified=0').fetchone()[0],
            'legacy_ignored_count': len(self.legacy_ignored_pairs),
            'quote_rejection_count': self.conn.execute("SELECT COUNT(*) FROM pairs WHERE status='SCREENING' AND last_error='Quote token excluded by configured policy'").fetchone()[0],
            'oldest_pending_at': self.conn.execute("SELECT MIN(first_seen_at) FROM discovery_observations WHERE status='pending'").fetchone()[0],
        }

    def is_ignored(self, chain: str, address: str) -> bool:
        return ((chain, address) in self.ignored_pairs or (chain, address.lower()) in self.legacy_ignored_pairs)

    def add_discovered(self, chain: str, address: str, symbol: str, status: str = 'NEW', first_seen_at: int | None = None) -> bool:
        if not self.is_chain_watched(chain):
            return False
        if self.is_ignored(chain, address):
            return False
        if self.get_pair_by_address(chain, address):
            return False
        now = now_ms()
        with self.transaction():
            # IDs must never be reused: outstanding requests may finish after Clear All.
            self.conn.execute("UPDATE scanner_state SET value=value+1 WHERE key='last_pair_id'")
            pair_id = self.conn.execute("SELECT value FROM scanner_state WHERE key='last_pair_id'").fetchone()[0]
            cursor = self.conn.execute(
                """INSERT OR IGNORE INTO pairs
                (id, chain, discovery_key, pair_address, symbol, dexscreener_url, first_seen_at,
                 next_check_at, created_at, updated_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pair_id, chain, address, address, symbol or '…', f"https://dexscreener.com/{chain}/{address}", first_seen_at or now, now, now, now, status),
            )
            if cursor.rowcount:
                self.history.see(chain, address, first_seen_at or now, symbol=symbol)
        return cursor.rowcount == 1

    def get_pair(self, pair_id: int):
        row = self.conn.execute("SELECT * FROM pairs WHERE id=?", (pair_id,)).fetchone()
        return dict(row) if row else None

    def get_pair_by_address(self, chain: str, address: str):
        row = self.conn.execute("SELECT * FROM pairs WHERE chain=? AND discovery_key=?", (chain, address)).fetchone()
        if not row:
            legacy = self.conn.execute('SELECT * FROM pairs WHERE chain=? AND identity_verified=0 AND discovery_key=?', (chain, address.lower())).fetchall()
            row = legacy[0] if len(legacy) == 1 else None
        return dict(row) if row else None

    def set_metadata(self, pair_id: int, pair: dict):
        now = now_ms()
        base = pair.get("baseToken") or {}
        quote = pair.get("quoteToken") or {}
        existing = self.get_pair(pair_id)
        if not existing:
            return
        address = pair.get('pairAddress')
        if not address or (pair.get('chainId') and pair['chainId'] != existing['chain']):
            raise ValueError('Invalid pool metadata identity')
        if existing['identity_verified'] and existing['pair_address'] != address:
            raise ValueError('Metadata pool address does not match the saved identity')
        created = pair.get('pairCreatedAt')
        if created is not None and (not isinstance(created, (int, float)) or not 0 < created <= now + 60000):
            raise ValueError('Invalid pool creation timestamp')
        conflict = existing['pair_created_at'] and created and existing['pair_created_at'] != created
        with self.transaction():
            self.history.resolve(existing['chain'], existing['pair_address'], address)
            self.history.market(existing['chain'], address, pair, getattr(pair, 'asof', now))
            self.conn.execute(
                """UPDATE pairs SET pair_address=?, discovery_key=?, identity_verified=1,
                token_address=COALESCE(?,token_address), quote_address=COALESCE(?,quote_address), dex_id=COALESCE(?,dex_id),
                symbol=?, name=?, pair_created_at=COALESCE(pair_created_at,?), dexscreener_url=?,
                next_market_refresh_at=?, updated_at=? WHERE id=?""",
                (
                    address, address, base.get("address"), quote.get("address"), pair.get("dexId"),
                    base.get("symbol") or "…", base.get("name"), pair.get("pairCreatedAt"),
                    pair.get("url") or f"https://dexscreener.com/{existing['chain']}/{pair['pairAddress']}", now, now, pair_id,
                ),
            )
            if conflict:
                self.conn.execute("UPDATE pairs SET last_error='Provider creation timestamp changed; original candle anchor retained' WHERE id=?", (pair_id,))

    def due_candidates(self, limit: int = 40, *, due_by: int | None = None):
        now = now_ms()
        rows = self.conn.execute(
            """SELECT * FROM pairs WHERE status IN ('NEW', 'WATCHING_1M', 'WATCHING_5M',
            'WATCHING_1H', 'ERROR') AND next_check_at <= ?
            AND staging_removed_at IS NULL AND NOT EXISTS (SELECT 1 FROM discovery_observations o
                            WHERE o.pair_id=pairs.id AND o.status='pending')""" + self.watch_clause() + """
            ORDER BY trending_only, CASE WHEN (admitted_at IS NOT NULL OR trending_only=1) AND EXISTS (
                SELECT 1 FROM candidate_candles c WHERE c.pair_id=pairs.id AND c.timeframe=pairs.stage
                AND c.is_closed=0 AND c.last_checked_at >= ?) THEN 1 ELSE 0 END,
            CASE WHEN COALESCE(pair_created_at, first_seen_at) >= ? THEN 0 ELSE 1 END,
            next_check_at ASC, id ASC LIMIT ?""",
            (now if due_by is None else due_by, now - 60_000, now - 3_600_000, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def screen_candidates(self, settings, inflight=()):
        """Rank indexed activity without treating snapshots as qualification proof.

        Retain creation time/stage/history when parking or promoting a pool.
        Only actual first-candle checks can qualify or fail a candidate.
        """
        timestamp = now_ms()
        active = ('NEW', 'WATCHING_1M', 'WATCHING_5M', 'WATCHING_1H', 'ERROR')
        excluded = tuple(inflight) or (-1,)
        placeholders = ','.join('?' for _ in excluded)
        with self.transaction():
            expired = self.conn.execute("""UPDATE pairs SET status='UNVERIFIED', history_incomplete=1,
                last_error='Screening or candle evaluation deadline elapsed; qualification remains unknown', updated_at=?
                WHERE status IN ('SCREENING','NEW','WATCHING_1M','WATCHING_5M','WATCHING_1H','ERROR')
                AND first_seen_at < ?""" + self.watch_clause() + " AND id NOT IN (" + placeholders + ')',
                (timestamp, timestamp - int(settings.candidate_max_age_hours * 3600000), *excluded)).rowcount
            rows = self.conn.execute("""SELECT p.id, p.stage, p.status, p.last_error, p.identity_verified, p.dex_id, p.token_address,
                p.quote_address, p.pair_created_at, p.trending_only, m.updated_at AS market_at,
                m.volume_h24, m.volume_m5, m.liquidity_usd, m.txns_m5
                FROM pairs p LEFT JOIN qualified_market_snapshot m ON m.pair_id=p.id
                WHERE p.status IN ('SCREENING','NEW','WATCHING_1M','WATCHING_5M','WATCHING_1H','ERROR') AND p.staging_removed_at IS NULL
                AND NOT EXISTS (SELECT 1 FROM discovery_observations o WHERE o.pair_id=p.id AND o.status='pending')
                """ + self.watch_clause('p.chain') + " AND p.id NOT IN (" + placeholders + """ )
                ORDER BY p.trending_only, COALESCE(m.volume_m5,0) DESC, COALESCE(m.volume_h24,0) DESC,
                p.first_seen_at DESC, p.id DESC""", excluded).fetchall()
            slots = max(0, settings.active_candidate_limit - len(inflight))
            updates = []
            for row in rows:
                index = ('1m','5m','1h').index(row['stage'])
                metadata_ready = row['identity_verified'] and row['dex_id'] and row['token_address'] and row['quote_address'] and row['pair_created_at']
                quote_ready = settings.scanner_source != 'helius' or not settings.discovery_quote_mints or row['quote_address'] in settings.discovery_quote_mints
                activity_ready = settings.scanner_source != 'helius' or (row['market_at'] and row['market_at'] >= timestamp - 180000
                         and row['volume_h24'] is not None
                         and row['volume_h24'] >= settings.thresholds[index] * settings.admission_volume_fraction
                         and (not settings.admission_min_liquidity or (row['liquidity_usd'] or 0) >= settings.admission_min_liquidity)
                         and (not settings.admission_min_transactions or (row['txns_m5'] or 0) >= settings.admission_min_transactions))
                liquidity_ready = row['trending_only'] or (row['market_at'] and row['market_at'] >= timestamp - 180000
                                   and row['liquidity_usd'] is not None
                                   and row['liquidity_usd'] >= max(MIN_LIQUIDITY_USD, settings.admission_min_liquidity))
                ready = metadata_ready and quote_ready and activity_ready and liquidity_ready
                admitted = ready and slots > 0
                if admitted:
                    slots -= 1
                if admitted and row['status'] == 'SCREENING':
                    updates.append(('WATCHING_' + row['stage'].upper(), timestamp, timestamp, None, row['id']))
                elif not admitted:
                    reason = ('Waiting for required pool metadata' if not metadata_ready else
                              'Quote token excluded by configured policy' if not quote_ready else
                              'Waiting for liquidity of at least $5,000' if not liquidity_ready else
                              'Waiting for indexed activity' if not activity_ready else 'Waiting for candle queue capacity')
                    if row['status'] != 'SCREENING' or row['last_error'] != reason:
                        updates.append(('SCREENING', timestamp, timestamp, reason, row['id']))
            self.conn.executemany('UPDATE pairs SET status=?, next_check_at=?, updated_at=?, last_error=? WHERE id=?', updates)
        return expired + len(updates)

    def defer_candidate(self, pair_id: int, delay_seconds: float):
        with self.transaction():
            self.conn.execute(
                "UPDATE pairs SET next_check_at=?, updated_at=? WHERE id=?",
                (now_ms() + int(delay_seconds * 1000), now_ms(), pair_id),
            )

    def record_candle(self, pair_id: int, timeframe: str, timestamp: int, volume: float, closed: bool):
        now = now_ms()
        with self.transaction():
            pair = self.get_pair(pair_id)
            if pair is None:
                return
            self.history.candle(pair['chain'], pair['pair_address'], timeframe, volume)
            self.conn.execute(
                """INSERT INTO candidate_candles
                (pair_id, timeframe, first_candle_timestamp, volume_usd, is_closed, last_checked_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(pair_id, timeframe) DO UPDATE SET
                first_candle_timestamp=excluded.first_candle_timestamp,
                volume_usd=excluded.volume_usd, is_closed=excluded.is_closed,
                last_checked_at=excluded.last_checked_at""",
                (pair_id, timeframe, timestamp, volume, int(closed), now),
            )

    def candidate_volume_bound(self, pair_id: int, timeframe: str):
        row = self.conn.execute(
            """SELECT m.volume_h24, m.updated_at, c.first_candle_timestamp
            FROM qualified_market_snapshot m JOIN candidate_candles c ON c.pair_id=m.pair_id
            WHERE m.pair_id=? AND c.timeframe=?""", (pair_id, timeframe)
        ).fetchone()
        return dict(row) if row else None

    def set_candidate_state(self, pair_id: int, status: str, stage: str, delay_seconds: float):
        now = now_ms()
        with self.transaction():
            self.conn.execute(
                """UPDATE pairs SET status=?, stage=?, next_check_at=?,
                error_count=0, last_error=NULL, updated_at=? WHERE id=?""",
                (status, stage, now + int(delay_seconds * 1000), now, pair_id),
            )

    def qualify(self, pair_id: int, trigger: str, volume: float):
        now = now_ms()
        with self.transaction():
            changed = self.conn.execute(
                """UPDATE pairs SET status='QUALIFIED', qualified_at=?,
                qualification_trigger=?, qualification_volume=?,
                next_market_refresh_at=CASE WHEN admitted_at IS NULL THEN ? ELSE next_market_refresh_at END,
                error_count=0, last_error=NULL, updated_at=?
                WHERE id=? AND status!='QUALIFIED'""",
                (now, trigger, volume, now, now, pair_id),
            ).rowcount
            if changed:
                pair = self.get_pair(pair_id)
                self.history.fill(pair['chain'], pair['pair_address'], admitted_at=pair['admitted_at'] or now,
                                  qualified_at=now, qualification_reason=trigger)
                self.evaluate_staging_quote(pair_id)
                self.queue_liquidity_audit(pair_id, now)
            return bool(changed)

    def queue_liquidity_audit(self, pair_id, timestamp):
        self.conn.execute("""INSERT INTO liquidity_audits
            (pair_id, chain, pool_address, requested_at, next_attempt_at)
            SELECT id, chain, pair_address, ?, ? FROM pairs WHERE id=? AND chain='solana' AND trending_only=0
            ON CONFLICT(chain, pool_address) DO NOTHING""", (timestamp, timestamp, pair_id))

    def recover_liquidity_audits(self):
        with self.transaction():
            self.conn.execute("""UPDATE liquidity_audits SET status='pending', revision=revision+1
                WHERE status='auditing'""")

    def claim_liquidity_audit(self):
        if not self.is_chain_watched('solana'):
            return None
        with self.transaction():
            row = self.conn.execute("""UPDATE liquidity_audits
                SET status='auditing', reason=NULL, attempt_count=attempt_count+1, revision=revision+1
                WHERE pair_id=(SELECT a.pair_id FROM liquidity_audits a JOIN pairs p ON p.id=a.pair_id
                    WHERE a.status='pending' AND a.next_attempt_at<=? AND p.status='QUALIFIED'
                    AND p.chain=a.chain AND p.pair_address=a.pool_address
                    ORDER BY a.next_attempt_at, a.pair_id LIMIT 1)
                RETURNING *""", (now_ms(),)).fetchone()
        return dict(row) if row else None

    def save_liquidity_audit(self, job, status, *, reason=None, result=None, delay=0, deferred=False):
        indicators = summarize_audit(status, result)
        with self.transaction():
            return bool(self.conn.execute("""UPDATE liquidity_audits
                SET status=?, reason=?, result_json=?, indicators_json=?, next_attempt_at=?, revision=revision+1,
                    attempt_count=attempt_count-?
                WHERE pair_id=? AND status='auditing' AND revision=?
                AND EXISTS (SELECT 1 FROM pairs p WHERE p.id=liquidity_audits.pair_id
                    AND p.status='QUALIFIED' AND p.chain=liquidity_audits.chain
                    AND p.pair_address=liquidity_audits.pool_address)""",
                (status, reason, json.dumps(result) if result is not None else None,
                 json.dumps(indicators) if indicators is not None else None,
                 now_ms() + int(delay * 1000), int(deferred), job['pair_id'], job['revision'])).rowcount)

    def liquidity_audit(self, pair_id):
        row = self.conn.execute(f"""SELECT a.status, a.reason, a.result_json
            FROM pairs p LEFT JOIN liquidity_audits a ON p.id=a.pair_id
            WHERE p.id=? AND {screener_membership('p')}""" + self.watch_clause('p.chain'), (pair_id,)).fetchone()
        if row is None:
            return None
        return {**json.loads(row['result_json'] or '{}'),
                'status': row['status'] or 'no_snapshot', 'reason': row['reason']}

    def audit_market_quote(self, pair_id):
        row = self.conn.execute('SELECT audit_quote_json FROM qualified_market_snapshot WHERE pair_id=?', (pair_id,)).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def fail(self, pair_id: int, reason='failed_checks'):
        row = self.get_pair(pair_id)
        if not row:
            return
        with self.transaction():
            self._remove_pair(pair_id, reason)
        self.ignored_pairs.add((row["chain"], row["discovery_key"]))

    def mark_history_incomplete(self, pair_id: int):
        with self.transaction():
            self.conn.execute('UPDATE pairs SET history_incomplete=1 WHERE id=?', (pair_id,))

    def unverified(self, pair_id: int):
        with self.transaction():
            self.conn.execute("""UPDATE pairs SET status='UNVERIFIED', last_error=?, updated_at=? WHERE id=?""",
                              ('First-candle history was incomplete; qualification could not be verified', now_ms(), pair_id))

    def below_candle_thresholds(self, pair_id: int):
        with self.transaction():
            self.conn.execute("""UPDATE pairs SET status='FAILED', last_error=NULL, updated_at=?
                WHERE id=? AND (admitted_at IS NOT NULL OR trending_only=1)""", (now_ms(), pair_id))

    def _remove_pair(self, pair_id: int, reason='manual'):
        pair = self.get_pair(pair_id)
        if pair:
            if pair['pinned_at']:
                self.history.transition(pair['chain'], pair['pair_address'], pair['pinned_at'], 'pinned')
            last = self.conn.execute("""SELECT updated_at AS market_updated_at, market_cap, liquidity_usd, volume_h24
                FROM qualified_market_snapshot WHERE pair_id=?""", (pair_id,)).fetchone()
            self.history.transition(pair['chain'], pair['pair_address'], now_ms(), 'removed', reason,
                                    json.dumps(dict(last)) if last else None)
        saved = self.conn.execute("""SELECT id FROM watchlist WHERE removed_at IS NULL
            AND (chain, pair_address)=(SELECT chain, pair_address FROM pairs WHERE id=?)""", (pair_id,)).fetchone()
        if saved:
            self.conn.execute('UPDATE watchlist SET snapshot=? WHERE id=?',
                              (json.dumps(self._watchlist_snapshot(pair_id)), saved['id']))
            self.conn.execute('UPDATE watchlist SET next_market_refresh_at=0 WHERE id=?', (saved['id'],))
        self.conn.execute(
            """INSERT OR IGNORE INTO ignored_pairs(chain, discovery_key, ignored_at)
            SELECT chain, discovery_key, ? FROM pairs WHERE id=?""", (now_ms(), pair_id)
        )
        self.conn.execute("DELETE FROM candidate_candles WHERE pair_id=?", (pair_id,))
        self.conn.execute("DELETE FROM pool_samples WHERE pair_id=?", (pair_id,))
        self.conn.execute("DELETE FROM qualified_rvol WHERE pair_id=?", (pair_id,))
        self.conn.execute("DELETE FROM qualified_market_snapshot WHERE pair_id=?", (pair_id,))
        self.conn.execute("DELETE FROM liquidity_audits WHERE pair_id=?", (pair_id,))
        self.conn.execute("UPDATE discovery_observations SET status='ignored',pair_id=NULL WHERE pair_id=?", (pair_id,))
        self.conn.execute("DELETE FROM pairs WHERE id=?", (pair_id,))

    def set_pinned(self, pair_id: int, pinned: bool):
        with self.transaction():
            previous = self.get_pair(pair_id)
            timestamp = now_ms()
            self.conn.execute(
                f"""UPDATE pairs SET pinned_at=CASE WHEN ? THEN COALESCE(pinned_at, ?) ELSE NULL END
                WHERE id=? AND {VISIBLE_SCREENER}""", (pinned, timestamp, pair_id)
            )
            row = self.conn.execute(
                f"SELECT id,pinned_at FROM pairs WHERE id=? AND {VISIBLE_SCREENER}", (pair_id,)
            ).fetchone()
            if row and previous['pinned_at'] and not pinned:
                self.history.transition(previous['chain'], previous['pair_address'], previous['pinned_at'], 'pinned')
                self.history.transition(previous['chain'], previous['pair_address'], timestamp, 'unpinned')
        return dict(row) if row else None

    def delete_qualified(self, pair_id: int) -> bool:
        row = self.conn.execute(
            f"SELECT chain, discovery_key FROM pairs WHERE id=? AND {VISIBLE_SCREENER}", (pair_id,)
        ).fetchone()
        if not row:
            return False
        with self.transaction():
            self._remove_pair(pair_id)
        self.ignored_pairs.add((row["chain"], row["discovery_key"]))
        return True

    def clear_qualified(self, scope: str = 'all') -> list[str]:
        if scope not in ('all', 'pinned', 'unpinned'):
            raise ValueError('Invalid clear scope')
        # Select membership and remove rows in one transaction so another client
        # cannot pin a selected pool between the membership check and deletion.
        with self.transaction():
            rows = self.conn.execute(
                f"""SELECT id, chain, discovery_key, pair_address FROM pairs
                WHERE {VISIBLE_SCREENER} AND (?='all'
                    OR (?='pinned' AND pinned_at IS NOT NULL)
                    OR (?='unpinned' AND pinned_at IS NULL))""" + self.watch_clause(), (scope, scope, scope)
            ).fetchall()
            for row in rows:
                self._remove_pair(row["id"])
        self.ignored_pairs.update((row["chain"], row["discovery_key"]) for row in rows)
        return [row["pair_address"] for row in rows]

    def delete_selected(self, scope: str, ids: list[int]) -> list[dict]:
        """Remove only explicit identities that still belong to the requested table."""
        predicates = {
            'unpinned': f'{VISIBLE_SCREENER} AND pinned_at IS NULL',
            'pinned': f'{VISIBLE_SCREENER} AND pinned_at IS NOT NULL',
            'streaming': f"{VISIBLE_SCREENER} AND chain='solana'",
            'discovery': """exceptional_volume_at IS NULL AND staging_removed_at IS NULL AND (status IN ('NEW','WATCHING_1M','WATCHING_5M','WATCHING_1H','ERROR','SCREENING')
                OR (trending_only=1 AND status IN ('FAILED','UNVERIFIED')))""",
            'watchlist': 'removed_at IS NULL',
        }
        if scope not in predicates:
            raise ValueError('Invalid selection scope')
        ids = list(set(ids))
        if not ids:
            return []
        placeholders = ','.join('?' for _ in ids)
        table = 'watchlist' if scope == 'watchlist' else 'pairs'
        with self.transaction():
            rows = self.conn.execute(
                f"SELECT * FROM {table} WHERE id IN ({placeholders}) AND ({predicates[scope]})"
                + ('' if scope == 'watchlist' else self.watch_clause()), ids,
            ).fetchall()
            for row in rows:
                if scope == 'watchlist':
                    self.remove_watchlist(row['id'])
                else:
                    self._remove_pair(row['id'])
        # Publish in-memory exclusions only after every database deletion commits.
        if scope != 'watchlist':
            self.ignored_pairs.update((row['chain'], row['discovery_key']) for row in rows)
        return [dict(row) for row in rows]

    def candidate_error(self, pair_id: int, error: str, delay_seconds: float):
        now = now_ms()
        with self.transaction():
            self.conn.execute(
                """UPDATE pairs SET status='ERROR', error_count=error_count+1,
                last_error=?, next_check_at=?, updated_at=? WHERE id=?""",
                (error[:300], now + int(delay_seconds * 1000), now, pair_id),
            )

    def due_market(self, limit: int = 60, include_unresolved: bool = False, lane: str = 'all'):
        rows = self.conn.execute(
            f"""SELECT * FROM pairs INDEXED BY idx_pairs_eligible WHERE {MARKET_ELIGIBLE} AND (dex_id IS NOT NULL OR ?)
            AND (?='all' OR (?='qualified' AND {SCREENER_MEMBERSHIP}) OR (?='candidate' AND NOT {MARKET_MEMBERSHIP}))
            AND (next_market_refresh_at IS NULL OR next_market_refresh_at <= ?)""" + self.watch_clause() + f"""
            ORDER BY CASE WHEN {SCREENER_MEMBERSHIP} THEN 0 ELSE 1 END,
            COALESCE(next_market_refresh_at,0), id LIMIT ?""", (include_unresolved, lane, lane, lane, now_ms(), limit)
        ).fetchall()
        return [dict(row) for row in rows]

    def due_trending_market(self, limit=60):
        return [dict(row) for row in self.conn.execute(f"""SELECT p.* FROM trending_pools t
            JOIN pairs p ON p.chain=t.chain AND p.pair_address=t.pair_address
            WHERE t.pair_created_at > ? AND t.pair_created_at <= ?
            AND (p.next_market_refresh_at IS NULL OR p.next_market_refresh_at <= ?)
            AND NOT {MARKET_MEMBERSHIP.replace('pairs.', 'p.')}""" + self.watch_clause('p.chain') +
            ' ORDER BY COALESCE(p.next_market_refresh_at, 0) LIMIT ?',
            (now_ms() - TRENDING_MAX_AGE_MS, now_ms(), now_ms(), limit))]

    def active_trending(self, pair_id):
        return self.conn.execute("""SELECT 1 FROM trending_pools t JOIN pairs p
            ON p.chain=t.chain AND p.pair_address=t.pair_address
            WHERE p.id=? AND t.pair_created_at>? AND t.pair_created_at<=?""",
            (pair_id, now_ms() - TRENDING_MAX_AGE_MS, now_ms())).fetchone() is not None

    def trending_market_rows(self):
        """Move active Trending pools onto the same fast schedule as Volume."""
        stamp = now_ms()
        return [dict(row) for row in self.conn.execute(f"""SELECT p.id,p.chain,p.pair_address,
            p.next_market_refresh_at,0 AS watchlist_priority,1 AS trending_monitor
            FROM trending_pools t JOIN pairs p ON p.chain=t.chain AND p.pair_address=t.pair_address
            JOIN qualified_market_snapshot m ON m.pair_id=p.id
            WHERE {TRENDING_FILTER} AND NOT {MARKET_MEMBERSHIP.replace('pairs.', 'p.')}"""
            + self.watch_clause('p.chain'), (stamp - TRENDING_MAX_AGE_MS, stamp))]

    def screener_market_rows(self):
        return [dict(row) for row in self.conn.execute(f"""SELECT id, chain, pair_address, discovery_key, identity_verified,
            first_seen_at, market_unavailable_since, next_market_refresh_at,
            {ACTIVE_WATCHLIST} AS watchlist_priority FROM pairs
            WHERE id IN ({MARKET_PAIR_IDS})""" + self.watch_clause() + ' ORDER BY chain, id')]

    def market_row_active(self, pair_id):
        return self.conn.execute(f'SELECT 1 FROM pairs WHERE id=? AND {MARKET_MEMBERSHIP}',
                                 (pair_id,)).fetchone() is not None

    def watchlist_market_rows(self, entry_id=None):
        return [dict(row) for row in self.conn.execute(f"""SELECT w.id, w.chain, w.pair_address,
            w.snapshot, w.next_market_refresh_at, 1 AS watchlist_only, 1 AS watchlist_priority,
            json_extract(w.snapshot, '$.market_unavailable_since') AS market_unavailable_since
            FROM watchlist w {WATCHLIST_PAIR_JOIN}
            WHERE {WATCHLIST_QUOTE_WORK} AND (? IS NULL OR w.id=?)"""
            + self.watch_clause('w.chain') + ' ORDER BY w.chain, w.id', (entry_id, entry_id))]

    def set_watchlist_market(self, row, market, next_delay):
        now = now_ms()
        snapshot = json.loads(row['snapshot'])
        asof = getattr(market, 'asof', now)
        if market is not None and hasattr(market, 'asof') and asof <= (snapshot.get('market_updated_at') or 0):
            self.defer_watchlist_market([row['id']], next_delay)
            return
        if market is None:
            snapshot['market_unavailable_since'] = row['market_unavailable_since'] or now
        else:
            volume = market.get('volume') or {}
            change = market.get('priceChange') or {}
            snapshot.update(
                price_usd=float(market['priceUsd']) if market.get('priceUsd') else None,
                market_cap=market.get('marketCap'), volume_h24=volume.get('h24'), volume_h1=volume.get('h1'),
                liquidity_usd=(market.get('liquidity') or {}).get('usd'),
                price_change_5m=change.get('m5'), price_change_1h=change.get('h1'),
                market_updated_at=asof, market_unavailable_since=None, market=market,
                volume_m5=volume.get('m5'), fdv=market.get('fdv'),
                txns_m5=sum(((market.get('txns') or {}).get('m5') or {}).get(key, 0) for key in ('buys', 'sells')),
            )
        with self.transaction():
            self.conn.execute('UPDATE watchlist SET snapshot=?, next_market_refresh_at=? WHERE id=?',
                              (json.dumps(snapshot), now + int(next_delay * 1000), row['id']))
            if market is not None:
                self._remove_illiquid_watchlist(row['chain'], row['pair_address'], snapshot['liquidity_usd'], now)
            else:
                created = nonnegative_number(snapshot.get('pair_created_at'))
                if created and created <= now - TRENDING_MAX_AGE_MS:
                    self.conn.execute('''UPDATE watchlist SET removed_at=?, removal_reason=?
                        WHERE id=? AND removed_at IS NULL''', (now, UNAVAILABLE_WATCHLIST_REASON, row['id']))

    def defer_watchlist_market(self, ids, delay):
        next_at = now_ms() + int(delay * 1000)
        with self.transaction():
            self.conn.executemany('UPDATE watchlist SET next_market_refresh_at=? WHERE id=?',
                                  [(next_at, entry_id) for entry_id in ids])

    def shorten_screener_market_schedule(self, refresh):
        next_refresh = now_ms() + int(refresh * 1000)
        with self.transaction():
            self.conn.execute(f"""UPDATE pairs SET next_market_refresh_at=?
                WHERE id IN ({MARKET_PAIR_IDS})
                AND market_unavailable_since IS NULL AND next_market_refresh_at>?""",
                (next_refresh, next_refresh))
            self.conn.executemany("""UPDATE pairs SET next_market_refresh_at=?
                WHERE id=? AND market_unavailable_since IS NULL AND next_market_refresh_at>?""",
                [(next_refresh, row['id'], next_refresh) for row in self.trending_market_rows()])
            self.conn.execute("""UPDATE watchlist SET next_market_refresh_at=?
                WHERE removed_at IS NULL AND next_market_refresh_at>?
                AND json_extract(snapshot, '$.market_unavailable_since') IS NULL""", (next_refresh, next_refresh))

    def set_market(self, pair_id: int, market: dict, next_delay: float):
        now = now_ms()
        volume = market.get("volume") or {}
        change = market.get("priceChange") or {}
        txns = (market.get("txns") or {}).get("m5") or {}
        liquidity = market.get("liquidity") or {}
        asof = getattr(market, 'asof', now)
        if hasattr(market, 'asof'):
            previous = self.conn.execute('SELECT updated_at FROM qualified_market_snapshot WHERE pair_id=?',
                                         (pair_id,)).fetchone()
            if previous and asof <= previous[0]:
                self.defer_market([pair_id], next_delay)
                return False
        audit_quote = dexscreener_quote(market, asof)
        with self.transaction():
            self.conn.execute(
                """INSERT INTO qualified_market_snapshot
                (pair_id, price_usd, market_cap, fdv, volume_m5, volume_h1,
                 volume_h24, liquidity_usd, price_change_5m, price_change_1h,
                 txns_m5, audit_quote_json, updated_at, market_json)
                SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                WHERE EXISTS (SELECT 1 FROM pairs WHERE id=?)
                ON CONFLICT(pair_id) DO UPDATE SET
                price_usd=excluded.price_usd, market_cap=excluded.market_cap,
                fdv=excluded.fdv, volume_m5=excluded.volume_m5,
                volume_h1=excluded.volume_h1, volume_h24=excluded.volume_h24,
                liquidity_usd=excluded.liquidity_usd,
                price_change_5m=excluded.price_change_5m,
                price_change_1h=excluded.price_change_1h,
                txns_m5=excluded.txns_m5, audit_quote_json=excluded.audit_quote_json, updated_at=excluded.updated_at, market_json=excluded.market_json""",
                (
                    pair_id, float(market["priceUsd"]) if market.get("priceUsd") else None,
                    market.get("marketCap"), market.get("fdv"), volume.get("m5"),
                    volume.get("h1"), volume.get("h24"), liquidity.get("usd"),
                    change.get("m5"), change.get("h1"),
                    int(txns.get("buys", 0)) + int(txns.get("sells", 0)),
                    json.dumps(audit_quote) if audit_quote is not None else None, asof, json.dumps(market), pair_id,
                ),
            )
            self.conn.execute(
                "UPDATE pairs SET next_market_refresh_at=?, updated_at=?, market_unavailable_since=NULL WHERE id=?",
                (now + int(next_delay * 1000), now, pair_id),
            )
            # Keep three hours of quotes for local charts and rolling signals. The same cached timestamp
            # cannot add a second observation or fabricate a new high.
            price = float(market.get('priceUsd') or 0)
            if math.isfinite(price) and price > 0:
                self.conn.execute("""INSERT OR REPLACE INTO pool_samples
                    SELECT ?,?,?,? WHERE EXISTS (SELECT 1 FROM pairs WHERE id=?)""",
                    (pair_id, asof, price, nonnegative_number(volume.get('h24')), pair_id))
            if now >= self._next_sample_cleanup:
                self.conn.execute('DELETE FROM pool_samples WHERE sampled_at < ?', (now - 3 * 3600_000,))
                self._next_sample_cleanup = now + 60_000
            # Evaluate existing Watchlist membership before promotion. A new
            # promotion gets its own cleanup check on the next quote.
            quote_liquidity = nonnegative_number(liquidity.get('usd'))
            if quote_liquidity is not None and quote_liquidity < MIN_LIQUIDITY_USD:
                pair = self.conn.execute('SELECT chain, pair_address FROM pairs WHERE id=?', (pair_id,)).fetchone()
                if pair:
                    self._remove_illiquid_watchlist(pair['chain'], pair['pair_address'], quote_liquidity, now)
            return self.evaluate_staging_quote(pair_id)

    def defer_market(self, pair_ids: list[int], delay_seconds: float):
        next_at = now_ms() + int(delay_seconds * 1000)
        with self.transaction():
            self.conn.executemany(
                "UPDATE pairs SET next_market_refresh_at=? WHERE id=?",
                [(next_at, pair_id) for pair_id in pair_ids],
            )

    def market_missing(self, pair_id: int, delay_seconds: float = 60):
        now = now_ms()
        with self.transaction():
            self.conn.execute("""UPDATE pairs SET market_unavailable_since=COALESCE(market_unavailable_since, ?),
                              next_market_refresh_at=? WHERE id=?""", (now, now + int(delay_seconds * 1000), pair_id))
            self.conn.execute('''UPDATE watchlist SET removed_at=?, removal_reason=?
                WHERE removed_at IS NULL AND EXISTS (
                    SELECT 1 FROM pairs p WHERE p.id=? AND p.identity_verified=1
                    AND p.chain=watchlist.chain AND p.pair_address=watchlist.pair_address
                    AND p.pair_created_at>0 AND p.pair_created_at<=?)''',
                (now, UNAVAILABLE_WATCHLIST_REASON, pair_id, now - TRENDING_MAX_AGE_MS))

    def due_rvol(self, limit: int = 48):
        rows = self.conn.execute(
            """SELECT p.*, r.timeframe, r.rvol AS previous_rvol,
            r.avg_volume_9 AS previous_baseline FROM qualified_rvol r
            JOIN pairs p ON p.id=r.pair_id
            WHERE p.status='QUALIFIED' AND r.next_check_at <= ?
            AND (p.qualified_at >= ? OR EXISTS (
                SELECT 1 FROM qualified_market_snapshot m
                WHERE m.pair_id=p.id AND m.updated_at >= ?))
            ORDER BY r.next_check_at ASC, r.pair_id ASC LIMIT ?""",
            (now_ms(), now_ms() - 30_000, now_ms() - 60_000, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def set_rvol(self, pair_id: int, timeframe: str, ratio, baseline, current_bar, delay_seconds: float, chart=None):
        now = now_ms()
        with self.transaction():
            self.conn.execute(
                """UPDATE qualified_rvol SET rvol=?, avg_volume_9=?,
                current_candle_timestamp=?, current_volume_usd=?, last_checked_at=?,
                next_check_at=?, last_error=NULL, chart_json=? WHERE pair_id=? AND timeframe=?
                AND EXISTS (SELECT 1 FROM pairs WHERE id=? AND status='QUALIFIED')""",
                (ratio, baseline, current_bar.timestamp_ms if current_bar else None,
                 current_bar.volume_usd if current_bar else None, now,
                 now + int(delay_seconds * 1000), json.dumps(chart) if chart is not None else None,
                 pair_id, timeframe, pair_id),
            )

    def rvol_error(self, pair_id: int, timeframe: str, error: str, delay_seconds: float):
        with self.transaction():
            self.conn.execute(
                """UPDATE qualified_rvol SET rvol=NULL, avg_volume_9=NULL,
                current_candle_timestamp=NULL, current_volume_usd=NULL,
                next_check_at=?, last_error=? WHERE pair_id=? AND timeframe=?""",
                (now_ms() + int(delay_seconds * 1000), error[:300], pair_id, timeframe),
            )

    def candidates(self, limit: int = -1, before: int | None = None):
        rows = self.conn.execute(
            """SELECT p.*, c1.volume_usd AS volume_1m, c5.volume_usd AS volume_5m,
            ch.volume_usd AS volume_1h, m.price_usd, m.market_cap, m.volume_h24,
            m.liquidity_usd, t.first_trending_at, t.last_trending_at
            FROM pairs p
            LEFT JOIN candidate_candles c1 ON c1.pair_id=p.id AND c1.timeframe='1m'
            LEFT JOIN candidate_candles c5 ON c5.pair_id=p.id AND c5.timeframe='5m'
            LEFT JOIN candidate_candles ch ON ch.pair_id=p.id AND ch.timeframe='1h'
            LEFT JOIN qualified_market_snapshot m ON m.pair_id=p.id
            LEFT JOIN trending_pools t ON t.chain=p.chain AND t.pair_address=p.pair_address
            WHERE p.exceptional_volume_at IS NULL AND p.staging_removed_at IS NULL AND (p.status IN ('NEW', 'WATCHING_1M', 'WATCHING_5M', 'WATCHING_1H', 'ERROR', 'SCREENING')
                OR (p.trending_only=1 AND p.status IN ('FAILED','UNVERIFIED')))
            AND (? IS NULL OR p.id < ?)""" + self.watch_clause('p.chain') + """
            ORDER BY p.id DESC LIMIT ?""", (before, before, limit)
        ).fetchall()
        return [dict(row) for row in rows]

    def trending_screener(self):
        """Recent trending sightings with a qualifying current market snapshot."""
        timestamp = now_ms()
        rows = self.conn.execute(f"""SELECT p.*, m.price_usd, m.market_cap, m.volume_h24, m.volume_m5, m.volume_h1,
            json_extract(a.payload, '$.vwap') AS vwap, json_extract(a.payload, '$.latest_candle_at') AS vwap_at,
            json_extract(a.payload, '$.vwap_minutes') AS vwap_minutes,
            m.liquidity_usd, m.price_change_5m, m.price_change_1h,
            m.updated_at AS market_updated_at, t.first_trending_at, t.last_trending_at
            FROM trending_pools t JOIN pairs p ON p.chain=t.chain AND p.pair_address=t.pair_address
            JOIN qualified_market_snapshot m ON m.pair_id=p.id
            LEFT JOIN watchlist_volume_analytics a ON a.chain=p.chain AND a.pool_address=p.pair_address
            WHERE {TRENDING_FILTER}
            """ + self.watch_clause('p.chain') + " ORDER BY t.first_trending_at DESC",
            (timestamp - TRENDING_MAX_AGE_MS, timestamp)).fetchall()
        return [dict(row) for row in rows]

    def qualified(self, limit: int = -1, compact: bool = False):
        rows = self.conn.execute(
            f"""SELECT p.*, {CANDLE_VERIFICATION} AS candle_verification,
            m.price_usd, m.market_cap, m.fdv, m.volume_m5,
            m.volume_h1, m.volume_h24, m.liquidity_usd, m.price_change_5m,
            m.price_change_1h, m.txns_m5, m.market_json, m.updated_at AS market_updated_at,
            r1.rvol AS rvol_1m, r5.rvol AS rvol_5m, rh.rvol AS rvol_1h,
            r1.avg_volume_9 AS avg_vol_1m_9,
            r5.avg_volume_9 AS avg_vol_5m_9,
            rh.avg_volume_9 AS avg_vol_1h_9,
            r1.current_candle_timestamp AS rvol_1m_candle_timestamp,
            r5.current_candle_timestamp AS rvol_5m_candle_timestamp,
            rh.current_candle_timestamp AS rvol_1h_candle_timestamp,
            r1.last_checked_at AS rvol_1m_updated_at,
            r5.last_checked_at AS rvol_5m_updated_at,
            rh.last_checked_at AS rvol_1h_updated_at,
            r1.chart_json, a.revision AS liquidity_audit_revision,
            a.status AS liquidity_audit_status, a.indicators_json, t.first_trending_at, t.last_trending_at
            FROM pairs p INDEXED BY idx_pairs_visible LEFT JOIN qualified_market_snapshot m ON m.pair_id=p.id
            LEFT JOIN qualified_rvol r1 ON r1.pair_id=p.id AND r1.timeframe='1m'
            LEFT JOIN qualified_rvol r5 ON r5.pair_id=p.id AND r5.timeframe='5m'
            LEFT JOIN qualified_rvol rh ON rh.pair_id=p.id AND rh.timeframe='1h'
            LEFT JOIN liquidity_audits a ON a.pair_id=p.id
            LEFT JOIN trending_pools t ON t.chain=p.chain AND t.pair_address=p.pair_address
            WHERE {visible_screener('p')}""" + self.watch_clause('p.chain')
            + " ORDER BY COALESCE(p.admitted_at, p.qualified_at) DESC, p.id DESC LIMIT ?", (limit,)
        ).fetchall()
        if compact:
            # Table fields only; retain stable ids for alerts and deletion.
            fields = ('id','chain','dex_id','symbol','name','pinned_at','token_address','pair_address','first_seen_at','pair_created_at',
                      'admitted_at','qualified_at','candle_verification','qualification_trigger','qualification_volume','price_usd',
                      'market_cap','volume_h24','volume_h1','volume_m5','liquidity_usd','price_change_5m','price_change_1h',
                      'dexscreener_url','market_unavailable_since','market_updated_at','liquidity_audit_revision',
                      'liquidity_audit_status', 'indicators_json', 'first_trending_at', 'last_trending_at', 'survival_status')
            return [{key: row[key] for key in fields} for row in rows]
        result = []
        for row in rows:
            fields = dict(row)
            fields.pop('market_tracking_id', None)  # Legacy DBs can still have the retired column.
            fields['chart'] = json.loads(row['chart_json'] or '[]')
            fields['market'] = json.loads(fields.pop('market_json') or 'null')
            result.append(fields)
        return result

    def counts(self):
        rows = self.conn.execute("SELECT status, COUNT(*) AS count FROM pairs WHERE 1=1" + self.watch_clause() + " GROUP BY status").fetchall()
        result = {row["status"]: row["count"] for row in rows}
        result["active_candidates"] = sum(result.get(key, 0) for key in ("NEW", "WATCHING_1M", "WATCHING_5M", "WATCHING_1H", "ERROR"))
        result['screening_candidates'] = result.get('SCREENING', 0)
        return result

    def discovery_count(self):
        return self.conn.execute("""SELECT COUNT(*) FROM pairs
            WHERE exceptional_volume_at IS NULL AND staging_removed_at IS NULL AND (status IN ('NEW','WATCHING_1M','WATCHING_5M','WATCHING_1H','ERROR','SCREENING')
                OR (trending_only=1 AND status IN ('FAILED','UNVERIFIED')))""" + self.watch_clause()).fetchone()[0]
