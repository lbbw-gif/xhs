"""Track-local topics, exact normalization and independent sampling."""
import random
import re
from uuid import uuid4

MARKER = re.compile(r'#([^#\r\n]+?)\[话题\]#')


def parse_topics(value):
    result = []
    def add(name):
        name = name.strip().removeprefix('#').removesuffix('#').strip()
        if name and name not in result:
            result.append(name)
    value = MARKER.sub(lambda m: ','+m[1]+',', value or '')
    for name in re.split(r'[,，;；\r\n]+', value): add(name)
    return result


def body_topics(body):
    return list(dict.fromkeys(m[1].strip() for m in MARKER.finditer(body or '') if m[1].strip()))


def clean_body(body):
    return MARKER.sub('', body).strip()


def install(c):
    c.execute('''CREATE TABLE topics (id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
        name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, manual INTEGER NOT NULL DEFAULT 0, UNIQUE(track_id,name))''')
    c.execute('''CREATE TABLE topic_sources (topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        version_id TEXT NOT NULL REFERENCES note_versions(id) ON DELETE CASCADE, PRIMARY KEY(topic_id,version_id))''')
    c.execute('''CREATE TABLE topic_preferences (track_id TEXT PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
        quantity INTEGER NOT NULL CHECK(quantity>0))''')
    c.execute('''CREATE TABLE draft_sources (draft_id TEXT NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
        version_id TEXT NOT NULL REFERENCES note_versions(id), PRIMARY KEY(draft_id,version_id))''')
    for (track,) in c.execute('SELECT id FROM tracks').fetchall(): sync(c, track)


def sync(c, track):
    c.execute('DELETE FROM topic_sources WHERE topic_id IN (SELECT id FROM topics WHERE track_id=?)', (track,))
    versions = c.execute('''SELECT v.id,v.topics,v.body FROM notes n JOIN note_versions v
        ON v.rowid=(SELECT max(rowid) FROM note_versions WHERE note_id=n.id) WHERE n.track_id=?''', (track,)).fetchall()
    for version, text, body in versions:
        for name in dict.fromkeys(parse_topics(text)+body_topics(body)):
            c.execute('INSERT OR IGNORE INTO topics(id,track_id,name) VALUES (?,?,?)', (uuid4().hex,track,name))
            key = c.execute('SELECT id FROM topics WHERE track_id=? AND name=?', (track,name)).fetchone()[0]
            c.execute('INSERT INTO topic_sources VALUES (?,?)', (key,version))


class Topics:
    def __init__(self, library): self.library = library; self.db = library.db

    def list(self, track):
        return self.library.query('''SELECT t.*, (SELECT count(*) FROM topic_sources s WHERE s.topic_id=t.id) AS source_count
            FROM topics t WHERE track_id=? ORDER BY name''', (track,))

    def add(self, track, text):
        names = parse_topics(text)
        if not names: raise ValueError('请输入话题名称。')
        def write(c):
            if not c.execute('SELECT 1 FROM tracks WHERE id=?', (track,)).fetchone(): raise ValueError('请先选择赛道。')
            for name in names:
                c.execute('''INSERT INTO topics(id,track_id,name,manual) VALUES (?,?,?,1)
                    ON CONFLICT(track_id,name) DO UPDATE SET manual=1''', (uuid4().hex,track,name))
        self.db.submit(write).result()

    def set_enabled(self, track, key, enabled):
        def write(c):
            if c.execute('UPDATE topics SET enabled=? WHERE id=? AND track_id=?', (int(enabled),key,track)).rowcount != 1:
                raise ValueError('话题不属于当前赛道。')
        self.db.submit(write).result()

    def sources(self, track, key):
        return self.library.query('''SELECT v.id,v.title,n.external_id FROM topic_sources s JOIN topics t ON t.id=s.topic_id
            JOIN note_versions v ON v.id=s.version_id JOIN notes n ON n.id=v.note_id WHERE t.id=? AND t.track_id=?''', (key,track))

    def quantity(self, track):
        rows = self.library.query('SELECT quantity FROM topic_preferences WHERE track_id=?', (track,))
        return rows[0]['quantity'] if rows else 5

    def save_quantity(self, track, number):
        if type(number) is not int or not 1 <= number <= 100: raise ValueError('话题数量须为 1 至 100。')
        self.library.require_track(track)
        self.db.submit(lambda c: c.execute('''INSERT INTO topic_preferences VALUES (?,?)
            ON CONFLICT(track_id) DO UPDATE SET quantity=excluded.quantity''', (track,number))).result()

    def sample(self, track, quantity=None, previous=()):
        quantity = self.quantity(track) if quantity is None else quantity
        if type(quantity) is not int or not 1 <= quantity <= 100: raise ValueError('话题数量须为 1 至 100。')
        pool = [t for t in self.list(track) if t['enabled'] and (t['manual'] or t['source_count'])]
        if not pool: raise ValueError('当前赛道没有可用话题，请先添加或导入。')
        chosen = random.sample(pool, min(quantity,len(pool)))
        old = set(previous)
        if {t['name'] for t in chosen} == old and len(chosen) < len(pool):
            alternatives = [t for t in pool if t['name'] not in old]
            if alternatives: chosen[-1] = random.choice(alternatives)
        return {'items': [dict(id=t['id'],name=t['name'],versions=[s['id'] for s in self.sources(track,t['id'])]) for t in chosen],
                'requested': quantity, 'available': len(pool)}

    @staticmethod
    def validate(c, track, sample):
        items = sample['items']
        if not items or len({t['id'] for t in items}) != len(items): raise ValueError('话题候选无效。')
        for item in items:
            row = c.execute('SELECT name,enabled,manual FROM topics WHERE id=? AND track_id=?', (item['id'],track)).fetchone()
            sources = {v[0] for v in c.execute('SELECT version_id FROM topic_sources WHERE topic_id=?', (item['id'],))}
            if not row or row[0] != item['name'] or not row[1] or (not row[2] and not sources) or sources != set(item['versions']):
                raise ValueError('话题库已变化，请重新随机。')
        return ', '.join(t['name'] for t in items)
