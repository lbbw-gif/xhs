"""Local ledger and reconciliation for Qianfan merchandise notes."""
from datetime import date, datetime, timedelta, timezone
import json
import re
import unicodedata
from uuid import uuid4

from .library import encode, now, rows

START = date(2026, 11, 13)
BEIJING = timezone(timedelta(hours=8))
NOTE_ID = re.compile(r'[0-9a-f]{24}')


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_notes (
        id TEXT PRIMARY KEY, account_id TEXT NOT NULL, account_name TEXT NOT NULL,
        title TEXT NOT NULL, published_at TEXT NOT NULL, draft_id TEXT UNIQUE
        REFERENCES drafts(id) ON DELETE SET NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_products (
        note_id TEXT REFERENCES qianfan_notes(id) ON DELETE CASCADE,
        product_id TEXT NOT NULL, PRIMARY KEY(note_id, product_id))''')
    c.execute('CREATE INDEX IF NOT EXISTS qianfan_product ON qianfan_products(product_id)')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_runs (
        id INTEGER PRIMARY KEY, target TEXT NOT NULL, actual TEXT NOT NULL,
        collected TEXT NOT NULL, state TEXT NOT NULL, count INTEGER NOT NULL, reason TEXT NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS qianfan_run_day ON qianfan_runs(target, state)')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_dispatch (
        draft_id TEXT REFERENCES drafts(id) ON DELETE CASCADE, version TEXT NOT NULL,
        account_id TEXT NOT NULL, product_id TEXT NOT NULL, title TEXT NOT NULL,
        sent_at TEXT NOT NULL, snapshot TEXT NOT NULL,
        PRIMARY KEY(draft_id, version, account_id))''')


def day(value):
    parsed = datetime.fromisoformat(value)
    return (parsed.astimezone(BEIJING) if parsed.tzinfo else parsed).date()


def title_key(title):
    return ' '.join(unicodedata.normalize('NFC', title).split())


def yesterday():
    return datetime.now(BEIJING).date() - timedelta(days=1)


def missing(c, end=None):
    end = end or yesterday()
    covered = {date.fromisoformat(row[0]) for row in c.execute(
        "SELECT DISTINCT target FROM qianfan_runs WHERE state='complete'")}
    return [START + timedelta(days=i) for i in range((end - START).days + 1)
            if START + timedelta(days=i) not in covered]


def statistics(c, product_id):
    count = c.execute('SELECT COUNT(*) FROM qianfan_products WHERE product_id=?', (product_id,)).fetchone()[0]
    through = c.execute("SELECT MAX(target) FROM qianfan_runs WHERE state='complete'").fetchone()[0]
    return count, through, bool(through) and not missing(c)


def note_identity(value):
    value = value.strip()
    match = re.fullmatch(r'https://(?:www\.)?xiaohongshu\.com/(?:explore|discovery/item)/([0-9a-f]{24})(?:[?#][^\s]*)?', value)
    return match[1] if match else value if NOTE_ID.fullmatch(value) else ''


def associate(c, note, draft, snapshot):
    if note['draft_id'] or c.execute('SELECT 1 FROM qianfan_notes WHERE draft_id=?', (draft,)).fetchone():
        raise ValueError('笔记或成稿已有回执。')
    if c.execute('SELECT 1 FROM publication_reservations WHERE draft_id=?', (draft,)).fetchone() or c.execute(
            "SELECT 1 FROM browser_fill_attempts WHERE draft_id=? AND state='running'", (draft,)).fetchone():
        raise ValueError('成稿正在发布或被发布计划占用。')
    for record in rows(c, "SELECT * FROM publication_records WHERE state IN ('succeeded','uncertain')"):
        identity = json.loads(record['evidence']).get('note_id')
        if record['draft_id'] == draft or identity == note['id']:
            raise ValueError('已有发布回执，请先到发布记录核实。')
    evidence = dict(source='千帆', note_id=note['id'], published_at=note['published_at'],
                    account_id=note['account_id'], account_name=note['account_name'],
                    snapshot=snapshot, message='千帆商品笔记已确认')
    c.execute('UPDATE qianfan_notes SET draft_id=? WHERE id=?', (draft, note['id']))
    c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
              (uuid4().hex, draft, 'succeeded', encode(evidence), now()))
    c.execute('DELETE FROM publication_queue WHERE draft_id=?', (draft,))


def reconcile(c):
    matches = {}
    owners = {}
    for note in rows(c, 'SELECT * FROM qianfan_notes WHERE draft_id IS NULL'):
        dispatches = rows(c, '''SELECT d.* FROM qianfan_dispatch d JOIN qianfan_products p
            ON p.product_id=d.product_id WHERE p.note_id=? AND d.account_id=?''',
                          (note['id'], note['account_id']))
        for dispatch in dispatches:
            if day(dispatch['sent_at']) != day(note['published_at']) or not title_key(dispatch['title']):
                continue
            if title_key(dispatch['title']) != title_key(note['title']):
                continue
            draft = dispatch['draft_id']
            matches.setdefault(note['id'], (note, {}))[1].setdefault(draft, {})[dispatch['version']] = dispatch
            owners.setdefault(draft, set()).add(note['id'])
    for note, choices in matches.values():
        if len(choices) != 1:
            continue
        draft, versions = next(iter(choices.items()))
        if len(owners[draft]) != 1 or len(versions) != 1:
            continue
        try:
            associate(c, note, draft, json.loads(next(iter(versions.values()))['snapshot']))
        except ValueError:
            continue


class Qianfan:
    def __init__(self, library):
        self.library = library
        self.db = library.db

    def ingest(self, target, actual, entries, *, verified=False, reason=''):
        target_date = date.fromisoformat(target)
        if not START <= target_date <= yesterday():
            raise ValueError('目标日期超出采集范围。')
        complete = verified and target == actual and not reason
        checked = {}
        if complete:
            for entry in entries:
                note_id = entry['id']
                products = set(entry['products'])
                if not NOTE_ID.fullmatch(note_id) or not str(entry['account_id']).isdigit() or not products or any(
                        not NOTE_ID.fullmatch(product) for product in products):
                    raise ValueError('千帆结果缺少有效的笔记、账号或商品 ID。')
                if day(entry['published_at']) != target_date:
                    continue
                fields = (str(entry['account_id']), entry['account_name'], entry['title'], entry['published_at'])
                previous = checked.setdefault(note_id, (fields, set()))
                if previous[0] != fields:
                    raise ValueError('同批笔记信息冲突。')
                previous[1].update(products)

        def save(c):
            c.execute('BEGIN IMMEDIATE')
            for note_id, (fields, products) in checked.items():
                previous = c.execute('SELECT account_id FROM qianfan_notes WHERE id=?', (note_id,)).fetchone()
                if previous and previous[0] != fields[0]:
                    raise ValueError('笔记所属账号与已有台账冲突。')
                c.execute('''INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at)
                    VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET account_name=excluded.account_name,
                    title=excluded.title,published_at=excluded.published_at''', (note_id, *fields))
                c.executemany('INSERT OR IGNORE INTO qianfan_products VALUES (?,?)',
                              [(note_id, product) for product in products])
            c.execute('INSERT INTO qianfan_runs(target,actual,collected,state,count,reason) VALUES (?,?,?,?,?,?)',
                      (target, actual, now(), 'complete' if complete else 'pending', len(checked),
                       '' if complete else reason or '统计日期或分页未核验'))
            if complete:
                reconcile(c)
            return len(checked)

        return self.db.submit(save).result()

    def manual(self, value, draft):
        note_id = note_identity(value)

        def save(c):
            from .review import Review
            c.execute('BEGIN IMMEDIATE')
            notes = rows(c, 'SELECT * FROM qianfan_notes WHERE id=?', (note_id,))
            task = c.execute('SELECT track_id FROM drafts WHERE id=?', (draft,)).fetchone()
            if not notes or not task:
                raise ValueError('台账笔记或本地成稿不存在。')
            snapshot = Review._snapshot(c, task[0], draft)
            product = snapshot['product'].get('external_id')
            if not product or not c.execute('SELECT 1 FROM qianfan_products WHERE note_id=? AND product_id=?',
                                            (note_id, product)).fetchone():
                raise ValueError('本地成稿商品与千帆笔记不一致。')
            associate(c, notes[0], draft, snapshot)

        self.db.submit(save).result()
