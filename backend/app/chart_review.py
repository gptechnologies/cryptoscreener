"""Storage for screenshot review and export. Original image bytes remain immutable."""
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryFile
from zipfile import ZIP_STORED, ZipFile

from fastapi import HTTPException
from PIL import Image

REVIEW_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS chart_comments (
        id INTEGER PRIMARY KEY AUTOINCREMENT, image_id INTEGER NOT NULL, x REAL NOT NULL,
        y REAL NOT NULL, text TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
    )""",
    'CREATE INDEX IF NOT EXISTS chart_comments_image ON chart_comments(image_id, id)',
    """CREATE TABLE IF NOT EXISTS review_collections (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE
    )""",
    """CREATE TABLE IF NOT EXISTS review_collection_examples (
        collection_id INTEGER NOT NULL, example_id INTEGER NOT NULL, PRIMARY KEY(collection_id, example_id)
    )""",
    'CREATE INDEX IF NOT EXISTS review_collections_by_example ON review_collection_examples(example_id)',
)
REVIEW_COLUMNS = {
    'trade_examples': {'favorite': 'INTEGER NOT NULL DEFAULT 0', 'reviewed_at': 'INTEGER'},
    'trade_example_images': {'position': 'INTEGER'},
}
COMMENT_FIELDS = 'id, image_id, x, y, text, created_at, updated_at'
EXTENSIONS = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp'}


def backup_before_review_migration(path):
    path = Path(path)
    if not path.is_file() or not path.stat().st_size:
        return
    backup = path.with_name(path.name + '.pre-chart-review.bak')
    if backup.exists():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as source:
        if not source.execute("SELECT 1 FROM sqlite_master WHERE name='trade_examples'").fetchone():
            return
        if source.execute("SELECT 1 FROM sqlite_master WHERE name='chart_comments'").fetchone():
            return
        pending = backup.with_suffix('.tmp')
        secure_fd = os.open(pending, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(secure_fd)
        with closing(sqlite3.connect(pending)) as destination:
            source.backup(destination)
        pending.replace(backup)


def migrate_review(db):
    with db.transaction():
        for table, columns in REVIEW_COLUMNS.items():
            existing = {row['name'] for row in db.conn.execute(f'PRAGMA table_info({table})')}
            for name, definition in columns.items():
                if name not in existing:
                    db.conn.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
        for statement in REVIEW_SCHEMA:
            db.conn.execute(statement)


def thumbnail(content):
    with Image.open(BytesIO(content)) as image:
        image.thumbnail((440, 280), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format='WEBP', quality=82)
        return output.getvalue()


def export_examples(path, ids):
    archive_file = TemporaryFile()
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN')
            marks = ','.join('?' for _ in ids)
            rows = conn.execute(f'SELECT * FROM trade_examples WHERE id IN ({marks}) ORDER BY id', ids).fetchall()
            if len(rows) != len(ids):
                raise HTTPException(404, 'A selected example was removed. Refresh the library and try again.')
            size = conn.execute(f'SELECT COALESCE(SUM(bytes), 0) FROM trade_example_images WHERE example_id IN ({marks})', ids).fetchone()[0]
            if size > 256 * 1024 * 1024:
                raise HTTPException(413, 'Export up to 256 MB at a time. Select fewer examples.')
            manifest = []
            with ZipFile(archive_file, 'w', compression=ZIP_STORED) as archive:
                for row in rows:
                    example = dict(row)
                    example['tags'] = json.loads(example['tags'])
                    example['collections'] = [collection[0] for collection in conn.execute("""
                        SELECT c.name FROM review_collections c JOIN review_collection_examples a
                        ON c.id=a.collection_id WHERE a.example_id=? ORDER BY c.name""", (row['id'],))]
                    example['images'] = []
                    for image in conn.execute("""SELECT id, content_type, width, height, caption, added_at, content
                            FROM trade_example_images WHERE example_id=? ORDER BY COALESCE(position, id), id""", (row['id'],)):
                        metadata = dict(image)
                        filename = f"example-{row['id']}/chart-{image['id']}.{EXTENSIONS[image['content_type']]}"
                        archive.writestr(filename, metadata.pop('content'))
                        metadata['file'] = filename
                        metadata['comments'] = [dict(comment) for comment in conn.execute(
                            f'SELECT {COMMENT_FIELDS} FROM chart_comments WHERE image_id=? ORDER BY id', (image['id'],))]
                        example['images'].append(metadata)
                    manifest.append(example)
                archive.writestr('manifest.json', json.dumps({'version': 1, 'examples': manifest}, indent=2))
        archive_file.seek(0)
        return archive_file
    except BaseException:
        archive_file.close()
        raise
