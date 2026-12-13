import asyncio
import sqlite3

import pytest

from app.candles import Candle, calculate_rvol, current_rvol
from app.config import Settings
from app.db import Database, now_ms
from app import scanner as scanner_module
from app.scanner import Scanner


PAIR = "6YX9meWTvAYRtCyTbxibAw6RgoXoyyeaCo8R7LMpump"


def bar(timestamp, volume):
    return Candle(timestamp, 1, 1, 1, 1, volume)


def window(resolution, timestamp, previous=None, active_volume=25):
    previous = previous if previous is not None else list(range(1, 10))
    duration = resolution * 60_000
    start = timestamp // duration * duration
    return [bar(start - (9 - index) * duration, volume)
            for index, volume in enumerate(previous)] + [bar(start, active_volume)]


@pytest.mark.parametrize("resolution", [1, 5, 60])
def test_current_candle_uses_exact_previous_nine_and_rolls(resolution):
    duration = resolution * 60_000
    timestamp = 1_800_000_123_456
    bars = window(resolution, timestamp)
    ratio, baseline, current = current_rvol(bars, resolution, timestamp)
    assert baseline == 5.0
    assert ratio == 5.0  # Current 25 / mean(1..9), excluding current.
    assert current.volume_usd == 25

    next_timestamp = bars[-1].timestamp_ms + duration + 500
    bars.append(bar(bars[-1].timestamp_ms + duration, 11))
    ratio, baseline, current = current_rvol(bars, resolution, next_timestamp)
    assert baseline == pytest.approx((sum(range(2, 10)) + 25) / 9)
    assert ratio == pytest.approx(11 / baseline)
    assert current.volume_usd == 11


def test_insufficient_missing_stale_and_zero_baselines():
    timestamp = 1_800_000_123_456
    bars = window(1, timestamp)
    assert calculate_rvol(10, [1] * 8) is None
    assert calculate_rvol(10, [0] * 9) is None
    assert current_rvol(bars[:-1], 1, timestamp) == (None, None, None)
    assert current_rvol(bars, 1, timestamp + 60_000) == (None, None, None)
    gap = bars.copy()
    gap[3] = bar(gap[3].timestamp_ms + 1, gap[3].volume_usd)
    assert current_rvol(gap, 1, timestamp) == (None, None, None)
    zeros = window(1, timestamp, [0] * 9)
    assert current_rvol(zeros, 1, timestamp) == (None, None, bar(zeros[-1].timestamp_ms, 25))


def test_rvol_retirement_preserves_history_without_creating_jobs(tmp_path):
    path = tmp_path / 'scanner.db'
    db = Database(path)
    db.add_discovered('solana', PAIR, 'TEST')
    pair_id = db.get_pair_by_address('solana', PAIR)['id']
    db.qualify(pair_id, '1m', 5001)
    assert db.due_rvol() == []
    with db.transaction():
        db.conn.execute("INSERT INTO qualified_rvol (pair_id,timeframe,rvol,last_checked_at,last_error,next_check_at) VALUES (?, '1m', 2, 1, 'old failure', 0)", (pair_id,))
    db.close()
    db = Database(path)
    assert db.conn.execute('SELECT COUNT(*) FROM qualified_rvol').fetchone()[0] == 1
    assert db.qualified()[0]['rvol_1m'] == 2
    assert not any('rvol' in key for key in db.qualified(compact=True)[0])
    async def scenario():
        scanner = Scanner(Settings(), db)
        try:
            health = scanner.health()
            assert health['rvol_enabled'] is False
            assert not any('rvol' in key for key in health['errors'])
            assert 'estimated_rvol_cycle_seconds' not in health
            rpm = scanner.candles.effective_rpm()
            assert scanner.candles.lane_rates() == {'candidate': rpm * 11 / 12, 'backfill': rpm / 12}
            scanner.start()
            assert {task.get_name() for task in scanner.tasks} == {'discovery', 'candidates', 'market', 'metadata', 'intake', 'trending', 'watchlist-analytics'}
            # Stop before the event loop dispatches any background work.
        finally:
            await scanner.stop()
    asyncio.run(scenario())
    db.close()
