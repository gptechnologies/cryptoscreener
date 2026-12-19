import sqlite3

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.db import Database, now_ms
from app.main import create_app
from app.trade_examples import TradeExamples
from app.trade_records import TEMPLATE_ROWS, csv_output


@pytest.fixture
def config(tmp_path):
    path = tmp_path / 'scanner.db'
    db = Database(path)
    TradeExamples(db)
    address = 'A' * 32
    with db.transaction():
        db.set_watched_chains([])
        db.history.see('solana', address, now_ms(), '1h', 'OLD', verified=True)
        example_id = db.conn.execute('''INSERT INTO trade_examples (chain, pair_address, source, saved_at)
            VALUES ('solana', ?, 'discovery', ?)''', (address, now_ms())).lastrowid
        db.conn.execute('''INSERT INTO trade_example_images
            (example_id, digest, content, bytes, content_type, width, height, added_at)
            VALUES (?, 'existing', X'1234', 2, 'image/png', 1, 1, ?)''', (example_id, now_ms()))
    db.close()
    return Settings(database_path=path, browser_auto_start=False, pumpportal_migrations=False,
                    scanner_source='jupiter', streaming_enabled=False, helius_api_key='')


def sample(**values):
    return dict(pair='ABC/USD', side='long', quantity='10', entry='5', exit='6', sl='4.5', tp='7',
                entry_time='2026-12-18T10:00:00Z', exit_time='2026-12-18T10:30:00Z',
                quote_currency='USD') | values


def test_additive_migration_preserves_data_and_plan_revisions(config):
    with TestClient(create_app(config)) as client:
        assert client.get('/api/trade-examples').json()['examples'][0]['image_count'] == 1
        first = client.patch('/api/trading-plan', json={'plan': '# Setup', 'risk': '- Rule'}).json()
        assert first['id'] == 1 and first['revision_id']
        revision_id = first['revision_id']
        assert client.patch('/api/trade-examples/1', json={'plan_revision_id': revision_id}).status_code == 200
        second = client.patch('/api/trading-plan', json={
            'plan': 'Revised', 'risk': '- Rule', 'revision_id': revision_id}).json()
        assert second['revision_id'] != revision_id
        assert client.patch('/api/trading-plan', json={'plan': 'Stale', 'risk': '', 'revision_id': revision_id}).status_code == 409
        assert client.get('/api/trade-examples/1').json()['plan_revision_id'] == revision_id
    with sqlite3.connect(str(config.database_path) + '.pre-trading-v1.bak') as backup:
        assert backup.execute('SELECT content FROM trade_example_images').fetchone()[0] == b'\x12\x34'
        assert not backup.execute("SELECT 1 FROM sqlite_master WHERE name='recorded_trades'").fetchone()
    with TestClient(create_app(config)) as client:
        assert client.get('/api/trading-plan').json()['plan'] == 'Revised'
        assert client.get('/api/discovery-history').json()['total'] == 1


def test_csv_roundtrip_precision_and_realized_metrics(config):
    with TestClient(create_app(config)) as client:
        original = client.get('/api/trades/template.csv').text
        assert original == csv_output(TEMPLATE_ROWS)
        extra_pnl = '\n'.join(f'{line},' + ('pnl' if i == 0 else '9999')
                              for i, line in enumerate(original.splitlines()))
        request = {'content': extra_pnl}
        preview = client.post('/api/trades/import/preview', json=request).json()
        assert preview['mapping'][-1] == ['pnl', None]
        assert preview['inserted'] == 3 and not client.get('/api/trades').json()['trades']
        assert client.post('/api/trades/import', json=request).json()['inserted'] == 3
        metrics = client.get('/api/trade-analysis').json()
        assert [point['total'] for point in metrics['curve']] == ['10', '5']
        assert {k: metrics['metrics'][k] for k in ('closed', 'win_rate', 'expectancy', 'average_r', 'profit_factor')} == {
            'closed': 2, 'win_rate': '50', 'expectancy': '2.5', 'average_r': '0.5', 'profit_factor': '2'}
        assert not metrics['net_available']
        assert client.post('/api/trades/import', json={'content': client.get('/api/trades/export.csv').text}).json()['skipped'] == 3
        altered = original.replace('T1,ABC/USD,long,10,5,6', 'T1,ABC/USD,long,10,5,5.5')
        review = client.post('/api/trades/import/preview', json={'content': altered}).json()['rows'][0]
        assert review['status'] == 'review' and review['existing']['exit'] == '6'
        assert client.post('/api/trades/import', json={'content': altered}).json()['updated'] == 0
        assert client.post('/api/trades/import', json={'content': altered,
            'approved_updates': {str(review['line']): review['approval']}}).json()['updated'] == 1
        assert client.get('/api/trade-analysis').json()['metrics']['total'] == '0'


def test_manual_edit_costs_date_filters_and_delete(config):
    with TestClient(create_app(config)) as client:
        trade = client.post('/api/trades', json=sample(costs='1', strategy='Pullback', example_id=1)).json()
        assert trade['net'] == '9' and trade['holding_seconds'] == 1800
        route = f"/api/trades/{trade['id']}"
        endpoint = '/api/trade-analysis?currency=USD&basis=net&strategy=Pullback'
        assert client.get(endpoint).json()['metrics']['total'] == '9'
        assert client.get(endpoint + '&end=2026-12-18T10:00:00Z').json()['metrics']['closed'] == 0
        assert client.post('/api/trades', json=sample(exit_time=None)).status_code == 422
        assert client.post('/api/trades', json=sample(costs='-1')).status_code == 422
        assert client.delete('/api/trade-examples/1').status_code == 204
        assert client.patch(route, json=sample(version=trade['version'])).status_code == 409
        current = client.get('/api/trades').json()['trades'][0]
        assert current['example_id'] is None
        edited = client.patch(route, json=sample(version=current['version'], exit=None, exit_time=None)).json()
        assert edited['status'] == 'open' and edited['gross'] is None
        assert client.delete(route, params={'version': edited['version']}).status_code == 204
        assert not client.get('/api/trades').json()['trades']


def test_decimal_prices_and_csv_timezone_defaults(config):
    with TestClient(create_app(config)) as client:
        csv_text = ('Pair,Side,Qty,Entry Price,Exit Price,Entry Timestamp,Exit Timestamp\n'
                    'TINY/USD,long,100000000000000000000,0.000000000000000000001,0.000000000000000000002,'
                    '2026-12-18 10:00:00,2026-12-18 10:30:00\n')
        payload = {'content': csv_text, 'currency': 'USD'}
        missing_zone = client.post('/api/trades/import/preview', json=payload).json()
        assert missing_zone['rejected'] == 1
        assert 'timezone' in missing_zone['rows'][0]['message']
        payload['source_timezone'] = 'America/New_York'
        assert client.post('/api/trades/import', json=payload).json()['inserted'] == 1
        assert client.post('/api/trades/import', json=payload).json()['skipped'] == 1
        trade = client.get('/api/trades').json()['trades'][0]
        assert trade['entry_time'].startswith('2026-12-18T15:00:00')
        assert trade['gross'] == '0.1' and trade['gross_r'] is None
