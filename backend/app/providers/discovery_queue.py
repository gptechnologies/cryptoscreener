"""Durable, bounded Solana mint retries. Only DEX pool metrics decide admission."""
from ..db import now_ms

HOUR = 3_600_000


def interval_ms(age):
    for limit, seconds in ((60, 5), (300, 10), (900, 30), (1800, 60)):
        if age < limit * 1000:
            return seconds * 1000
    return 120_000


class DiscoveryQueue:
    def __init__(self, db, capacity):
        self.db, self.capacity = db, capacity
        self.conn = db.conn
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS hosted_mints (
                mint TEXT PRIMARY KEY, created INTEGER NOT NULL, due INTEGER NOT NULL,
                migration INTEGER NOT NULL DEFAULT 0, priority INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS hosted_due ON hosted_mints(due);
            CREATE TABLE IF NOT EXISTS hosted_migrations (
                mint TEXT PRIMARY KEY, signature TEXT UNIQUE NOT NULL, received INTEGER NOT NULL
            );
        """)
        self.offer({}, now_ms())

    def offer(self, seeds, now, signature=None):
        with self.db.transaction():
            self.conn.execute("DELETE FROM hosted_mints WHERE created<? OR created>?", (now-HOUR, now))
            self.conn.execute("DELETE FROM hosted_migrations WHERE received<?", (now-24*HOUR,))
            if signature:
                mint, = seeds
                if not self.conn.execute("INSERT OR IGNORE INTO hosted_migrations VALUES (?,?,?)",
                                         (mint, signature, now)).rowcount:
                    return False
                self.conn.execute("""INSERT OR REPLACE INTO hosted_mints(mint,created,due,migration,priority)
                                     VALUES (?,?,?,1,1)""", (mint, now, now))
                self.conn.execute("""DELETE FROM hosted_migrations WHERE mint IN (
                    SELECT mint FROM hosted_migrations ORDER BY received DESC LIMIT -1 OFFSET ?)""",
                                  (self.capacity,))
            else:
                self.conn.executemany("""INSERT INTO hosted_mints(mint,created,due) VALUES (?,?,?)
                    ON CONFLICT(mint) DO UPDATE SET created=excluded.created,due=excluded.due
                    WHERE excluded.created>created AND migration=0""",
                    ((mint, created, now) for mint, created in seeds.items() if 0 <= now-created <= HOUR))
            if self.conn.execute("SELECT COUNT(*) FROM hosted_mints").fetchone()[0] > self.capacity:
                self.conn.execute("""DELETE FROM hosted_mints WHERE mint IN (
                    SELECT mint FROM hosted_mints ORDER BY created DESC, migration DESC LIMIT -1 OFFSET ?)""",
                                  (self.capacity,))
        return True

    def batch(self, now):
        # Bounded head start for a migration's first lookup and near-threshold
        # pools. Older overdue work still overtakes new arrivals under load.
        return self.conn.execute("""SELECT * FROM hosted_mints WHERE created>=? AND due<=?
            ORDER BY due - priority*3000 - migration*5000, created DESC LIMIT 30""",
            (now-HOUR, now)).fetchall()

    def finish(self, batch, now, priority):
        # A migration arriving during a lookup supersedes the old timer.
        with self.db.transaction():
            self.conn.executemany("""UPDATE hosted_mints SET due=?,priority=?,migration=0
                WHERE mint=? AND created=? AND migration=?""",
                ((now + interval_ms(now-row['created']), int(row['mint'] in priority),
                  row['mint'], row['created'], row['migration']) for row in batch))

    def stats(self, now):
        count, due, first = self.conn.execute("""SELECT COUNT(*),SUM(due<=?),MIN(due)
            FROM hosted_mints WHERE created>=?""", (now, now-HOUR)).fetchone()
        return dict(pending=count, due=due or 0, next_at=first,
                    overdue_seconds=max(0, now-(first or now))//1000)
