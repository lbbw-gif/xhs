"""Schema upgrades are additive and backed up before touching an existing database."""
import sqlite3
from contextlib import closing
from datetime import datetime
from uuid import uuid4

VERSION = 36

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
        if version < 3:
            for sql in [
                '''CREATE TABLE publication_baselines (id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES products(id),
                   count INTEGER CHECK(count>=0), as_of TEXT NOT NULL, source TEXT NOT NULL, created TEXT NOT NULL)''',
                '''CREATE TABLE production_plans (id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(id),
                   mode TEXT NOT NULL CHECK(mode IN ('spread','boost')), created TEXT NOT NULL)''',
                '''CREATE TABLE plan_items (id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES production_plans(id),
                   product_id TEXT NOT NULL REFERENCES products(id), target INTEGER, quantity INTEGER NOT NULL CHECK(quantity>0),
                   statistics TEXT NOT NULL, product_snapshot TEXT NOT NULL)''',
                '''CREATE TABLE drafts (id TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES plan_items(id),
                   product_id TEXT NOT NULL REFERENCES products(id), track_id TEXT NOT NULL REFERENCES tracks(id),
                   source_version_id TEXT REFERENCES note_versions(id), revision INTEGER NOT NULL,
                   created TEXT NOT NULL, updated TEXT NOT NULL)''',
                '''CREATE TABLE image_slots (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                   source_asset_id TEXT REFERENCES assets(id), position INTEGER NOT NULL, active INTEGER NOT NULL,
                   adopted_version_id TEXT REFERENCES image_versions(id))''',
                '''CREATE TABLE image_versions (id TEXT PRIMARY KEY, slot_id TEXT NOT NULL REFERENCES image_slots(id),
                   asset_id TEXT NOT NULL REFERENCES assets(id), created TEXT NOT NULL, origin TEXT NOT NULL)''',
                '''CREATE TABLE draft_revisions (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                   revision INTEGER NOT NULL, snapshot TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL,
                   UNIQUE(draft_id,revision))''',
                'CREATE INDEX drafts_track_product ON drafts(track_id,product_id)',
                'CREATE INDEX slots_draft ON image_slots(draft_id)',
                'CREATE INDEX versions_slot ON image_versions(slot_id)',
            ]:
                conn.execute(sql)
        if version < 19:
            conn.execute('''CREATE TABLE note_field_sampling (
                note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                field TEXT NOT NULL CHECK(field IN ('title','body')),
                enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                revision INTEGER NOT NULL CHECK(revision>0), PRIMARY KEY(note_id,field))''')
        if version < 4:
            conn.execute('''CREATE TABLE copy_drafts (draft_id TEXT PRIMARY KEY REFERENCES drafts(id),
                revision INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, topics TEXT NOT NULL,
                sources TEXT NOT NULL, updated TEXT NOT NULL)''')
            conn.execute('''CREATE TABLE copy_history (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                revision INTEGER NOT NULL, snapshot TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL,
                UNIQUE(draft_id,revision))''')
            conn.execute('''CREATE TABLE copy_jobs (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                input TEXT NOT NULL, result TEXT NOT NULL, state TEXT NOT NULL, error TEXT NOT NULL,
                created TEXT NOT NULL, updated TEXT NOT NULL)''')
            conn.execute('CREATE INDEX copy_jobs_draft ON copy_jobs(draft_id)')
            conn.execute('CREATE TABLE copy_preferences (track_id TEXT PRIMARY KEY REFERENCES tracks(id), value TEXT NOT NULL)')
            from .copywriting import seed_copy
            for (key,) in conn.execute('SELECT id FROM drafts').fetchall():
                seed_copy(conn, key)
        if version < 5:
            conn.execute('''CREATE TABLE image_jobs (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                slot_id TEXT NOT NULL REFERENCES image_slots(id), input_asset TEXT NOT NULL REFERENCES assets(id),
                input_version TEXT, output_version TEXT REFERENCES image_versions(id), state TEXT NOT NULL,
                message TEXT NOT NULL, parameters TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)''')
            conn.execute('CREATE INDEX image_jobs_slot ON image_jobs(slot_id)')
        if version < 6:
            conn.execute('''CREATE TABLE reviews (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                image_revision INTEGER NOT NULL, copy_revision INTEGER NOT NULL, snapshot TEXT NOT NULL,
                created TEXT NOT NULL, valid INTEGER NOT NULL CHECK(valid IN (0,1)))''')
            conn.execute('CREATE INDEX reviews_draft ON reviews(draft_id)')
            conn.execute('CREATE UNIQUE INDEX reviews_current ON reviews(draft_id) WHERE valid=1')
            for table, key in [('drafts', 'id'), ('copy_drafts', 'draft_id')]:
                conn.execute(f'''CREATE TRIGGER invalidate_review_{table} AFTER UPDATE ON {table}
                    WHEN NEW.revision != OLD.revision BEGIN
                    UPDATE reviews SET valid=0 WHERE draft_id=NEW.{key} AND valid=1; END''')
            conn.execute('''CREATE TRIGGER invalidate_review_product AFTER UPDATE ON products
                WHEN NEW.external_id != OLD.external_id OR NEW.name != OLD.name OR NEW.features != OLD.features
                  OR NEW.specs != OLD.specs OR NEW.images != OLD.images OR NEW.track_id != OLD.track_id
                BEGIN UPDATE reviews SET valid=0 WHERE valid=1 AND draft_id IN
                    (SELECT id FROM drafts WHERE product_id=NEW.id); END''')
        if version < 7:
            conn.execute("CREATE TABLE publication_queue (draft_id TEXT PRIMARY KEY REFERENCES drafts(id), created TEXT NOT NULL)")
            conn.execute("CREATE TABLE publication_records (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id), state TEXT NOT NULL CHECK(state IN ('succeeded','uncertain','failed')), evidence TEXT NOT NULL, created TEXT NOT NULL)")
            conn.execute('CREATE INDEX publications_draft ON publication_records(draft_id)')
        if version < 8:
            conn.execute('''CREATE TABLE browser_fill_attempts (
                id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                snapshot TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN
                ('running','filled','failed','interrupted','stale')), stage TEXT NOT NULL,
                message TEXT NOT NULL, evidence TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)''')
            conn.execute("CREATE UNIQUE INDEX browser_fill_single ON browser_fill_attempts(state) WHERE state='running'")
            conn.execute('CREATE INDEX browser_fill_draft ON browser_fill_attempts(draft_id)')
        if version < 9:
            from .operation_log import install
            install(conn)
        if version < 10:
            conn.execute('''CREATE TABLE track_browser_bindings (
                track_id TEXT PRIMARY KEY REFERENCES tracks(id),
                sequence INTEGER NOT NULL CHECK(sequence>0))''')
        if version < 11:
            conn.execute('ALTER TABLE track_browser_bindings RENAME TO track_browser_bindings_old')
            conn.execute('''CREATE TABLE track_browser_bindings (
                track_id TEXT NOT NULL REFERENCES tracks(id),
                sequence INTEGER NOT NULL CHECK(sequence>0), PRIMARY KEY(track_id,sequence))''')
            conn.execute('INSERT INTO track_browser_bindings SELECT * FROM track_browser_bindings_old')
            conn.execute('DROP TABLE track_browser_bindings_old')
        if version < 12:
            from .topics import install
            install(conn)
        if version < 13:
            from .topics import install_aliases
            install_aliases(conn)
        if version < 14:
            from .skill_jobs import install
            install(conn)
        if version < 15:
            conn.execute('''CREATE TABLE IF NOT EXISTS content_confirmations (draft_id TEXT PRIMARY KEY REFERENCES drafts(id) ON DELETE CASCADE, copy_revision INTEGER, image_revision INTEGER)''')
        if version < 16 and 'maximum' not in {r[1] for r in conn.execute('PRAGMA table_info(topic_preferences)')}:
            conn.execute('ALTER TABLE topic_preferences ADD COLUMN maximum INTEGER')
            conn.execute('UPDATE topic_preferences SET maximum=quantity')
        if version < 17:
            statements = [
                """CREATE TABLE publication_plans (
                    id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(id),
                    state TEXT NOT NULL CHECK(state IN ('ready','running','paused','completed','cancelled')),
                    revision INTEGER NOT NULL CHECK(revision>0), started INTEGER NOT NULL CHECK(started IN (0,1)),
                    simulation INTEGER NOT NULL CHECK(simulation IN (0,1)),
                    gap_min INTEGER NOT NULL CHECK(gap_min>=0), gap_max INTEGER NOT NULL CHECK(gap_max>=gap_min AND gap_max<=1440),
                    cursor INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, updated TEXT NOT NULL)""",
                "CREATE UNIQUE INDEX publication_plan_current ON publication_plans(track_id) WHERE state NOT IN ('completed','cancelled')",
                """CREATE TABLE publication_plan_windows (
                    plan_id TEXT NOT NULL REFERENCES publication_plans(id), sequence INTEGER NOT NULL CHECK(sequence>0),
                    position INTEGER NOT NULL CHECK(position>=0), quantity INTEGER NOT NULL CHECK(quantity>=0),
                    profile_id TEXT NOT NULL DEFAULT '', held_reason TEXT NOT NULL DEFAULT '',
                    next_due TEXT NOT NULL DEFAULT '', drawn_gap INTEGER,
                    PRIMARY KEY(plan_id,sequence), UNIQUE(plan_id,position))""",
                """CREATE TABLE publication_plan_items (
                    id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES publication_plans(id),
                    draft_id TEXT NOT NULL REFERENCES drafts(id), sequence INTEGER NOT NULL,
                    position INTEGER NOT NULL CHECK(position>=0), snapshot TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','failed','uncertain','stale','cancelled')),
                    attempt_id TEXT UNIQUE REFERENCES browser_fill_attempts(id), message TEXT NOT NULL DEFAULT '',
                    UNIQUE(plan_id,draft_id), UNIQUE(id,draft_id),
                    FOREIGN KEY(plan_id,sequence) REFERENCES publication_plan_windows(plan_id,sequence))""",
                """CREATE TABLE publication_reservations (
                    draft_id TEXT PRIMARY KEY REFERENCES drafts(id), item_id TEXT NOT NULL UNIQUE,
                    FOREIGN KEY(item_id,draft_id) REFERENCES publication_plan_items(id,draft_id))""",
                """CREATE TABLE publication_draft_targets (
                    draft_id TEXT PRIMARY KEY REFERENCES drafts(id), sequence INTEGER NOT NULL CHECK(sequence>0),
                    profile_id TEXT NOT NULL, simulation INTEGER NOT NULL CHECK(simulation IN (0,1)), created TEXT NOT NULL)""",
                """CREATE TABLE publication_item_images (
                    item_id TEXT NOT NULL REFERENCES publication_plan_items(id),
                    version_id TEXT NOT NULL REFERENCES image_versions(id), asset_id TEXT NOT NULL REFERENCES assets(id),
                    PRIMARY KEY(item_id,version_id))""",
                """CREATE TABLE publication_execution_owner (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), plan_id TEXT NOT NULL UNIQUE REFERENCES publication_plans(id))""",
            ]
            for sql in statements:
                conn.execute(sql.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ').replace('CREATE UNIQUE INDEX ', 'CREATE UNIQUE INDEX IF NOT EXISTS '))
        if version < 18:
            import json
            for product_id, raw in conn.execute('SELECT product_id,value FROM skill_preferences').fetchall():
                prefs = json.loads(raw)
                product = conn.execute('SELECT images,specs FROM products WHERE id=?',(product_id,)).fetchone()
                if not product: continue
                images = json.loads(product[0]); seen = set(); merged = []
                for asset in images + prefs.get('product_assets', []):
                    digest = conn.execute('SELECT sha256 FROM assets WHERE id=?',(asset,)).fetchone()
                    identity = digest[0] if digest else asset
                    if identity not in seen: merged.append(asset); seen.add(identity)
                conn.execute('UPDATE products SET images=?,specs=? WHERE id=?',
                    (json.dumps(merged),product[1] or prefs.get('product_size',''),product_id))
                prefs.pop('product_assets',None);prefs.pop('product_paths',None);prefs.pop('product_size',None)
                conn.execute('UPDATE skill_preferences SET value=? WHERE product_id=?',(json.dumps(prefs,ensure_ascii=False),product_id))
        if version < 20:
            from .provenance import install
            install(conn)
        if version < 21:
            from .content_audits import install as install_audits
            from .codex_jobs import install as install_codex
            install_audits(conn)
            install_codex(conn)
        if version < 22:
            from .qianfan import install
            install(conn)
            conn.execute('DELETE FROM publication_baselines')
        if version < 23:
            from .qianfan import install_dispatch_days
            install_dispatch_days(conn)
        if version < 24:
            from .qianfan_products import install
            install(conn)
        if version < 25:
            from .qianfan_products import install_receipts
            install_receipts(conn)
        if version < 26:
            from .qianfan_ads import install as install_qianfan_ads
            install_qianfan_ads(conn)
        if version < 28:
            from .qianfan_ads import install_append_support
            install_append_support(conn)
        if version < 29:
            from .peer_collection import install as install_peer_collection
            install_peer_collection(conn)
        if version < 30:
            from .peer_collection import install_thumbnails
            install_thumbnails(conn)
        if version < 31:
            from .peer_collection import install_export_status
            install_export_status(conn)
        if version < 32:
            conn.execute('''CREATE TABLE IF NOT EXISTS excluded_notes (
                track_id TEXT NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
                source_key TEXT NOT NULL,
                external_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT 'import_skipped',
                excluded_at TEXT NOT NULL,
                PRIMARY KEY(track_id, source_key)
            )''')
        if version < 33:
            from .qianfan_featured import install as install_qianfan_featured
            install_qianfan_featured(conn)
        if version < 34:
            from .qianfan import install_blue_links
            install_blue_links(conn)
        if version < 36:
            from .qianfan import install_ordinary_candidates
            install_ordinary_candidates(conn)
            # Older runs either lacked both-list verification or discarded unmatched ordinary notes.
            conn.execute("UPDATE qianfan_runs SET state='goods_only' WHERE state='complete'")
        conn.execute('PRAGMA application_id=1481134913')
        conn.execute(f'PRAGMA user_version={VERSION}')
