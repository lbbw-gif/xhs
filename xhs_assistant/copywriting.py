"""Text revisions, immutable request inputs and explicit adoption of AI candidates."""
import json
import random
from uuid import uuid4

from .library import encode, now, rows

FIELDS = ('title', 'body', 'topics')
LABELS = {'title': '标题', 'body': '正文', 'topics': '话题'}
DEFAULT_PROMPT = '只修改与目标商品不同的特征，其余措辞、标点、表情和场景尽量保留。不得补造未提供的材质、尺寸、价格、功效等事实。'


def seed_copy(c, key):
    if c.execute('SELECT 1 FROM copy_drafts WHERE draft_id=?', (key,)).fetchone(): return
    source = rows(c, '''SELECT v.* FROM drafts d JOIN note_versions v ON v.id=d.source_version_id WHERE d.id=?''', (key,))
    source = source[0] if source else {}
    c.execute('INSERT INTO copy_drafts VALUES (?,?,?,?,?,?,?)',
              (key, 1, source.get('title', ''), source.get('body', ''), source.get('topics', ''),
               encode({f: source.get('id') for f in FIELDS}), now()))
    snapshot(c, key, '初始参考文案')


def snapshot(c, key, reason):
    row = rows(c, 'SELECT * FROM copy_drafts WHERE draft_id=?', (key,))[0]
    c.execute('INSERT INTO copy_history VALUES (?,?,?,?,?,?)',
              (uuid4().hex, key, row['revision'], encode(row), reason, now()))


class Copywriting:
    def __init__(self, library):
        self.library = library
        self.db = library.db

    @staticmethod
    def require(c, track, key):
        if not c.execute('SELECT 1 FROM drafts WHERE id=? AND track_id=?', (key, track)).fetchone():
            raise ValueError('文案任务不属于当前赛道。')
        seed_copy(c, key)
        return rows(c, 'SELECT * FROM copy_drafts WHERE draft_id=?', (key,))[0]

    def get(self, track, key):
        def read(c):
            row = self.require(c, track, key)
            sources = {}
            for field, version in json.loads(row['sources']).items():
                found = rows(c, 'SELECT * FROM note_versions WHERE id=?', (version,)) if version else []
                sources[field] = found[0] if found else None
            return {'current': row, 'sources': sources,
                    'history': rows(c, 'SELECT * FROM copy_history WHERE draft_id=? ORDER BY revision DESC', (key,)),
                    'jobs': rows(c, 'SELECT * FROM copy_jobs WHERE draft_id=? ORDER BY rowid DESC', (key,))}
        return self.db.submit(read).result()

    @staticmethod
    def update(c, key, row, values, reason, sources=None):
        if any(f not in FIELDS or not isinstance(v, str) for f, v in values.items()):
            raise ValueError('文案字段无效。')
        merged = {f: values.get(f, row[f]) for f in FIELDS}
        if all(merged[f] == row[f] for f in FIELDS) and sources is None: return row['revision']
        revision = row['revision']+1
        c.execute('UPDATE copy_drafts SET revision=?,title=?,body=?,topics=?,sources=?,updated=? WHERE draft_id=?',
                  (revision, *(merged[f] for f in FIELDS), encode(sources) if sources is not None else row['sources'], now(), key))
        snapshot(c, key, reason)
        return revision

    def save(self, track, key, revision, values):
        def write(c):
            row = self.require(c, track, key)
            if row['revision'] != revision: raise ValueError('草稿已变化，未覆盖。请保留编辑内容并重新核对。')
            return self.update(c, key, row, values, '手动编辑')
        return self.db.submit(write).result()

    def preferences(self, track):
        found = self.library.query('SELECT value FROM copy_preferences WHERE track_id=?', (track,))
        defaults = {'mode': 'whole', 'fields': list(FIELDS), 'prompts': {f: DEFAULT_PROMPT for f in FIELDS}}
        return json.loads(found[0]['value']) if found else defaults

    def save_preferences(self, track, value):
        self.library.require_track(track)
        self.db.submit(lambda c: c.execute('INSERT INTO copy_preferences VALUES (?,?) ON CONFLICT(track_id) DO UPDATE SET value=excluded.value',
                                          (track, encode(value)))).result()

    def random_preview(self, track, fields, previous=None):
        if not fields or len(set(fields)) != len(fields) or any(f not in FIELDS for f in fields):
            raise ValueError('请先勾选要随机的标题、正文或话题。')
        versions = [self.library.note_versions(n['id'])[0] for n in self.library.list_notes(track)]
        eligible = [v for v in versions if all(v[f].strip() for f in fields)]
        if not eligible: raise ValueError('当前赛道没有包含所选内容的参考笔记，现有文案保持不变。')
        alternatives = [v for v in eligible if v['id'] != previous]
        chosen = random.choice(alternatives or eligible)
        return {'values': {f: chosen[f] for f in fields}, 'sources': {f: chosen['id'] for f in fields},
                'only_one': len(eligible) == 1}

    def adopt_reference(self, track, key, revision, preview):
        values, sources = preview['values'], preview['sources']
        if not values or set(values) != set(sources) or any(f not in FIELDS for f in values):
            raise ValueError('参考文案字段无效。')
        def write(c):
            row = self.require(c, track, key)
            if row['revision'] != revision: raise ValueError('预览期间草稿已变化，请重新预览。')
            merged_sources = json.loads(row['sources'])
            for f in values:
                source = rows(c, '''SELECT v.* FROM note_versions v JOIN notes n ON n.id=v.note_id
                    WHERE v.id=? AND n.track_id=?''', (sources[f], track))
                if not source or source[0][f] != values[f] or not values[f].strip():
                    raise ValueError('参考文案来源不匹配或内容为空。')
                merged_sources[f] = sources[f]
            return self.update(c, key, row, values, '采用随机参考文案', merged_sources)
        return self.db.submit(write).result()

    def start_job(self, track, key, fields, prompts, config):
        if not fields or len(set(fields)) != len(fields) or any(f not in FIELDS for f in fields):
            raise ValueError('请勾选要改写的字段。')
        from .ai_client import validate_config
        validate_config(config)
        def write(c):
            row = self.require(c, track, key)
            if c.execute("SELECT 1 FROM copy_jobs WHERE draft_id=? AND state='running'", (key,)).fetchone():
                raise ValueError('此任务正在改写，请等待本次结果。')
            product = rows(c, 'SELECT p.* FROM drafts d JOIN products p ON p.id=d.product_id WHERE d.id=?', (key,))[0]
            draft_revision = c.execute('SELECT revision FROM drafts WHERE id=?', (key,)).fetchone()[0]
            payload = {'track': track, 'draft_id': key, 'revision': row['revision'], 'draft_revision': draft_revision,
                       'values': {f: row[f] for f in fields}, 'sources': json.loads(row['sources']),
                       'fields': fields, 'prompts': {f: prompts[f] for f in fields}, 'product': product,
                       'config': {k: config[k] for k in ('base_url', 'model', 'json_mode', 'temperature', 'timeout')}}
            job = uuid4().hex
            c.execute('INSERT INTO copy_jobs VALUES (?,?,?,?,?,?,?,?)', (job, key, encode(payload), '{}', 'running', '', now(), now()))
            return job, payload
        return self.db.submit(write).result()

    def run_job(self, job, payload, config, client=None):
        from .ai_client import ChatClient
        client = client or ChatClient(config)
        result = {}
        state, error = 'succeeded', ''
        try:
            for f in payload['fields']:
                result[f] = client.rewrite(f, payload['values'][f], payload['prompts'][f], payload['product'])
                self.db.submit(lambda c: c.execute('UPDATE copy_jobs SET result=?,updated=? WHERE id=?', (encode(result), now(), job))).result()
        except Exception as exc:
            state = 'failed'
            # Never persist response bodies, network URLs or credentials in errors.
            error = str(exc) if isinstance(exc, ValueError) else '请求未完成，结果可能不确定；不会自动重试。'
            if config.get('api_key'): error = error.replace(config['api_key'], '[已隐藏]')
        self.db.submit(lambda c: c.execute('UPDATE copy_jobs SET result=?,state=?,error=?,updated=? WHERE id=?',
                                         (encode(result), state, error, now(), job))).result()
        return job

    def adopt_job(self, track, key, revision, job_id, force=False):
        def write(c):
            row = self.require(c, track, key)
            if row['revision'] != revision: raise ValueError('草稿已变化，请重新对照后采用。')
            found = rows(c, "SELECT * FROM copy_jobs WHERE id=? AND draft_id=? AND state='succeeded'", (job_id, key))
            if not found: raise ValueError('只有完整成功的本任务结果可以采用。')
            job = found[0]; payload = json.loads(job['input']); values = json.loads(job['result'])
            if set(values) != set(payload['fields']): raise ValueError('结果字段不完整。')
            draft = rows(c, 'SELECT * FROM drafts WHERE id=?', (key,))[0]
            product = rows(c, 'SELECT * FROM products WHERE id=?', (draft['product_id'],))[0]
            stale = row['revision'] != payload['revision'] or draft['revision'] != payload['draft_revision'] or product != payload['product']
            if stale and not force: raise ValueError('生成后草稿、图片或商品已变化，请对照后确认覆盖所选字段。')
            sources = json.loads(row['sources'])
            for field in values: sources[field] = payload['sources'][field]
            return self.update(c, key, row, values, '采用 AI 结果 '+job_id[:8], sources)
        return self.db.submit(write).result()
