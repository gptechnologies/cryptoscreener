import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('verify', Path(__file__).resolve().parents[2] / 'deploy/verify.py')
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


def test_all_selected_tabs_must_have_recent_reads():
    now = 500_000
    ready = dict(state='empty', last_successful_read=now, filters_verified=True)
    health = dict(watched_chains=['solana'], discovery_views={'5m': ready.copy(), '1h': ready.copy()})
    assert not all(verify.browser_checks(health, now).values())
    health['trending_discovery'] = dict(state='healthy', last_successful_read=now - 60_000)
    assert all(verify.browser_checks(health, now).values())
    health['trending_discovery']['state'] = 'blocked'
    assert not all(verify.browser_checks(health, now).values())
    health['watched_chains'] = ['ethereum']
    assert all(verify.browser_checks(health, now).values())
    health['discovery_views']['5m']['filters_verified'] = False
    assert not all(verify.browser_checks(health, now).values())
    health['discovery_views']['5m'] = ready
    health['discovery_views']['1h']['last_successful_read'] = now - 20_000
    assert not all(verify.browser_checks(health, now).values())
