import asyncio
from email.utils import formatdate
import json
from types import SimpleNamespace
import pytest
from urllib.parse import parse_qsl, parse_qs, urlencode, urlsplit

from app.db import Database, now_ms
from app.discovery import pairs_from_frame
from app.dexscreener import BrowserSource, DOM_PAIR_ID, PAIR_ADDRESS
from app.config import Settings
from app.scanner import Scanner


PAIR = "6YX9meWTvAYRtCyTbxibAw6RgoXoyyeaCo8R7LMpump"
LOWERCASED_CRATER_ID = "4qd3tdkctsdze4bbbw24qhbi8lxalmmzzibkb4xx7twt"
CANONICAL_CRATER_ADDRESS = "4qD3tDKcTSDze4BBBw24qHbi8LXaLMMzZiBkb4xx7tWT"


def test_socket_frame_extracts_only_solana_pairs():
    frame = {"type": "pairs", "data": {"pairs": [
        {"chainId": "solana", "pairAddress": PAIR, "baseToken": {"symbol": "TEST"}},
        {"chainId": "ethereum", "pairAddress": PAIR, "baseToken": {"symbol": "ETH"}},
        {"chainId": "solana", "pairAddress": "not-an-address"},
    ]}}
    assert pairs_from_frame(json.dumps(frame)) == [{"address": PAIR, "symbol": "TEST"}]
    assert pairs_from_frame(b"not json") == []
    assert pairs_from_frame(b"\xff") == []


def test_delete_qualified_ignores_repeated_discovery_and_clears_chart():
    db = Database()
    try:
        assert db.add_discovered("solana", PAIR, "TEST")
        pair_id = db.get_pair_by_address("solana", PAIR)["id"]
        db.qualify(pair_id, "1m", 5001)
        with db.transaction():
            db.conn.execute("INSERT INTO qualified_rvol (pair_id,timeframe) VALUES (?, '1m')", (pair_id,))
        db.set_rvol(pair_id, "1m", 2, 100, None, 3,
                    [{"time": 1, "open": 1, "high": 2, "low": 1, "close": 2}])
        assert len(db.qualified()[0]["chart"]) == 1
        assert db.delete_qualified(pair_id)
        assert not db.delete_qualified(pair_id)
        assert not db.add_discovered("solana", PAIR, "TEST")
        assert db.qualified() == []
        assert db.due_rvol() == []
        db.set_market(pair_id, {"priceUsd": "1"}, 5)
        assert db.conn.execute("SELECT COUNT(*) FROM qualified_market_snapshot").fetchone()[0] == 0
    finally:
        db.close()


def test_clear_qualified_removes_all_qualified_but_not_candidates():
    db = Database()
    second = "4qD3tDKcTSDze4BBBw24qHbi8LXaLMMzZiBkb4xx7tWT"
    candidate = "G74j3MVzocsWEf8vjgdFQgWQ5dhHp2zUgb731szMRQRQ"
    try:
        for address in (PAIR, second, candidate):
            assert db.add_discovered("solana", address, "TEST")
        for address in (PAIR, second):
            pair_id = db.get_pair_by_address("solana", address)["id"]
            db.qualify(pair_id, "1m", 5001)
            with db.transaction():
                db.conn.execute("INSERT INTO qualified_rvol (pair_id,timeframe) VALUES (?, '1m')", (pair_id,))
            db.set_rvol(pair_id, "1m", 2, 100, None, 3, [{"time": 1}])

        assert set(db.clear_qualified()) == {PAIR, second}
        assert db.clear_qualified() == []
        assert db.qualified() == []
        assert db.conn.execute("SELECT COUNT(*) FROM qualified_rvol").fetchone()[0] == 0
        assert db.get_pair_by_address("solana", candidate) is not None
        assert not db.add_discovered("solana", PAIR, "TEST")
        assert not db.add_discovered("solana", second, "TEST")
    finally:
        db.close()


class StubPage:
    def __init__(self, url, rows=None, empty=False, title='Solana DEX Screener'):
        self.url, self.rows, self.empty, self.heading = url, rows or [], empty, title
        self.closed = False
        self.reloads = 0
        self.navigations = []
    def is_closed(self): return self.closed
    async def title(self): return self.heading
    async def evaluate(self, script):
        return {'rows': self.rows, 'empty': self.empty, 'signature': str(self.rows), 'rejected_rows': 0}
    async def reload(self, **kwargs): self.reloads += 1
    async def close(self): self.closed = True
    def on(self, *args): pass
    async def goto(self, url, **kwargs):
        self.navigations.append(url)
        self.url = url


def browser_fixture(*, both=False):
    source = BrowserSource(Settings())
    source.context = object()
    if not both:
        source.views.pop('1h')
    for view, url in source.settings.discovery_views.items():
        if view not in source.views:
            continue
        source.pages[view] = StubPage(url, [{'chain': 'solana', 'address': LOWERCASED_CRATER_ID, 'symbol': 'CRATER'}])
        source.views[view]['filters_verified'] = True
        source.views[view]['last_navigation_at'] = now_ms()
    return source


def test_browser_discovery_reads_both_filtered_views():
    async def scenario():
        source = browser_fixture(both=True)
        rows = await source.discover()
        assert {row['view'] for row in rows} == {'5m', '1h'}
        assert all(row['chain'] == 'solana' for row in rows)
        assert source.duplicate_rows == 1
        assert source.health()['live']
    asyncio.run(scenario())


def test_production_discovery_returns_healthy_view_while_other_view_is_waiting():
    async def scenario():
        source = browser_fixture(both=True)
        blocked = asyncio.Event()

        async def slow_evaluate(script):
            await blocked.wait()
            return {'rows': [], 'empty': True}

        source.pages['5m'].evaluate = slow_evaluate
        try:
            rows = await asyncio.wait_for(source.discover(wait_for_all=False), 2)
            assert [row['view'] for row in rows] == ['1h']
            assert source.views['1h']['state'] == 'healthy' and not source.reads['5m'].done()
        finally:
            await source.close()

    asyncio.run(scenario())


def test_five_second_reads_reuse_the_page_even_when_query_order_is_normalized():
    async def scenario():
        source = browser_fixture()
        page = source.pages['5m']
        parts = urlsplit(page.url)
        page.url = parts._replace(path='', query=urlencode(list(reversed(parse_qsl(parts.query))))).geturl()
        assert source.settings.discovery_interval == 5
        for _ in range(3):
            assert len(await source.discover()) == 1
        assert page.navigations == []
        assert page.reloads == 0
    asyncio.run(scenario())


def test_changing_selected_chains_retargets_the_same_tab_once():
    async def scenario():
        source = browser_fixture()
        page = source.pages['5m']
        async def validate(page, view): source.views[view]['filters_verified'] = True
        source._validate_filters = validate
        source.set_watched_chains(['solana'])
        assert len(await source.discover()) == 1
        source.set_watched_chains(['base'])
        assert not source.views['5m']['filters_verified']
        assert source.views['5m']['last_successful_read'] is None
        page.rows = [{'chain': 'base', 'address': '0x' + 'a' * 40, 'symbol': 'BASE'}]
        assert (await source.discover())[0]['chain'] == 'base'
        assert parse_qs(urlsplit(page.url).query)['chainIds'] == ['base']
        assert len(page.navigations) == 1
        assert source.pages['5m'] is page
        source.set_watched_chains(['base'])
        assert len(await source.discover()) == 1
        assert len(page.navigations) == 1 and page.reloads == 0
    asyncio.run(scenario())


def test_old_inflight_read_cannot_admit_rows_or_verify_the_new_selection():
    async def scenario():
        source = browser_fixture()
        entered, release = asyncio.Event(), asyncio.Event()
        page = source.pages['5m']
        evaluate = page.evaluate
        async def delayed(script):
            entered.set()
            await release.wait()
            return await evaluate(script)
        page.evaluate = delayed
        read = asyncio.create_task(source.discover())
        await entered.wait()
        source.set_watched_chains(['base'])
        release.set()
        assert await read == []
        assert source.views['5m']['state'] == 'starting'
        assert not source.views['5m']['filters_verified']
        assert source.views['5m']['last_successful_read'] is None
        assert source.dom_rows == 0
    asyncio.run(scenario())


def test_upstream_chain_filter_mismatch_is_reported_instead_of_admitted():
    async def scenario():
        source = browser_fixture()
        source.pages['5m'].rows = [{'chain': 'base', 'address': '0x' + 'a' * 40, 'symbol': 'BASE'}]
        assert await source.discover() == []
        assert source.views['5m']['state'] == 'error'
        assert 'chain filter' in source.views['5m']['last_error']
    asyncio.run(scenario())


def test_pausing_all_chains_skips_discovery_and_preserves_upstream_cooldown():
    async def scenario():
        source = browser_fixture()
        deadline = now_ms() + 900000
        source.views['5m'].update(state='blocked', next_retry_at=deadline, last_error='Rate limited')
        source.set_watched_chains([])
        source.context = None
        assert await source.discover() == []
        assert source.views['5m']['state'] == 'paused'
        source.set_watched_chains(['base'])
        assert source.views['5m']['next_retry_at'] == deadline
        assert source.views['5m']['state'] == 'blocked'
        assert source.views['5m']['last_error'] == 'Rate limited'
    asyncio.run(scenario())


def test_chain_change_wakes_discovery_without_waiting_for_the_next_interval():
    async def scenario():
        db = Database()
        scanner = Scanner(Settings(), db)
        source = browser_fixture()
        scanner.browser = source
        first, second, paused = asyncio.Event(), asyncio.Event(), asyncio.Event()
        reads = []
        discover = source.discover
        async def read(**kwargs):
            rows = await discover(**kwargs)
            reads.append(rows)
            (first if len(reads) == 1 else second).set()
            return rows
        source.discover = read
        async def validate(page, view): source.views[view]['filters_verified'] = True
        source._validate_filters = validate
        wait = scanner.wait_for_discovery
        async def waiting(seconds):
            if not db.watched_chains:
                paused.set()
            await wait(seconds)
        scanner.wait_for_discovery = waiting
        scanner.tasks.append(asyncio.create_task(scanner.discovery_loop()))
        try:
            await asyncio.wait_for(first.wait(), .5)
            source.pages['5m'].rows = [{'chain': 'base', 'address': '0x' + 'a' * 40, 'symbol': 'BASE'}]
            scanner.set_watched_chains(['base'])
            await asyncio.wait_for(second.wait(), .5)
            assert reads[1][0]['chain'] == 'base'
            scanner.set_watched_chains([])
            await asyncio.wait_for(paused.wait(), .5)
            assert len(reads) == 2
        finally:
            await scanner.stop()
            db.close()
    asyncio.run(scenario())


def test_dom_accepts_lowercased_pair_id_before_canonical_api_validation():
    assert DOM_PAIR_ID.fullmatch(LOWERCASED_CRATER_ID)
    assert not PAIR_ADDRESS.fullmatch(LOWERCASED_CRATER_ID)
    assert PAIR_ADDRESS.fullmatch(CANONICAL_CRATER_ADDRESS)
    assert not DOM_PAIR_ID.fullmatch('not/a/pair')


def test_challenge_backs_off_and_keeps_page_for_human_input():
    async def scenario():
        source = browser_fixture()
        source.pages['5m'].heading = 'Just a moment...'
        before = now_ms()
        assert await source.discover() == []
        assert source.views['5m']['state'] == 'blocked'
        assert source.views['5m']['next_retry_at'] >= before + 290000
        assert not source.pages['5m'].closed
        assert not source.health()['live']
        assert await source.discover() == []
        async def validate(page, view):
            assert view == '5m'
            source.views[view]['filters_verified'] = True

        source._validate_filters = validate
        source.pages['5m'].heading = 'Solana DEX Screener'
        assert len(await source.discover()) == 1
        assert source.health()['live']
        assert not source.pages['5m'].navigations and not source.pages['5m'].reloads
    asyncio.run(scenario())


@pytest.mark.parametrize('trending', [False, True])
def test_http_403_recovers_in_the_open_tab_without_navigating(trending, monkeypatch):
    async def scenario():
        source = browser_fixture(both=True)
        page = StubPage('about:blank')
        if trending:
            source.trending_page = page
        else:
            source.pages['5m'] = page
        health = source.trending if trending else source.views['5m']
        read = source.discover_trending if trending else source.discover
        verified = []

        async def validate(page, view):
            verified.append(view)
            source.views[view]['filters_verified'] = True

        source._validate_filters = validate
        timestamp = now_ms()
        monkeypatch.setattr('app.dexscreener.now_ms', lambda: timestamp)
        initial_goto = page.goto

        async def forbidden(url, **kwargs):
            await initial_goto(url, **kwargs)
            return SimpleNamespace(status=403, headers={})

        page.goto = forbidden
        rows = await read()
        assert health['state'] == 'blocked'
        assert health['last_error'] == 'Dexscreener page HTTP 403'
        assert {row['view'] for row in rows} == (set() if trending else {'1h'})
        if trending:
            assert source.trending_interval() == 5
        retry_at = health['next_retry_at']

        timestamp += 5_000
        await read()
        assert health['state'] == 'blocked'
        assert health['next_retry_at'] == retry_at
        assert len(page.navigations) == 1

        page.rows = [{'chain': 'solana', 'address': LOWERCASED_CRATER_ID, 'symbol': 'CRATER'}]
        rows = await read()
        assert any(row['address'] == LOWERCASED_CRATER_ID and (trending or row['view'] == '5m') for row in rows)
        assert health['state'] == 'healthy' and health['last_error'] is None
        assert health['next_retry_at'] == retry_at
        assert verified == ([] if trending else ['5m'])
        assert len(page.navigations) == 1 and page.reloads == 0
        if trending:
            assert source.trending_interval() == 60

    asyncio.run(scenario())


def test_filtered_tab_waits_for_results_before_checking_filters(monkeypatch):
    async def scenario():
        source = browser_fixture(both=True)
        page = source.pages['5m']
        ready_rows, page.rows = page.rows, []
        health = source.views['5m']
        timestamp = now_ms()
        monkeypatch.setattr('app.dexscreener.now_ms', lambda: timestamp)
        health.update(filters_verified=False, last_navigation_at=timestamp)
        verified = []

        async def validate(page, view):
            verified.append(view)
            source.views[view]['filters_verified'] = True

        source._validate_filters = validate
        assert {row['view'] for row in await source.discover()} == {'1h'}
        assert health['state'] == 'starting' and health['last_error'] is None
        assert verified == []

        timestamp += 20_000
        page.rows = ready_rows
        assert {row['view'] for row in await source.discover()} == {'5m', '1h'}
        assert source.health()['live'] and verified == ['5m']
        assert not page.navigations and not page.reloads

        # A parser with neither rows nor an empty marker must eventually surface an error.
        health.update(state='starting', filters_verified=False)
        timestamp += 11_000
        page.rows = []
        await source.discover()
        assert health['state'] == 'error'

    asyncio.run(scenario())


def test_explicit_empty_view_is_healthy_but_missing_structure_is_error():
    async def scenario():
        source = browser_fixture()
        source.pages['5m'].rows = []
        source.pages['5m'].empty = True
        await source.discover()
        assert source.views['5m']['state'] == 'empty'
        assert source.health()['live']
        source.pages['5m'].empty = False
        await source.discover()
        assert source.views['5m']['state'] == 'error'
        assert 'explicit empty' in source.views['5m']['last_error']
    asyncio.run(scenario())


def test_socket_does_not_fold_canonical_addresses():
    a, b = 'A'*32, 'a'*32
    assert len(pairs_from_frame(json.dumps([{'chainId':'solana','pairAddress':x} for x in (a,b)]))) == 2


def test_closed_page_recovers_in_the_existing_browser():
    async def scenario():
        source = browser_fixture()
        closed = source.pages['5m']
        closed.closed = True
        class Context:
            async def new_page(self):
                return StubPage('about:blank', closed.rows)
        source.context = Context()
        async def validate(page, view): source.views[view]['filters_verified'] = True
        source._validate_filters = validate
        assert len(await source.discover()) == 1
        assert source.pages['5m'] is not closed
        assert source.health()['live']
    asyncio.run(scenario())


def test_stalled_view_reloads_but_healthy_browser_does_not_imply_live():
    async def scenario():
        source = browser_fixture()
        await source.discover()
        source.views['5m']['last_activity_at'] = now_ms()-130000
        await source.discover()
        assert source.pages['5m'].reloads == 1
        assert source.views['5m']['state'] == 'stale'
        assert source.is_connected() and not source.health()['live']
    asyncio.run(scenario())


@pytest.mark.parametrize('http_date', [False, True])
def test_page_rate_limit_honors_long_retry_after_without_closing_page(http_date, monkeypatch):
    async def scenario():
        source = browser_fixture()
        source.pages['5m'].url = 'about:blank'
        page = source.pages['5m']
        before = now_ms()
        monkeypatch.setattr('app.dexscreener.now_ms', lambda: before)
        retry_after = formatdate(before // 1000 + 901, usegmt=True) if http_date else '900'

        async def blocked(url, **kwargs):
            page.url = url
            return SimpleNamespace(status=429, headers={'retry-after': retry_after})

        page.goto = blocked
        assert await source.discover() == []
        assert source.views['5m']['state'] == 'blocked'
        assert source.views['5m']['next_retry_at'] >= before+900000
        assert not page.closed
        # Even if Chrome can display rows, don't start probing during a 429 cooldown.
        assert await source.discover() == []
        assert source.views['5m']['state'] == 'blocked'
    asyncio.run(scenario())


def test_parser_recovery_keeps_page_visible_until_the_next_retry():
    async def scenario():
        source = browser_fixture()
        page = source.pages['5m']
        assert len(await source.discover()) == 1
        page.rows = []
        for _ in range(3):
            source.views['5m']['next_retry_at'] = 0
            await source.discover()
        assert page.url == source.settings.discovery_views['5m'] and not page.closed
        assert source.views['5m']['reload_pending']
        page.rows = [{'chain': 'solana', 'address': LOWERCASED_CRATER_ID, 'symbol': 'CRATER'}]
        source.views['5m']['next_retry_at'] = 0
        async def validate(page, view): source.views[view]['filters_verified'] = True
        source._validate_filters = validate
        assert len(await source.discover()) == 1
        assert source.health()['live']
    asyncio.run(scenario())


@pytest.mark.parametrize('volume_5m,volume_1h,liquidity', [
    ('10000', '', '5000'), ('10000', '100000', '5000'), ('10000', '', '30000'),
    ('10000', '100000', ''),
    ('', '100000', ''), ('10000', '', ''),
])
def test_effective_filters_require_only_the_expected_volume_and_liquidity_floor(volume_5m, volume_1h, liquidity):
    async def scenario():
        source = BrowserSource(Settings())
        class Field:
            def __init__(self, name): self.name = name
            async def evaluate(self, script):
                return {'Pair Age': ['', '5'], 'Liquidity': [liquidity, ''],
                        '5M volume': [volume_5m, ''], '1H volume': [volume_1h, '']}[self.name]
        class Page:
            def get_by_role(self, *args, **kwargs): return self
            def get_by_text(self, name, **kwargs): return Field(name)
            def locator(self, *args): return self
            async def click(self, **kwargs): pass
            async def input_value(self): return 'minutes'
        if volume_5m and not volume_1h and liquidity == '5000':
            await source._validate_filters(Page(), '5m')
            assert source.views['5m']['filters_verified']
        else:
            with pytest.raises(RuntimeError, match='filter'):
                await source._validate_filters(Page(), '5m')
            assert not source.views['5m']['filters_verified']
    asyncio.run(scenario())
