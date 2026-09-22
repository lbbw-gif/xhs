"""Schema upgrades are additive and backed up before touching an existing database."""
import sqlite3
from contextlib import closing
from datetime import datetime
from uuid import uuid4

VERSION = 2

def migrate(conn, path, version):
    if version and version < VERSION:
        directory = path.parent / 'backups'
        directory.mkdir(exist_ok=True)
        destination = directory / ('before-v%d-%s-%s.sqlite3' % (VERSION, datetime.now().strftime('%Y%m%d-%H%M%S'), uuid4().hex[:8]))
        with closing(sqlite3.connect(destination)) as target:
            conn.backup(target)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if version == 0:
            conn.execute('CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        if version < 2:
            statements = [
                'CREATE TABLE shops (id TEXT PRIMARY KEY, name TEXT NOT NULL)',
                'CREATE TABLE tracks (id TEXT PRIMARY KEY, shop_id TEXT NOT NULL REFERENCES shops(id), name TEXT NOT NULL, UNIQUE(shop_id,name))',
                'CREATE TABLE assets (id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL, source TEXT NOT NULL)',
                '''CREATE TABLE products (id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(id), external_id TEXT NOT NULL UNIQUE,
                   name TEXT NOT NULL, features TEXT NOT NULL, specs TEXT NOT NULL, images TEXT NOT NULL, updated TEXT NOT NULL)''',
                '''CREATE TABLE notes (id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(id), source_key TEXT NOT NULL,
                   external_id TEXT NOT NULL, UNIQUE(track_id,source_key))''',
                '''CREATE TABLE note_versions (id TEXT PRIMARY KEY, note_id TEXT NOT NULL REFERENCES notes(id), fingerprint TEXT NOT NULL,
                   title TEXT NOT NULL, body TEXT NOT NULL, topics TEXT NOT NULL, link TEXT NOT NULL, images TEXT NOT NULL,
                   warnings TEXT NOT NULL, source TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(note_id,fingerprint))''',
            ]
            for sql in statements: conn.execute(sql)
            conn.execute('INSERT INTO shops VALUES (?,?)', (uuid4().hex, '我的店铺'))
        conn.execute('PRAGMA application_id=1481134913')
        conn.execute('PRAGMA user_version=2')
