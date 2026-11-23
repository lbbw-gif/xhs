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
DISPATCH_LOOKBACK = timedelta(days=2)
LATE_CONFIRMATION = timedelta(minutes=15)


def misread_note_id(note_id, account_id, account_name):
    """Identify the old parser's `笔记ID：<note_id>` misread."""
    prefix = re.match(r'[0-9]+', note_id)
    return account_name == '笔记' and prefix is not None and str(account_id) == prefix[0]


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


def beijing_time(value):
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(BEIJING) if parsed.tzinfo else parsed.replace(tzinfo=BEIJING)


def install_dispatch_days(c):
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_dispatch_days (
        draft_id TEXT NOT NULL, version TEXT NOT NULL, account_id TEXT NOT NULL,
        sent_day TEXT NOT NULL, sent_at TEXT NOT NULL,
        PRIMARY KEY(draft_id, version, account_id, sent_day),
        FOREIGN KEY(draft_id, version, account_id)
            REFERENCES qianfan_dispatch(draft_id, version, account_id) ON DELETE CASCADE)''')


def record_dispatch(c, draft, version, author, product, title, sent_at, snapshot):
    c.execute('INSERT OR IGNORE INTO qianfan_dispatch VALUES (?,?,?,?,?,?,?)',
              (draft, version, author, product, title, sent_at, snapshot))
    sent = beijing_time(sent_at)
    c.execute('''INSERT INTO qianfan_dispatch_days VALUES (?,?,?,?,?)
        ON CONFLICT(draft_id, version, account_id, sent_day) DO UPDATE SET sent_at=excluded.sent_at
        WHERE excluded.sent_at < qianfan_dispatch_days.sent_at''',
        (draft, version, author, sent.date().isoformat(), sent.isoformat(timespec='microseconds')))


def day(value):
    return beijing_time(value).date()


def title_key(title):
    return ' '.join(unicodedata.normalize('NFC', title).split())


def dispatch_window(published):
    start = published.replace(hour=0, minute=0, second=0, microsecond=0) - DISPATCH_LOOKBACK
    return start, published + LATE_CONFIRMATION


def dispatch_in_window(dispatch, published):
    start, end = dispatch_window(published)
    sent = beijing_time(dispatch['sent_at'])
    cutoff = end if dispatch.get('pickup_confirmation') else published
    return start <= sent <= cutoff


def collected_accounts(c):
    accounts = {}
    for note_id, account_id, name in c.execute('SELECT id,account_id,account_name FROM qianfan_notes'):
        name = name.strip()
        if not name or misread_note_id(note_id, account_id, name):
            continue
        identities = accounts.setdefault(name, set())
        if account_id:
            identities.add(account_id)
    return accounts


def nickname_key(name):
    return 'nickname:' + name


def late_pickup_dispatches(c, deliveries, accounts, published, cutoff):
    from .mobile_distribution import ACCOUNTS, LIVE_FORMATS, get_meta, package_version

    phones = {}
    for phone in get_meta(c, ACCOUNTS, []):
        name = phone.get('platform_name')
        platform_id = phone.get('platform_id')
        if platform_id:
            phones.setdefault(platform_id, set()).add(phone['id'])
        if name and len(known := accounts.get(name, set())) <= 1:
            if not platform_id or not known or known == {platform_id}:
                phones.setdefault(nickname_key(name), set()).add(phone['id'])
                for identity in known:
                    phones.setdefault(identity, set()).add(phone['id'])

    by_delivery = {}
    for dispatch in deliveries:
        key = (dispatch['draft_id'], dispatch['version'], dispatch['account_id'])
        by_delivery.setdefault(key, []).append(dispatch)
    for (_, version, author), entries in by_delivery.items():
        recorded = {beijing_time(entry['sent_at']) for entry in entries}
        phone_ids = phones.get(author, ())
        for profile in LIVE_FORMATS:
            key = 'mobile_pickup_dispatch:' + package_version(version, profile)
            receipts = get_meta(c, key, {})
            times = set()
            for phone_id, receipt in receipts.items():
                if receipt.get('state') != 'written' or not receipt.get('time'):
                    continue
                times.update(receipt.get('qianfan_confirmations', {}).get(author, {}).values())
                if len(phone_ids) == 1 and phone_id in phone_ids:
                    # Legacy receipts must corroborate the ledger's timestamp for this author.
                    legacy_times = {receipt['time'], receipt.get('first_time', receipt['time']),
                                    *receipt.get('times_by_day', {}).values()}
                    times.update(sent for sent in legacy_times if beijing_time(sent) in recorded)
            for sent_at in sorted(times, key=beijing_time):
                if published < beijing_time(sent_at) <= cutoff:
                    yield dict(entries[0], sent_at=sent_at, pickup_confirmation=True)


def matching_dispatches(c, note, accounts):
    name = note['account_name'].strip()
    known = accounts.get(name, set())
    keys = set()
    if note['account_id']:
        keys.add(note['account_id'])
    elif len(known) == 1:
        keys.update(known)
    if name and len(known) <= 1:
        keys.add(nickname_key(name))
    published = beijing_time(note['published_at'])
    start, end = dispatch_window(published)
    deliveries = [d for d in rows(c, '''WITH deliveries AS (
        SELECT d.* FROM qianfan_dispatch d JOIN qianfan_products p
        ON p.product_id=d.product_id WHERE p.note_id=?
    )
    SELECT * FROM deliveries
    UNION ALL
    SELECT d.draft_id,d.version,d.account_id,d.product_id,d.title,dd.sent_at,d.snapshot
    FROM deliveries d JOIN qianfan_dispatch_days dd USING (draft_id,version,account_id)
    WHERE dd.sent_day BETWEEN ? AND ? ORDER BY sent_at DESC''',
                              (note['id'], start.date().isoformat(), end.date().isoformat()))
        if d['account_id'] in keys]
    deliveries.extend(late_pickup_dispatches(c, deliveries.copy(), accounts, published, end))
    return deliveries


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
    accounts = collected_accounts(c)
    linked = {draft for (draft,) in c.execute('SELECT draft_id FROM qianfan_notes WHERE draft_id IS NOT NULL')}
    for note in rows(c, 'SELECT * FROM qianfan_notes WHERE draft_id IS NULL'):
        if misread_note_id(note['id'], note['account_id'], note['account_name']):
            continue
        title = title_key(note['title'])
        published = beijing_time(note['published_at'])
        dispatches = matching_dispatches(c, note, accounts)
        for dispatch in dispatches:
            draft = dispatch['draft_id']
            if (draft in linked or not title or title_key(dispatch['title']) != title
                    or not dispatch_in_window(dispatch, published)):
                continue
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
                account_id = str(entry.get('account_id') or '')
                account_name = entry['account_name'].strip()
                if (not NOTE_ID.fullmatch(note_id) or not account_name or (account_id and not account_id.isdigit())
                        or misread_note_id(note_id, account_id, account_name) or not products or any(
                        not NOTE_ID.fullmatch(product) for product in products)):
                    raise ValueError('千帆结果缺少有效的笔记、账号或商品 ID。')
                if day(entry['published_at']) != target_date:
                    continue
                fields = (account_id, account_name, entry['title'], entry['published_at'])
                previous = checked.setdefault(note_id, (fields, set()))
                if previous[0] != fields:
                    raise ValueError('同批笔记信息冲突。')
                previous[1].update(products)

        def save(c):
            c.execute('BEGIN IMMEDIATE')
            for note_id, (fields, products) in checked.items():
                previous = c.execute('''SELECT account_id,account_name,published_at,draft_id
                    FROM qianfan_notes WHERE id=?''', (note_id,)).fetchone()
                account_id = fields[0]
                if previous and previous[0]:
                    mistaken = misread_note_id(note_id, previous[0], previous[1])
                    if mistaken and previous[3]:
                        # The manual association and its publication evidence take precedence.
                        continue
                    if mistaken and previous[2] != fields[3]:
                        raise ValueError('旧账号记录与本次核验的信息不一致。')
                    if not mistaken and account_id and previous[0] != account_id:
                        raise ValueError('笔记所属账号与已有台账冲突。')
                    if not mistaken:
                        account_id = previous[0]
                c.execute('''INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at)
                    VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET account_id=excluded.account_id,account_name=excluded.account_name,
                    title=excluded.title,published_at=excluded.published_at''', (note_id, account_id, *fields[1:]))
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
