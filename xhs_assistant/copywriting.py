"""Text revisions, reference sampling and copy persistence."""
import json
import random
from uuid import uuid4

from .library import encode, now, rows

FIELDS = ('title', 'body', 'topics')
LABELS = {'title': '标题', 'body': '正文', 'topics': '话题'}


def valid_copy(values):
    from .title_policy import count_title
    return bool(values['title'].strip() and values['body'].strip() and count_title(values['title']) <= 20)


def copy_was_edited(c, key):
    return bool(c.execute("SELECT 1 FROM copy_history WHERE draft_id=? AND (reason='手动编辑' OR reason LIKE '采用 AI 结果 %' OR reason LIKE '采用 Codex 结果 %') LIMIT 1", (key,)).fetchone())


def seed_copy(c, key, *, explicit_reference=False):
    if c.execute('SELECT 1 FROM copy_drafts WHERE draft_id=?', (key,)).fetchone(): return
    source = rows(c, '''SELECT v.* FROM drafts d JOIN note_versions v ON v.id=d.source_version_id WHERE d.id=?''', (key,))
    source = source[0] if source else {}
    from .field_sampling import allowed, state
    if source and not explicit_reference:source['sampling']=state(c,source['note_id'])
    available={f for f in FIELDS if source and (explicit_reference or allowed(source,f))}
    values={f:source[f] if f in available else '' for f in FIELDS}
    sources={f:source['id'] if f in available else None for f in FIELDS}
    c.execute('INSERT INTO copy_drafts VALUES (?,?,?,?,?,?,?)',
              (key, 1, *(values[f] for f in FIELDS), encode(sources), now()))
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
                if isinstance(version, dict):
                    sources[field] = {'id':'topic-pool','title':'手动编辑话题' if version.get('manual') else '话题库逐项抽取', 'topics':row['topics']}
                    continue
                found = rows(c, 'SELECT * FROM note_versions WHERE id=?', (version,)) if version else []
                sources[field] = found[0] if found else None
            return {'current': row, 'sources': sources,
                    'history': rows(c, 'SELECT * FROM copy_history WHERE draft_id=? ORDER BY revision DESC', (key,)),
                    'jobs': rows(c, 'SELECT * FROM copy_jobs WHERE draft_id=? ORDER BY rowid DESC', (key,))}
        return self.db.submit(read).result()

    @staticmethod
    def update(c, key, row, values, reason, sources=None, force=False):
        if any(f not in FIELDS or not isinstance(v, str) for f, v in values.items()):
            raise ValueError('文案字段无效。')
        merged = {f: values.get(f, row[f]) for f in FIELDS}
        if all(merged[f] == row[f] for f in FIELDS) and sources is None and not force: return row['revision']
        revision = row['revision']+1
        c.execute('UPDATE copy_drafts SET revision=?,title=?,body=?,topics=?,sources=?,updated=? WHERE draft_id=?',
                  (revision, *(merged[f] for f in FIELDS), encode(sources) if sources is not None else row['sources'], now(), key))
        snapshot(c, key, reason)
        return revision

    def save(self, track, key, revision, values, *, keep_confirmed=False):
        def write(c):
            c.execute('BEGIN IMMEDIATE')
            row = self.require(c, track, key)
            if row['revision'] != revision: raise ValueError('草稿已变化，未覆盖。请保留编辑内容并重新核对。')
            was_confirmed = False
            if keep_confirmed:
                from .content_audits import status
                was_confirmed = status(c, key)['copy']
            # A user edit followed by undo still counts as reviewing the text.
            # Keep that first edit in normal revision history, including backups.
            revision_after = self.update(c, key, row, values, '手动编辑', force=not copy_was_edited(c, key))
            if was_confirmed and valid_copy({**row, **values}):
                from .content_audits import confirm_copy
                confirm_copy(c, key, revision_after)
            return revision_after
        return self.db.submit(write).result()

    def delete_source_text(self, track, key, revision, field, version, original):
        """Erase matching source text and clear the selected task in one transaction."""
        if field not in ('title', 'body') or not isinstance(original, str) or not original.strip():
            raise ValueError('只可删除有原文的来源标题或正文。')
        warning = '缺标题' if field == 'title' else '缺正文'

        def write(c):
            c.execute('BEGIN IMMEDIATE')
            current = self.require(c, track, key)
            sources = json.loads(current['sources'])
            if current['revision'] != revision or sources.get(field) != version:
                raise ValueError('当前文案或来源已变化，请重新核对。')
            source = c.execute(f'''SELECT v.note_id, v.{field} FROM note_versions v
                JOIN notes n ON n.id=v.note_id WHERE v.id=? AND n.track_id=?''', (version, track)).fetchone()
            if not source or source[1] != original:
                raise ValueError('资料库来源已变化，请重新核对。')
            versions = c.execute(f'SELECT id,warnings FROM note_versions WHERE note_id=? AND {field}=?',
                                 (source[0], original)).fetchall()
            for version_id, stored in versions:
                warnings = json.loads(stored)
                if warning not in warnings:
                    warnings.append(warning)
                c.execute(f"UPDATE note_versions SET {field}='',warnings=? WHERE id=?",
                          (encode(warnings), version_id))
            sources[field] = None
            self.update(c, key, current, {field: ''}, '永久删除来源'+LABELS[field], sources)
            return len(versions)

        with self.library.lock:
            return self.db.submit(write).result()

    def preferences(self, track):
        found = self.library.query('SELECT value FROM copy_preferences WHERE track_id=?', (track,))
        stored = json.loads(found[0]['value']) if found else {}
        fields = [f for f in stored.get('fields', FIELDS) if f in FIELDS]
        return {'mode': stored.get('mode', 'whole'), 'fields': fields if 'fields' in stored else list(FIELDS)}

    def save_preferences(self, track, value):
        self.library.require_track(track)
        cleaned = {'mode': value.get('mode', 'whole'), 'fields': [f for f in value.get('fields', FIELDS) if f in FIELDS]}
        self.db.submit(lambda c: c.execute('INSERT INTO copy_preferences VALUES (?,?) ON CONFLICT(track_id) DO UPDATE SET value=excluded.value',
                                          (track, encode(cleaned)))).result()

    def random_preview(self, track, fields, previous=None):
        if not fields or len(set(fields)) != len(fields) or any(f not in FIELDS for f in fields):
            raise ValueError('请先勾选要随机的标题、正文或话题。')
        from .field_sampling import allowed, tokens
        from .material_sampling import recent_note_ids, _merge_recent
        from .sampling import prefer_unused
        versions = self.library.sampling_references(track)
        eligible = [v for v in versions if all((allowed(v,f) and v[f].strip()) if len(fields)==1
                    else (not allowed(v,f) or v[f].strip()) for f in fields)]
        if not eligible: raise ValueError('当前赛道没有包含所选内容的参考笔记，现有文案保持不变。')
        recent = recent_note_ids(self.library, track)
        chosen = prefer_unused(eligible, previous, _merge_recent(recent, [f for f in fields if f != 'topics']))[0]
        return {'values': {f: chosen[f] if allowed(chosen,f) else '' for f in fields},
                'sources': {f: chosen['id'] if allowed(chosen,f) else None for f in fields},
                'same_source_version':chosen['id'], 'sampling_tokens':tokens({f:chosen for f in fields}),
                'only_one': len(eligible) == 1}

    def adopt_reference(self, track, key, revision, preview):
        values, sources = preview['values'], preview['sources']
        if not values or set(values) != set(sources) or any(f not in FIELDS for f in values):
            raise ValueError('参考文案字段无效。')
        def write(c):
            row = self.require(c, track, key)
            if row['revision'] != revision: raise ValueError('预览期间草稿已变化，请重新预览。')
            merged_sources = json.loads(row['sources'])
            from .field_sampling import validate_tokens,validate_field,validate_blank
            validate_tokens(c,track,preview.get('sampling_tokens',{}))
            for f in values:
                if f == 'topics' and isinstance(sources[f], dict):
                    from .topics import Topics
                    if Topics.validate(c,track,sources[f]) != values[f]: raise ValueError('话题候选内容不匹配。')
                    merged_sources[f] = sources[f]
                    continue
                if sources[f] is None and not preview.get('independent'):
                    validate_blank(c,track,preview.get('same_source_version'),f,values[f])
                    merged_sources[f]=None
                    continue
                source = rows(c, '''SELECT v.* FROM note_versions v JOIN notes n ON n.id=v.note_id
                    WHERE v.id=? AND n.track_id=?''', (sources[f], track))
                from .topics import clean_body
                expected = clean_body(source[0][f]) if source and f=='body' and preview.get('independent') else source[0][f] if source else None
                if not source or expected != values[f] or not values[f].strip():
                    raise ValueError('参考文案来源不匹配或内容为空。')
                validate_field(c,source[0],f)
                if c.execute('SELECT id FROM note_versions WHERE note_id=? ORDER BY rowid DESC LIMIT 1',
                             (source[0]['note_id'],)).fetchone()[0]!=sources[f]:
                    raise ValueError('参考来源已变化，请重新取材。')
                c.execute('INSERT OR IGNORE INTO draft_sources VALUES (?,?)', (key,sources[f]))
                merged_sources[f] = sources[f]
            adopted_values = values
            if 'topics' in values and 'body' not in values and preview.get('clean_body'):
                from .topics import clean_body
                adopted_values = {**values,'body':clean_body(row['body'])}
            return self.update(c, key, row, adopted_values, '采用随机参考文案', merged_sources)
        return self.db.submit(write).result()

    def independent_preview(self, track, fields, previous=None, quantity=None, old_topics=''):
        from .sampling import choose_sources
        from .material_sampling import recent_note_ids
        from .topics import Topics, clean_body, parse_topics
        if not fields or len(set(fields))!=len(fields) or any(f not in FIELDS for f in fields):
            raise ValueError('请先勾选要随机的标题、正文或话题。')
        versions=self.library.sampling_references(track)
        recent=recent_note_ids(self.library,track)
        chosen=choose_sources(versions,[f for f in fields if f!='topics'],previous,recent=recent)
        values={f:clean_body(r[f]) if f=='body' else r[f] for f,r in chosen.items()}
        sources={f:r['id'] for f,r in chosen.items()}
        if 'topics' in fields:
            sample=Topics(self.library).sample(track,quantity,parse_topics(old_topics))
            values['topics']=', '.join(t['name'] for t in sample['items']); sources['topics']=sample
        from .field_sampling import tokens
        return dict(values=values,sources=sources,only_one=len(versions)==1,independent=True,sampling_tokens=tokens(chosen))
