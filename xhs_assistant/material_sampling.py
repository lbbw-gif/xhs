"""Shared initial sampling and revision-bound, atomic resampling of real drafts."""
import json
import random
from pathlib import Path
from uuid import uuid4

from .library import rows, now
from .copywriting import Copywriting
from .sampling import choose_sources
from .topics import Topics, clean_body, parse_topics
from .field_sampling import allowed, tokens, validate_tokens, validate_field, validate_blank

KINDS = {'same': ('title', 'body', 'images', 'topics'),
         'mixed': ('title', 'body', 'images', 'topics'),
         **{f: (f,) for f in ('title', 'body', 'images', 'topics')}}
LABELS = {'same': '整篇同源重取', 'mixed': '整篇混合重取', 'title': '只换标题',
          'body': '只换正文', 'images': '只换图片', 'topics': '只换话题'}


class MaterialSampling:
    def __init__(self, production):
        self.production = production
        self.library = production.library

    def sample(self, track, kind, quantity, previous=None, creating=False):
        if kind not in KINDS: raise ValueError('取材方式无效。')
        quantity=Topics(self.library).draw_quantity(track,quantity)
        previous = previous or {}
        refs = self.production.references(track)
        fields = KINDS[kind]
        chosen = {}; hints = []
        material_fields = [f for f in fields if f != 'topics']
        if kind == 'same':
            eligible = [r for r in refs if all(Path(p).is_file() for p in r['paths'])]
            if not eligible:
                if creating and not refs: hints.append('没有参考笔记，将创建空白草稿。')
                else: raise ValueError('当前赛道没有可用的同篇参考，原内容保持不变。')
            else:
                options = [r for r in eligible if r['id'] != previous.get('sources', {}).get('title')]
                ref = random.choice(options or eligible)
                chosen = {f: ref for f in material_fields}
                if len(eligible) == 1: hints.append('当前只有一篇可用参考，无法更换新的同源内容。')
        elif material_fields:
            try:
                chosen = choose_sources(refs, material_fields, previous.get('sources'))
            except ValueError:
                if kind == 'mixed':raise ValueError('不同有效来源不足，需补充参考笔记或改用同篇参考。')
                raise
            if len(material_fields)==1:
                f=material_fields[0]
                eligible=[r for r in refs if (bool(json.loads(r['images'])) and all(Path(p).is_file() for p in r['paths']))] if f=='images' else [r for r in refs if allowed(r,f) and (clean_body(r[f]) if f=='body' else r[f].strip())]
                if len(eligible)==1:hints.append('当前只有一份有效来源，无法换取新的来源。')
            elif all(previous.get('sources',{}).get(f)==r['id'] for f,r in chosen.items()):
                hints.append('暂无新的不同来源组合。')
        values = {}; sources = {}
        for f in material_fields:
            ref = chosen.get(f)
            values[f] = (json.loads(ref['images']) if f == 'images' else clean_body(ref[f]) if f == 'body' else ref[f]) if ref else ([] if f == 'images' else '')
            sources[f] = ref['id'] if ref else None
            if ref and not allowed(ref,f):
                values[f]='';sources[f]=None
                status='已移出随机池' if ref[f].strip() else '来源为空'
                hints.append(('标题' if f=='title' else '正文')+status+'，本次留空；采用后请补充或单独随机。')
        if 'topics' in fields:
            service = Topics(self.library)
            pool = [t for t in service.list(track) if t['enabled'] and (t['manual'] or t['source_count'])]
            if pool:
                sample = service.sample(track, quantity, parse_topics(previous.get('values', {}).get('topics', '')))
                values['topics'] = ', '.join(t['name'] for t in sample['items']); sources['topics'] = sample
                hints.append(f'本次抽取 {len(sample["items"])} 个话题（抽中数量 {quantity}）。')
                if len(pool) < quantity: hints.append(f'可用话题仅 {len(pool)} 个，已取全部。')
            elif creating:
                values['topics'] = ''; sources['topics'] = None
                hints.append('话题库为空，初始话题留空。')
            else:
                hints.append('话题库为空，保留当前话题。')
        if previous.get('values') and all(previous['values'].get(f) == v for f, v in values.items()):
            hints.append('本次候选与上次内容相同，没有抽到新组合。')
        return dict(values=values, sources=sources, hints=hints, quantity=quantity, kind=kind,sampling_tokens=tokens(chosen))

    def create(self, track, product, mode, target, quantity, material_mode='same', topic_quantity=None):
        if material_mode not in ('same', 'mixed'): raise ValueError('初始取材方式无效。')
        with self.library.lock:
            payload = self.production.preview(track, product, mode, target, quantity)
            number = Topics(self.library).quantity_range(track) if topic_quantity is None else Topics.bounds(topic_quantity)
            payload['topic_quantity'] = number
            entries = []; hints = []
            for index in range(quantity):
                candidate = self.sample(track, material_mode, number, creating=True)
                values = candidate['values']; sources = candidate['sources']
                entries.append(dict(source_version_id=sources['images'], images=values['images'],
                                    values={f: values[f] for f in ('title','body','topics')},
                                    sources={f: sources[f] for f in ('title','body','topics')},sampling_tokens=candidate['sampling_tokens']))
                actual=len(parse_topics(values.get('topics','')))
                hints.append(f'第 {index+1} 篇：{actual} 个话题（独立抽中 {candidate["quantity"]} 个）。')
                hints.extend(h for h in candidate['hints'] if not h.startswith('本次抽取 '))
            payload['entries'] = entries
            return dict(keys=self.production.create_plan(payload), hints=list(dict.fromkeys(hints)))

    def candidate(self, track, key, kind, quantity=None, previous=None):
        with self.library.lock:
            detail = self.production.detail(track, key)
            copy = Copywriting(self.library).get(track, key)['current']
            before = {f: copy[f] for f in ('title','body','topics')}
            before['images'] = [s['path'] for s in detail['slots'] if s['active']]
            prior = previous or dict(values={**before, 'images': [s['source_asset_id'] for s in detail['slots'] if s['active']]},
                                     sources={**json.loads(copy['sources']), 'images': detail['draft']['source_version_id']})
            result = self.sample(track, kind, Topics(self.library).quantity_range(track) if quantity is None else quantity, prior)
            if not result['values']: raise ValueError('没有可用来源，原内容保持不变。')
            return dict(result, track=track, key=key, copy_revision=copy['revision'],
                        image_revision=detail['draft']['revision'], before=before)

    def adopt(self, track, key, candidate):
        if candidate.get('track') != track or candidate.get('key') != key: raise ValueError('候选不属于当前笔记。')
        if type(candidate.get('quantity')) is not int or not 1 <= candidate['quantity'] <= 100:raise ValueError('话题数量无效。')
        fields = KINDS.get(candidate.get('kind'), ())
        values, sources = candidate['values'], candidate['sources']
        if not values or set(values) != set(sources) or not set(values).issubset(fields): raise ValueError('候选字段无效。')
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            draft = rows(c, 'SELECT * FROM drafts WHERE id=? AND track_id=?', (key, track))
            if not draft: raise ValueError('笔记不存在。')
            copy = Copywriting.require(c, track, key)
            if draft[0]['revision'] != candidate['image_revision'] or copy['revision'] != candidate['copy_revision']:
                raise ValueError('候选已过期，文案或图片已变化，请重新取材。')
            if c.execute("SELECT 1 FROM browser_fill_attempts WHERE draft_id=? AND state='running'", (key,)).fetchone():
                raise ValueError('当前笔记正在填写，暂不能采用。')
            if 'images' in values and c.execute("SELECT 1 FROM image_jobs WHERE draft_id=? AND state IN ('queued','running')", (key,)).fetchone():
                raise ValueError('当前笔记正在处理图片，暂不能换图。')
            validate_tokens(c,track,candidate.get('sampling_tokens',{}))
            for f, value in values.items():
                source = sources[f]
                if source is None and f in ('title','body') and candidate['kind']=='same':
                    validate_blank(c,track,sources.get('images'),f,value)
                    continue
                if f == 'topics':
                    expected = Topics.validate(c, track, source)
                else:
                    found = rows(c, '''SELECT v.* FROM notes n JOIN note_versions v ON v.note_id=n.id
                        WHERE n.track_id=? AND v.id=? AND v.rowid=(SELECT max(rowid) FROM note_versions WHERE note_id=n.id)''', (track, source))
                    if not found: raise ValueError('参考来源已变化，请重新取材。')
                    ref = found[0]
                    validate_field(c,ref,f)
                    expected = json.loads(ref['images']) if f == 'images' else clean_body(ref[f]) if f == 'body' else ref[f]
                    c.execute('INSERT OR IGNORE INTO draft_sources VALUES (?,?)', (key, source))
                if expected != value: raise ValueError('候选与来源不匹配。')
            if 'images' in values:
                self.production._reference(c, track, sources['images'], values['images'])
                c.execute('UPDATE image_slots SET active=0 WHERE draft_id=?', (key,))
                c.execute("UPDATE content_audits SET image_snapshot='' WHERE draft_id=?",(key,))
                c.execute('UPDATE drafts SET source_version_id=?,revision=revision+1,updated=? WHERE id=?', (sources['images'], now(), key))
                for pos, asset in enumerate(values['images']):
                    c.execute('INSERT INTO image_slots VALUES (?,?,?,?,?,?)', (uuid4().hex,key,asset,pos,1,None))
                self.production._snapshot(c, key, '重新取材（旧图片保留）')
            text = {f: v for f, v in values.items() if f != 'images'}
            if text:
                merged = {**json.loads(copy['sources']), **{f: sources[f] for f in text}}
                Copywriting.update(c, key, copy, text, '重新取材：'+LABELS[candidate['kind']], merged)
            # Adopting a candidate never changes the track's default range.
        with self.library.lock:
            # Resolve file paths outside the database callback (the worker is serialized).
            if 'images' in values and not all(Path(p).is_file() for p in self.library.paths(values['images'])):
                raise ValueError('参考图片文件缺失，请重新取材。')
            return self.library.db.submit(save).result()
