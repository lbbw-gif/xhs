"""Durable run history for additive Qianfan featured notes."""
import json
from uuid import uuid4

from .library import now


def install(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS qianfan_featured_runs (
        id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
        state TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
        products INTEGER NOT NULL DEFAULT 0, local_notes TEXT NOT NULL
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS qianfan_featured_products (
        run_id TEXT NOT NULL REFERENCES qianfan_featured_runs(id) ON DELETE CASCADE,
        product_id TEXT NOT NULL, phase TEXT NOT NULL, title TEXT NOT NULL,
        status TEXT NOT NULL, before_count INTEGER NOT NULL,
        added_count INTEGER NOT NULL, reason TEXT NOT NULL,
        intent TEXT NOT NULL, local_notes TEXT NOT NULL,
        PRIMARY KEY (run_id, product_id, phase)
    )''')
    conn.execute('''CREATE INDEX IF NOT EXISTS qianfan_featured_product_history
        ON qianfan_featured_products(product_id, run_id)''')


class FeaturedLedger:
    def __init__(self, library):
        self.library = library

    def start(self):
        run_id = uuid4().hex

        def create(conn):
            local = {}
            for product_id, note_id in conn.execute('''
                SELECT p.product_id, p.note_id FROM qianfan_products p
                JOIN qianfan_notes n ON n.id = p.note_id
                WHERE NOT EXISTS(SELECT 1 FROM qianfan_blue_links b WHERE b.note_id=n.id)
                ORDER BY p.product_id, p.note_id
            '''):
                local.setdefault(product_id, []).append(note_id)
            priority = []
            recovery = {}
            latest = conn.execute('''
                WITH ranked AS (
                    SELECT p.*, ROW_NUMBER() OVER (
                      PARTITION BY p.product_id ORDER BY r.started_at DESC, r.rowid DESC,
                        CASE p.phase WHEN 'outcome' THEN 0 ELSE 1 END
                    ) AS newest
                    FROM qianfan_featured_products p JOIN qianfan_featured_runs r ON r.id=p.run_id
                )
                SELECT product_id, status, intent, local_notes FROM ranked WHERE newest=1
            ''').fetchall()
            seen = {product_id for product_id, *_ in latest}
            for product_id, status, intent, previous in latest:
                if status in ('pending', 'review', 'partial') or set(local.get(product_id, ())) - set(json.loads(previous)):
                    priority.append(product_id)
                pending = json.loads(intent)
                if status in ('pending', 'review') and pending.get('wanted'):
                    recovery[product_id] = pending
            priority.extend(product_id for product_id in local if product_id not in seen)
            conn.execute('INSERT INTO qianfan_featured_runs(id, started_at, state, local_notes) VALUES (?,?,?,?)',
                         (run_id, now(), 'running', json.dumps(local, ensure_ascii=False)))
            return {'id': run_id, 'priority': priority, 'known': sorted(seen), 'recovery': recovery}

        return self.library.db.submit(create).result()

    def record(self, run_id, phase, event):
        def save(conn):
            row = conn.execute('SELECT local_notes FROM qianfan_featured_runs WHERE id=?', (run_id,)).fetchone()
            if row is None:
                raise ValueError('精选笔记任务不属于此资料目录。')
            if phase == 'finish':
                conn.execute('''UPDATE qianfan_featured_runs
                    SET state=?, message=?, products=?, finished_at=? WHERE id=?''',
                    (event['status'], event.get('reason', ''), event.get('products', 0), now(), run_id))
                return
            product_id = event['product_id']
            local = json.loads(row[0]).get(product_id, [])
            conn.execute('''INSERT OR IGNORE INTO qianfan_featured_products
                (run_id, product_id, phase, title, status, before_count, added_count, reason, intent, local_notes)
                VALUES(?,?,?,?,?,?,?,?,?,?)''', (
                run_id, product_id, phase, event.get('title', ''), event['status'],
                event.get('before_count', 0), event.get('added_count', 0), event.get('reason', ''),
                json.dumps(event.get('intent', {}), ensure_ascii=False), json.dumps(local),
            ))

        self.library.db.submit(save).result()

    def run(self, run_id):
        data = self.library.query('SELECT * FROM qianfan_featured_runs WHERE id=?', (run_id,))
        return data[0] if data else None

    def latest(self):
        items = self.library.query('SELECT id FROM qianfan_featured_runs ORDER BY rowid DESC LIMIT 1')
        return items[0]['id'] if items else None

    def unfinished(self):
        return self.library.query("SELECT id FROM qianfan_featured_runs WHERE state='running' ORDER BY rowid")

    def products(self, run_id):
        return self.library.query('''
            SELECT p.* FROM qianfan_featured_products p
            WHERE p.run_id=? AND (p.phase='outcome' OR NOT EXISTS (
                SELECT 1 FROM qianfan_featured_products o
                WHERE o.run_id=p.run_id AND o.product_id=p.product_id AND o.phase='outcome'
            )) ORDER BY p.rowid
        ''', (run_id,))
