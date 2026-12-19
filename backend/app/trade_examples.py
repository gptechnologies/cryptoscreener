"""Persistent chart examples, independent of the scanner's active pair tables."""
from hashlib import sha256
from io import BytesIO
import json
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from PIL import Image
from starlette.concurrency import run_in_threadpool

from .chart_review import COMMENT_FIELDS, export_examples, migrate_review, thumbnail
from .db import now_ms
from .dexscreener import valid_pool


router = APIRouter(prefix='/api/trade-examples')
IMAGE_LIMIT = 8 * 1024 * 1024
LIBRARY_LIMIT = 512 * 1024 * 1024
IMAGE_TYPES = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp'}
PAIR_FIELDS = '''chain, pool_address AS pair_address, symbol, token_name AS name,
                 token_address, dex AS dex_id'''
EXAMPLE_FIELDS = '''e.id, e.chain, e.pair_address, e.symbol, e.name, e.token_address,
                    e.dex_id, e.source, e.saved_at, e.tags,
                    e.plan_revision_id, e.favorite, e.reviewed_at,
                    (SELECT id FROM trade_example_images i WHERE i.example_id=e.id
                        ORDER BY COALESCE(i.position, i.id), i.id LIMIT 1) AS cover_id,
                    (SELECT json_group_array(collection_id) FROM review_collection_examples c
                        WHERE c.example_id=e.id) AS collections,
                    (SELECT COUNT(*) FROM trade_example_images i WHERE i.example_id=e.id) AS image_count'''
IMAGE_FIELDS = 'id, content_type, width, height, caption, added_at'
SCHEMA = '''
    CREATE TABLE IF NOT EXISTS trade_examples (
        id INTEGER PRIMARY KEY AUTOINCREMENT, chain TEXT NOT NULL, pair_address TEXT NOT NULL,
        symbol TEXT, name TEXT, token_address TEXT, dex_id TEXT, source TEXT NOT NULL,
        saved_at INTEGER NOT NULL, tags TEXT NOT NULL DEFAULT '[]', notes TEXT NOT NULL DEFAULT '',
        UNIQUE(chain, pair_address)
    );
    CREATE TABLE IF NOT EXISTS trade_example_images (
        id INTEGER PRIMARY KEY AUTOINCREMENT, example_id INTEGER NOT NULL,
        digest TEXT NOT NULL, content BLOB NOT NULL, bytes INTEGER NOT NULL,
        content_type TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
        caption TEXT NOT NULL DEFAULT '', added_at INTEGER NOT NULL,
        UNIQUE(example_id, digest)
    );
'''


class PairInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    chain: str = Field(min_length=1, max_length=64)
    pair_address: str = Field(min_length=2, max_length=200)
    source: Literal['volume', 'pinned', 'watchlist', 'discovery', 'streaming', 'manual'] = 'manual'


class ExampleUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tags: Optional[list[str]] = Field(default=None, max_length=12)
    notes: Optional[str] = Field(default=None, max_length=5000)
    plan_revision_id: Optional[int] = Field(default=None, gt=0)
    favorite: Optional[bool] = None
    reviewed: Optional[bool] = None
    collections: Optional[list[int]] = Field(default=None, max_length=50)


class CaptionUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    caption: str = Field(max_length=240)


class CommentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    text: str = Field(min_length=1, max_length=3000)


class ImageOrder(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ids: list[int] = Field(min_length=1, max_length=30)


class CollectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=60)


class TagEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=32)
    replacement: str = Field(default='', max_length=32)


class ExportSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ids: list[int] = Field(min_length=1, max_length=50)


def serialize(row):
    result = dict(row)
    result['tags'] = json.loads(result['tags'])
    result['collections'] = json.loads(result['collections'])
    result['favorite'] = bool(result['favorite'])
    return result


def clean_tags(values):
    normalized = {}
    for value in values:
        tag = ' '.join(value.split())
        if len(tag) > 32:
            raise HTTPException(422, 'Tags can contain up to 32 characters.')
        if tag:
            normalized.setdefault(tag.casefold(), tag)
    return list(normalized.values())


class TradeExamples:
    def __init__(self, db, path=None):
        self.db = db
        self.conn = db.conn
        self.path = path
        self.conn.executescript(SCHEMA)
        migrate_review(db)

    def list(self):
        rows = self.conn.execute(f'SELECT {EXAMPLE_FIELDS} FROM trade_examples e ORDER BY e.id DESC')
        return [serialize(row) for row in rows]

    def require(self, example_id):
        row = self.conn.execute(f'SELECT {EXAMPLE_FIELDS}, e.notes FROM trade_examples e WHERE e.id=?',
                                (example_id,)).fetchone()
        if row is None:
            raise HTTPException(404, 'Trade example not found.')
        return serialize(row)

    def detail(self, example_id):
        result = self.require(example_id)
        rows = self.conn.execute(f'SELECT {IMAGE_FIELDS} FROM trade_example_images WHERE example_id=? ORDER BY COALESCE(position,id),id',
                                 (example_id,))
        result['images'] = [dict(row) for row in rows]
        return result

    def search(self, term):
        rows = self.conn.execute(f'''SELECT {PAIR_FIELDS}
            FROM discovery_history
            WHERE instr(lower(symbol), lower(:q)) OR instr(lower(token_name), lower(:q))
               OR instr(pool_address, :q) OR instr(token_address, :q) OR :q=''
            ORDER BY (pool_address=:q) DESC, (token_address=:q) DESC,
                     (lower(symbol)=lower(:q)) DESC, discovered_at DESC LIMIT 20''', {'q': term})
        return [dict(row) for row in rows]

    def save(self, pair):
        chain, address = pair.chain, pair.pair_address
        if not valid_pool(chain, address, url_identifier=True):
            raise HTTPException(422, 'Enter a valid chain and pool address.')
        with self.db.transaction():
            alias = self.conn.execute('''SELECT pool_address FROM discovery_history_aliases
                WHERE chain=? AND identifier=?''', (chain, address)).fetchone()
            canonical = alias['pool_address'] if alias else address
            # A saved listing can acquire a canonical pool address after intake.
            existing = self.conn.execute('''SELECT id, pair_address FROM trade_examples
                WHERE chain=? AND (pair_address=? OR pair_address IN (
                    SELECT identifier FROM discovery_history_aliases WHERE chain=? AND pool_address=?
                )) ORDER BY (pair_address=?) DESC, id LIMIT 1''',
                (chain, canonical, chain, canonical, canonical)).fetchone()
            metadata = self.conn.execute(f'''SELECT {PAIR_FIELDS} FROM discovery_history
                WHERE chain=? AND pool_address=?''', (chain, canonical)).fetchone()
            if existing:
                if existing['pair_address'] != canonical and metadata:
                    self.conn.execute('''UPDATE trade_examples SET pair_address=?, symbol=COALESCE(?, symbol),
                        name=COALESCE(?, name), token_address=COALESCE(?, token_address),
                        dex_id=COALESCE(?, dex_id) WHERE id=?''',
                        (canonical, metadata['symbol'], metadata['name'], metadata['token_address'],
                         metadata['dex_id'], existing['id']))
                return False, self.detail(existing['id'])
            if metadata is None and pair.source != 'manual':
                raise HTTPException(404, 'This pair could not be found in scanner history.')
            if metadata is None and not valid_pool(chain, canonical):
                raise HTTPException(422, 'Use the exact pool address from the chart.')
            fields = (metadata['symbol'], metadata['name'], metadata['token_address'], metadata['dex_id']) if metadata else (None,) * 4
            cursor = self.conn.execute('''INSERT INTO trade_examples
                (chain, pair_address, symbol, name, token_address, dex_id, source, saved_at)
                VALUES (?,?,?,?,?,?,?,?)''', (chain, canonical, *fields, pair.source, now_ms()))
            return True, self.detail(cursor.lastrowid)

    def add_image(self, example_id, content, image_info):
        digest = sha256(content).hexdigest()
        with self.db.transaction():
            self.require(example_id)
            existing = self.conn.execute(f'''SELECT {IMAGE_FIELDS} FROM trade_example_images
                WHERE example_id=? AND digest=?''', (example_id, digest)).fetchone()
            if existing:
                return dict(existing)
            if self.conn.execute('SELECT COUNT(*) FROM trade_example_images WHERE example_id=?',
                                 (example_id,)).fetchone()[0] >= 30:
                raise HTTPException(409, 'This example already has 30 screenshots.')
            used = self.conn.execute('SELECT COALESCE(SUM(bytes), 0) FROM trade_example_images').fetchone()[0]
            if used + len(content) > LIBRARY_LIMIT:
                raise HTTPException(409, 'Screenshot storage is full. Remove an image to make room.')
            position = self.conn.execute('''SELECT COALESCE(MAX(COALESCE(position,id)), 0)+1
                FROM trade_example_images WHERE example_id=?''', (example_id,)).fetchone()[0]
            row = self.conn.execute(f'''INSERT INTO trade_example_images
                (example_id, digest, content, bytes, content_type, width, height, added_at, position) VALUES (?,?,?,?,?,?,?,?,?)
                RETURNING {IMAGE_FIELDS}''', (example_id, digest, content, len(content), *image_info, now_ms(), position)).fetchone()
            return dict(row)

    def delete(self, example_id):
        with self.db.transaction():
            self.require(example_id)
            self.conn.execute('UPDATE recorded_trades SET example_id=NULL, version=version+1, updated_at=? WHERE example_id=?',
                              (now_ms(), example_id))
            self.conn.execute('''DELETE FROM chart_comments WHERE image_id IN (
                SELECT id FROM trade_example_images WHERE example_id=?)''', (example_id,))
            self.conn.execute('DELETE FROM review_collection_examples WHERE example_id=?', (example_id,))
            self.conn.execute('DELETE FROM trade_example_images WHERE example_id=?', (example_id,))
            self.conn.execute('DELETE FROM trade_examples WHERE id=?', (example_id,))


def check_image(content):
    try:
        with Image.open(BytesIO(content), formats=list(IMAGE_TYPES)) as image:
            width, height = image.size
            if width * height > 16_000_000 or getattr(image, 'is_animated', False):
                raise HTTPException(422, 'Choose a still image under 16 megapixels.')
            media_type = IMAGE_TYPES[image.format]
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(422, 'Choose a valid PNG, JPEG, or WebP screenshot.') from None
    return media_type, width, height


def store(request):
    return request.app.state.trade_examples


def require_type(request, media_type):
    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != media_type:
        raise HTTPException(415, 'Unsupported request format.')


@router.get('')
async def list_examples(request: Request):
    return {'examples': store(request).list()}


@router.get('/pairs')
async def find_pairs(request: Request, q: str = Query('', max_length=200)):
    return {'pairs': store(request).search(q.strip())}


@router.post('')
async def add_example(request: Request, pair: PairInput, response: Response):
    require_type(request, 'application/json')
    created, example = store(request).save(pair)
    response.status_code = 201 if created else 200
    return {'created': created, 'example': example}


@router.get('/{example_id}')
async def example_detail(request: Request, example_id: int):
    return store(request).detail(example_id)


@router.patch('/{example_id}')
async def update_example(request: Request, example_id: int, data: ExampleUpdate):
    examples = store(request)
    with examples.db.transaction():
        examples.require(example_id)
        if data.tags is not None:
            examples.conn.execute('UPDATE trade_examples SET tags=? WHERE id=?',
                                  (json.dumps(clean_tags(data.tags)), example_id))
        if data.notes is not None:
            examples.conn.execute('UPDATE trade_examples SET notes=? WHERE id=?', (data.notes, example_id))
        if data.favorite is not None:
            examples.conn.execute('UPDATE trade_examples SET favorite=? WHERE id=?', (data.favorite, example_id))
        if data.reviewed is not None:
            examples.conn.execute('UPDATE trade_examples SET reviewed_at=? WHERE id=?',
                                  (now_ms() if data.reviewed else None, example_id))
        if data.collections is not None:
            ids = set(data.collections)
            known = {row['id'] for row in examples.conn.execute('SELECT id FROM review_collections')}
            if ids - known:
                raise HTTPException(404, 'A selected collection no longer exists.')
            examples.conn.execute('DELETE FROM review_collection_examples WHERE example_id=?', (example_id,))
            examples.conn.executemany('INSERT INTO review_collection_examples VALUES (?,?)',
                                      [(id_, example_id) for id_ in ids])
        if 'plan_revision_id' in data.model_fields_set:
            revision = data.plan_revision_id
            if revision and not examples.conn.execute('SELECT 1 FROM trading_plan_revisions WHERE id=?',
                                                      (revision,)).fetchone():
                raise HTTPException(422, 'The selected plan revision does not exist.')
            examples.conn.execute('UPDATE trade_examples SET plan_revision_id=? WHERE id=?', (revision, example_id))
        return examples.detail(example_id)


@router.delete('/{example_id}', status_code=204)
async def delete_example(request: Request, example_id: int):
    store(request).delete(example_id)


@router.post('/{example_id}/images')
async def upload_image(request: Request, example_id: int):
    require_type(request, 'application/octet-stream')
    store(request).require(example_id)
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > IMAGE_LIMIT:
            raise HTTPException(413, 'Choose an image up to 8 MB.')
        content.extend(chunk)
    payload = bytes(content)
    image_info = await run_in_threadpool(check_image, payload)
    return store(request).add_image(example_id, payload, image_info)


@router.get('/{example_id}/images/{image_id}')
async def screenshot(request: Request, example_id: int, image_id: int):
    row = store(request).conn.execute('''SELECT content, content_type FROM trade_example_images
        WHERE example_id=? AND id=?''', (example_id, image_id)).fetchone()
    if not row:
        raise HTTPException(404, 'Screenshot not found.')
    return Response(row['content'], media_type=row['content_type'],
                    headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.patch('/{example_id}/images/{image_id}')
async def caption(request: Request, example_id: int, image_id: int, data: CaptionUpdate):
    examples = store(request)
    with examples.db.transaction():
        row = examples.conn.execute(f'''UPDATE trade_example_images SET caption=? WHERE example_id=? AND id=?
            RETURNING {IMAGE_FIELDS}''', (data.caption.strip(), example_id, image_id)).fetchone()
        if not row:
            raise HTTPException(404, 'Screenshot not found.')
        return dict(row)


@router.delete('/{example_id}/images/{image_id}', status_code=204)
async def delete_image(request: Request, example_id: int, image_id: int):
    examples = store(request)
    with examples.db.transaction():
        cursor = examples.conn.execute('DELETE FROM trade_example_images WHERE example_id=? AND id=?',
                                       (example_id, image_id))
        if not cursor.rowcount:
            raise HTTPException(404, 'Screenshot not found.')
        examples.conn.execute('DELETE FROM chart_comments WHERE image_id=?', (image_id,))


def image_record(examples, example_id, image_id, fields='id'):
    row = examples.conn.execute(f'SELECT {fields} FROM trade_example_images WHERE example_id=? AND id=?',
                                (example_id, image_id)).fetchone()
    if not row:
        raise HTTPException(404, 'Screenshot not found.')
    return row


@router.get('/{example_id}/images/{image_id}/thumbnail')
async def screenshot_thumbnail(request: Request, example_id: int, image_id: int):
    row = image_record(store(request), example_id, image_id, 'content')
    content = await run_in_threadpool(thumbnail, row['content'])
    return Response(content, media_type='image/webp', headers={
        'Cache-Control': 'private, max-age=3600', 'X-Content-Type-Options': 'nosniff',
    })


@router.patch('/{example_id}/image-order')
async def order_images(request: Request, example_id: int, order: ImageOrder):
    examples = store(request)
    with examples.db.transaction():
        example = examples.detail(example_id)
        if sorted(order.ids) != sorted(image['id'] for image in example['images']):
            raise HTTPException(409, 'Screenshots changed. Reopen the example and try again.')
        examples.conn.executemany('UPDATE trade_example_images SET position=? WHERE id=?',
                                  enumerate(order.ids, 1))
        return examples.detail(example_id)


@router.get('/{example_id}/images/{image_id}/comments')
async def list_comments(request: Request, example_id: int, image_id: int):
    examples = store(request)
    image_record(examples, example_id, image_id)
    rows = examples.conn.execute(f'SELECT {COMMENT_FIELDS} FROM chart_comments WHERE image_id=? ORDER BY id', (image_id,))
    return {'comments': [dict(row) for row in rows]}


def save_comment(examples, example_id, image_id, comment, comment_id=None):
    text = comment.text.strip()
    if not text:
        raise HTTPException(422, 'Enter a comment.')
    timestamp = now_ms()
    with examples.db.transaction():
        image_record(examples, example_id, image_id)
        if comment_id is None:
            count = examples.conn.execute('SELECT COUNT(*) FROM chart_comments WHERE image_id=?', (image_id,)).fetchone()[0]
            if count >= 200:
                raise HTTPException(409, 'This screenshot already has 200 comments.')
            row = examples.conn.execute(f"""INSERT INTO chart_comments (image_id,x,y,text,created_at,updated_at)
                VALUES (?,?,?,?,?,?) RETURNING {COMMENT_FIELDS}""",
                (image_id, comment.x, comment.y, text, timestamp, timestamp)).fetchone()
        else:
            row = examples.conn.execute(f"""UPDATE chart_comments SET x=?, y=?, text=?, updated_at=?
                WHERE image_id=? AND id=? RETURNING {COMMENT_FIELDS}""",
                (comment.x, comment.y, text, timestamp, image_id, comment_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'Comment not found.')
        return dict(row)


@router.post('/{example_id}/images/{image_id}/comments', status_code=201)
async def add_comment(request: Request, example_id: int, image_id: int, comment: CommentInput):
    require_type(request, 'application/json')
    return save_comment(store(request), example_id, image_id, comment)


@router.patch('/{example_id}/images/{image_id}/comments/{comment_id}')
async def edit_comment(request: Request, example_id: int, image_id: int, comment_id: int, comment: CommentInput):
    return save_comment(store(request), example_id, image_id, comment, comment_id)


@router.delete('/{example_id}/images/{image_id}/comments/{comment_id}', status_code=204)
async def delete_comment(request: Request, example_id: int, image_id: int, comment_id: int):
    examples = store(request)
    with examples.db.transaction():
        image_record(examples, example_id, image_id)
        if not examples.conn.execute('DELETE FROM chart_comments WHERE image_id=? AND id=?',
                                     (image_id, comment_id)).rowcount:
            raise HTTPException(404, 'Comment not found.')


@router.get('/library/collections')
async def list_collections(request: Request):
    rows = store(request).conn.execute('SELECT id,name FROM review_collections ORDER BY name')
    return {'collections': [dict(row) for row in rows]}


def collection_name(examples, data, collection_id=None):
    name = ' '.join(data.name.split())
    if not name:
        raise HTTPException(422, 'Enter a collection name.')
    with examples.db.transaction():
        row = examples.conn.execute('SELECT id FROM review_collections WHERE name=?', (name,)).fetchone()
        if row and row['id'] != collection_id:
            raise HTTPException(409, 'That collection name is already in use.')
        if collection_id is None:
            row = examples.conn.execute('INSERT INTO review_collections (name) VALUES (?) RETURNING id,name',
                                        (name,)).fetchone()
        else:
            row = examples.conn.execute('UPDATE review_collections SET name=? WHERE id=? RETURNING id,name',
                                        (name, collection_id)).fetchone()
            if not row:
                raise HTTPException(404, 'Collection not found.')
        return dict(row)


@router.post('/library/collections', status_code=201)
async def add_collection(request: Request, data: CollectionInput):
    require_type(request, 'application/json')
    return collection_name(store(request), data)


@router.patch('/library/collections/{collection_id}')
async def rename_collection(request: Request, collection_id: int, data: CollectionInput):
    return collection_name(store(request), data, collection_id)


@router.delete('/library/collections/{collection_id}', status_code=204)
async def delete_collection(request: Request, collection_id: int):
    examples = store(request)
    with examples.db.transaction():
        if not examples.conn.execute('DELETE FROM review_collections WHERE id=?', (collection_id,)).rowcount:
            raise HTTPException(404, 'Collection not found.')
        examples.conn.execute('DELETE FROM review_collection_examples WHERE collection_id=?', (collection_id,))


@router.patch('/library/tags')
async def update_library_tag(request: Request, data: TagEdit):
    examples = store(request)
    target = data.name.strip().casefold()
    if not target:
        raise HTTPException(422, 'Choose a tag.')
    with examples.db.transaction():
        rows = examples.conn.execute('SELECT id,tags FROM trade_examples').fetchall()
        for row in rows:
            tags = json.loads(row['tags'])
            if any(tag.casefold() == target for tag in tags):
                updated = clean_tags([data.replacement if tag.casefold() == target else tag for tag in tags])
                examples.conn.execute('UPDATE trade_examples SET tags=? WHERE id=?', (json.dumps(updated), row['id']))
    return {'examples': examples.list()}


@router.get('/library/search')
async def search_library(request: Request, q: str = Query('', max_length=200)):
    term = q.strip().lower()
    if not term:
        return {'pairs': [], 'examples': [], 'comments': []}
    examples = store(request)
    hits = examples.conn.execute("""SELECT id,symbol,name,chain,pair_address,tags,substr(notes,1,120) AS note
        FROM trade_examples WHERE instr(lower(COALESCE(symbol,'') || ' ' || COALESCE(name,'') || ' ' ||
        pair_address || ' ' || COALESCE(token_address,'') || ' ' || tags || ' ' || notes),?)>0
        ORDER BY id DESC LIMIT 20""", (term,))
    comments = examples.conn.execute("""SELECT e.id AS example_id, e.symbol, e.chain, e.pair_address,
        c.id, c.image_id, substr(c.text,1,160) AS text FROM chart_comments c
        JOIN trade_example_images i ON c.image_id=i.id JOIN trade_examples e ON i.example_id=e.id
        WHERE instr(lower(c.text),?)>0 ORDER BY c.id DESC LIMIT 20""", (term,))
    return {'pairs': examples.search(q.strip()), 'examples': [serialize_search(row) for row in hits],
            'comments': [dict(row) for row in comments]}


def serialize_search(row):
    item = dict(row)
    item['tags'] = json.loads(item['tags'])
    return item


@router.post('/library/export')
async def export_library(request: Request, selection: ExportSelection):
    require_type(request, 'application/json')
    archive = await run_in_threadpool(export_examples, store(request).path, list(dict.fromkeys(selection.ids)))

    def chunks():
        with archive:
            while chunk := archive.read(256 * 1024):
                yield chunk

    return StreamingResponse(chunks(), media_type='application/zip', headers={
        'Content-Disposition': 'attachment; filename="chainideas-examples.zip"', 'Cache-Control': 'private, no-store',
    })
