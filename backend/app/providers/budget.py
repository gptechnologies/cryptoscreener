"""Durable admission control; a single scanner process owns this SQLite ledger."""
from datetime import datetime, timezone
import time


class Deferred(RuntimeError):
    def __init__(self, message, seconds=60):
        super().__init__(message)
        self.seconds = max(1, seconds)


class Budget:
    def __init__(self, db, clock=time.time):
        self.db, self.clock = db, clock
        db.conn.executescript('''
            CREATE TABLE IF NOT EXISTS provider_usage (
                provider TEXT, period TEXT, used INTEGER NOT NULL,
                PRIMARY KEY(provider, period));
            CREATE TABLE IF NOT EXISTS provider_state (key TEXT PRIMARY KEY, value REAL NOT NULL);
        ''')

    def periods(self):
        date = datetime.fromtimestamp(self.clock(), timezone.utc)
        return date.strftime('%Y-%m-%d'), date.strftime('%Y-%m')

    def used(self, provider, period):
        row = self.db.conn.execute('SELECT used FROM provider_usage WHERE provider=? AND period=?', (provider, period)).fetchone()
        return row[0] if row else 0

    def state(self, key):
        row = self.db.conn.execute('SELECT value FROM provider_state WHERE key=?', (key,)).fetchone()
        return row[0] if row else 0

    def set_state(self, key, value):
        with self.db.conn:
            self.db.conn.execute('INSERT INTO provider_state VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, value))

    def charge(self, provider, amount=1):
        with self.db.conn:
            for period in self.periods():
                self.db.conn.execute('INSERT INTO provider_usage VALUES (?,?,?) ON CONFLICT(provider,period) DO UPDATE SET used=used+excluded.used', (provider, period, amount))

    def remaining(self, provider, daily, monthly):
        day, month = self.periods()
        return min(daily - self.used(provider, day), monthly - self.used(provider, month))

    def admit_request(self, provider, rpm, lane=None, lane_rpm=None):
        now = self.clock()
        keys = [(provider + ':next', 60 / rpm)]
        if lane:
            keys.append((provider + ':' + lane + ':next', 60 / lane_rpm))
        delay = max(self.state(provider + ':blocked') - now, *(self.state(k) - now for k, _ in keys))
        if delay > 0:
            raise Deferred('Waiting for ' + provider + ' request budget', delay + .1)
        with self.db.conn:
            for key, spacing in keys:
                self.db.conn.execute('INSERT INTO provider_state VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, now + spacing))
        self.charge(provider)
