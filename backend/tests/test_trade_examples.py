from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.config import Settings
from app.db import Database, now_ms
from app.main import create_app


API = '/api/trade-examples'
ADDRESS = 'A' * 32
OTHER = 'B' * 32
IMAGE_HEADERS = {'Content-Type': 'application/octet-stream'}


def png(color='navy'):
    content = BytesIO()
    Image.new('RGB', (30, 20), color).save(content, format='PNG')
    return content.getvalue()


@pytest.fixture
def config(tmp_path):
    path = tmp_path / 'scanner.db'
    db = Database(path)
    with db.transaction():
        db.set_watched_chains([])
        for address, symbol in ((ADDRESS, 'NOVA'), (OTHER, 'SOLAR')):
            db.history.see('solana', address, now_ms(), '1h', symbol, verified=True)
            db.history.fill('solana', address, dex='pumpswap', token_name=f'{symbol} TOKEN', token_address='C'*32)
    db.close()
    return Settings(database_path=path, scanner_source='jupiter', pumpportal_migrations=False,
                    helius_api_key='', streaming_enabled=False, coingecko_demo_api_key='')


def save(client, address=ADDRESS, source='discovery'):
    return client.post(API, json={'chain': 'solana', 'pair_address': address, 'source': source})


def upload(client, example, content):
    return client.post(f'{API}/{example}/images', content=content, headers=IMAGE_HEADERS)


def test_example_survives_restart_and_repeated_saves(config):
    with TestClient(create_app(config)) as client:
        assert client.get(API + '/pairs', params={'q': 'nova'}).json()['pairs'][0]['pair_address'] == ADDRESS
        response = save(client)
        assert response.status_code == 201
        eid = response.json()['example']['id']
        other = save(client, source='watchlist')
        assert (other.status_code, other.json()['example']['id']) == (200, eid)
        assert other.json()['example']['source'] == 'discovery'
        endpoint = f'{API}/{eid}'
        assert client.patch(endpoint, json={'tags': [' Breakout  Setup ', 'breakout setup', '  ']}).json()['tags'] == ['Breakout Setup']
        assert client.patch(endpoint, json={'notes': 'Retest after the first impulse.'}).json()['tags'] == ['Breakout Setup']
        assert client.patch(endpoint, json={'tags': ['x'*33]}).status_code == 422
        image = upload(client, eid, png()).json()
        assert upload(client, eid, png()).json() == image
        second = upload(client, eid, png('white')).json()
        assert second['id'] != image['id']
        assert client.patch(f"{endpoint}/images/{image['id']}", json={'caption': '5-minute chart'}).status_code == 200
        assert client.get(API).json()['examples'][0]['image_count'] == 2
    db = Database(config.database_path)
    with db.transaction():
        db.conn.execute('DELETE FROM discovery_history WHERE pool_address=?', (ADDRESS,))
    db.close()
    with TestClient(create_app(config)) as client:
        example = client.get(endpoint).json()
        assert example['notes'] == 'Retest after the first impulse.'
        assert example['symbol'] == 'NOVA'
        assert [image['caption'] for image in example['images']] == ['5-minute chart', '']
        response = client.get(f"{endpoint}/images/{image['id']}")
        assert response.content == png()
        assert response.headers['content-type'] == 'image/png'
        assert response.headers['cache-control'] == 'private, no-store'
        assert client.delete(endpoint).status_code == 204
        assert client.get(f"{endpoint}/images/{image['id']}").status_code == 404


def test_upload_errors_and_manual_pair(config, monkeypatch):
    monkeypatch.setattr('app.trade_examples.IMAGE_LIMIT', 2048)
    with TestClient(create_app(config)) as client:
        unknown = 'D' * 32
        assert save(client, unknown).status_code == 404
        assert save(client, 'D-?', 'manual').status_code == 422
        eid = save(client, unknown, 'manual').json()['example']['id']
        other = save(client, OTHER).json()['example']['id']
        assert upload(client, eid, b'<svg/>').status_code == 422
        assert upload(client, eid, b'a'*2049).status_code == 413
        assert client.post(f'{API}/{eid}/images', content=png()).status_code == 415
        assert upload(client, 999, png()).status_code == 404
        image = upload(client, eid, png()).json()
        assert client.delete(f"{API}/{other}/images/{image['id']}").status_code == 404
        assert client.delete(f"{API}/{eid}/images/{image['id']}").status_code == 204
        assert client.get(f'{API}/{eid}').json()['image_count'] == 0


def test_chart_comments_review_collections_and_originals_in_export(config):
    import json
    from zipfile import ZipFile

    with TestClient(create_app(config)) as client:
        eid = save(client).json()['example']['id']
        endpoint = f'{API}/{eid}'
        first = upload(client, eid, png()).json()['id']
        last = upload(client, eid, png('green')).json()['id']
        collection = client.post(API + '/library/collections', json={'name': 'Pullbacks'}).json()
        detail = client.patch(endpoint, json={'favorite': True, 'reviewed': True, 'collections': [collection['id']],
                                              'notes': 'After break', 'tags': ['Setup']}).json()
        assert detail['favorite'] and detail['reviewed_at'] and detail['collections'] == [collection['id']]
        comments = f'{endpoint}/images/{last}/comments'
        assert client.post(comments, json={'x': 1.1, 'y': 0.8, 'text': 'Invalid'}).status_code == 422
        comment = client.post(comments, json={'x': .123, 'y': .815, 'text': 'Retest wick'}).json()
        assert client.patch(f'{endpoint}/images/{first}/comments/{comment["id"]}',
                            json={'x': .5, 'y': .1, 'text': 'Wrong screenshot'}).status_code == 404
        assert client.patch(f'{endpoint}/image-order', json={'ids': [first, first]}).status_code == 409
        result = client.patch(f'{endpoint}/image-order', json={'ids': [last, first]}).json()
        assert result['cover_id'] == last
        assert [image['id'] for image in result['images']] == [last, first]
        assert client.get(f'{endpoint}/images/{last}/thumbnail').headers['content-type'] == 'image/webp'
        search = client.get(API + '/library/search', params={'q': 'wick'}).json()
        assert search['comments'][0]['image_id'] == last

    with TestClient(create_app(config)) as client:
        assert client.get(comments).json()['comments'] == [comment]
        detail = client.get(endpoint).json()
        assert detail['cover_id'] == last
        response = client.post(API + '/library/export', json={'ids': [eid]})
        assert response.status_code == 200
        with ZipFile(BytesIO(response.content)) as archive:
            entry, = json.loads(archive.read('manifest.json'))['examples']
            assert entry['notes'] == 'After break' and entry['collections'] == ['Pullbacks']
            assert entry['images'][0]['comments'] == [comment]
            assert archive.read(entry['images'][0]['file']) == png('green')
        assert client.delete(API + f'/library/collections/{collection["id"]}').status_code == 204
        assert client.get(endpoint).json()['image_count'] == 2
        assert client.delete(f'{endpoint}/images/{last}').status_code == 204
        assert client.get(API + '/library/search', params={'q': 'wick'}).json()['comments'] == []


def test_watchlist_manual_add_is_idempotent_and_preserves_observation():
    from test_dynamic_market import admit, market

    db = Database()
    try:
        db.set_watched_chains(['solana'])
        pid = admit(db, market(now_ms() - 60_000))
        assert db.add_to_watchlist(pid)
        assert db.add_to_watchlist(pid)
        saved, = db.watchlist_rows()
        assert saved['watchlist_reason'] == 'manual'
        assert db.save_watchlist_observation(saved['id'], 'Near the breakout level')
        assert db.remove_watchlist(saved['id'])
        assert db.add_to_watchlist(pid)
        restored, = db.watchlist_rows()
        assert restored['id'] == saved['id'] and restored['observation'] == 'Near the breakout level'
        assert db.qualified()[0]['id'] == pid
    finally:
        db.close()


def test_review_migration_backs_up_existing_screenshots(config):
    from contextlib import closing
    import sqlite3
    from hashlib import sha256

    from app.trade_examples import SCHEMA

    original = png()
    with closing(sqlite3.connect(config.database_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute("""
            INSERT INTO trade_examples (chain, pair_address, symbol, source, saved_at, notes)
            VALUES ('solana', ?, 'NOVA', 'manual', 100, 'Existing note')
        """, (ADDRESS,))
        conn.execute("""
            INSERT INTO trade_example_images
                (example_id, digest, content, bytes, content_type, width, height, caption, added_at)
            VALUES (1, ?, ?, ?, 'image/png', 30, 20, 'Existing caption', 101)
        """, (sha256(original).hexdigest(), original, len(original)))
    with TestClient(create_app(config)) as client:
        example = client.get(API + '/1').json()
        assert example['notes'] == 'Existing note'
        assert example['images'][0]['caption'] == 'Existing caption'
        assert client.get(API + '/1/images/1').content == original
        assert not example['favorite']
    backup = config.database_path.with_name(config.database_path.name + '.pre-chart-review.bak')
    assert backup.is_file()
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute('SELECT content FROM trade_example_images').fetchone()[0] == original
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='chart_comments'").fetchone() is None
