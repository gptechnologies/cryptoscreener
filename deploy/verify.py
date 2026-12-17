#!/usr/bin/env python3
"""Read-only upstream readiness check; run on the VPS, not through the public login."""
import argparse
import json
import time
import urllib.request


def browser_checks(health, now):
    views = health.get('discovery_views', {})
    checks = {}
    for name in ('5m', '1h'):
        view = views.get(name, {})
        age = now - (view.get('last_successful_read') or 0)
        checks[f'{name} discovery'] = (
            view.get('state') in ('healthy', 'empty') and view.get('filters_verified') is True
            and 0 <= age <= health.get('discovery_interval_seconds', 5) * 3000
        )
    if 'solana' in health.get('watched_chains', ['solana']):
        trending = health.get('trending_discovery') or {}
        checks['Solana Trending 24H'] = (
            trending.get('state') in ('healthy', 'empty') and not trending.get('intake_error')
            and 0 <= now - (trending.get('last_successful_read') or 0) <= 180000
        )
    return checks


def check(base):
    def read(path):
        with urllib.request.urlopen(base + path, timeout=10) as response:
            return response.read()

    assert json.loads(read('/healthz'))['status'] == 'ok', 'Backend liveness failed'
    assert b'<html' in read('/').lower(), 'Frontend HTML missing'
    snapshot = json.loads(read('/api/snapshot'))
    assert isinstance(snapshot['candidates'], list), 'Candidate snapshot missing'
    assert isinstance(snapshot['qualified'], list), 'Qualified snapshot missing'
    health = json.loads(read('/health'))
    now = time.time() * 1000
    recent = lambda key, age: bool(health.get(key) and 0 <= now - health[key] <= age * 1000)
    native = health.get('discovery_source') == 'helius'
    jupiter = health.get('discovery_source') == 'jupiter'
    label = 'Jupiter and DEX Screener API feeds' if jupiter else 'Helius creation feed connected' if native else 'browser connected'
    checks = {
        label: health.get('providers', {}).get('live') is True if native or jupiter else health.get('browser_connected') is True,
        'discovery refreshing': health.get('discovery_status') == 'LIVE' and recent('last_successful_scan', max(45, health.get('discovery_interval_seconds', 5)*3)),
    }
    if native:
        last_event = health.get('providers', {}).get('last_event')
        checks['pool creations received'] = bool(last_event and 0 <= now - last_event <= 600000)
    else:
        checks.update(browser_checks(health, now))
    if health.get('screener_count', health.get('qualified_count', 0)):
        checks['screener market data refreshing'] = (
            recent('last_market_success', health.get('market_stale_after_seconds', 180))
            and 'market_stale' not in health.get('errors', {}))
    checks['RVOL disabled'] = health.get('rvol_enabled') is False
    if jupiter:
        checks['discovery intake'] = not any(k in health.get('errors', {}) for k in ('intake', 'candle_limit', 'candle_budget'))
    if health.get('candidate_count', 0):
        checks['recent qualification candle data'] = recent('last_chart_success', 600)
    if all(checks.values()):
        with urllib.request.urlopen(base + '/api/events', timeout=15) as response:
            # Every connection must get an immediate snapshot event.
            first_line = response.readline().decode().strip()
            checks['live event connection'] = (
                first_line.startswith('data: ') and
                json.loads(first_line[6:]).get('type') == 'snapshot'
            )
    return checks, health


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8000')
    parser.add_argument('--wait', type=int, default=0)
    args = parser.parse_args()
    deadline = time.monotonic() + max(0, args.wait)
    while True:
        try:
            checks, health = check(args.url.rstrip('/'))
            for label, passed in checks.items():
                print(('PASS' if passed else 'WAIT') + ': ' + label, flush=True)
            print('Candidates: {}; qualified: {}; backlog: {}'.format(
                health.get('candidate_count'), health.get('qualified_count'), health.get('candidate_backlog')))
            providers = health.get('providers') or {}
            if providers.get('mint_queue'):
                queue = providers['mint_queue']
                dex = providers['dex_requests']
                print(f"PumpPortal {providers['migrations']['state']} · {queue['pending']} tracked mints · "
                      f"{queue['due']} due · {dex['total']} DEX requests in 60s · "
                      f"{dex['rate_limits']} DEX rate limits since start")
            if health.get('watched_chains') == []:
                print('Discovery is paused. Select a chain in the scanner and run the check again.')
                return 2
            if health.get('errors'):
                print('Upstream warnings: ' + json.dumps(health['errors']))
            tabs = dict(health.get('discovery_views', {}))
            if 'Solana Trending 24H' in checks:
                tabs['Trending 24H'] = health.get('trending_discovery') or {}
            for label, tab in tabs.items():
                if tab.get('state') == 'blocked':
                    print(f"{label} blocked: {tab.get('last_error')}. Inspect the private viewer and allow the scheduled retry.")
                    return 2
            if all(checks.values()):
                print('Live data checks passed. This checks connectivity, not exhaustive pair coverage or every candle value.')
                return 0
        except Exception as exc:
            print('WAIT: ' + str(exc), flush=True)
        if time.monotonic() >= deadline:
            print('NOT READY: inspect scanner logs; provider access, credit budget, or candle indexing may need attention.')
            return 1
        time.sleep(min(10, max(0, deadline - time.monotonic())))


if __name__ == '__main__':
    raise SystemExit(main())
