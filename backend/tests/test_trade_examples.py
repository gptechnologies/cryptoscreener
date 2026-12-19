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
