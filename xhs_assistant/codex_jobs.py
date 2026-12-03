"""Formal persistent Codex packages, candidates and adoption. No process launching."""
import json
import shutil
from pathlib import Path
from uuid import uuid4

from .library import rows, encode, now, sha
from .production import Production
from .copywriting import Copywriting, FIELDS, valid_copy
from .importers import ImageInput


class CodexResubmitRequired(ValueError):
    pass


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS codex_batches (id TEXT PRIMARY KEY,draft_id TEXT NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
        track_id TEXT NOT NULL,product_id TEXT NOT NULL,request TEXT NOT NULL,request_sha TEXT NOT NULL,
        copy_revision INTEGER NOT NULL,media TEXT NOT NULL,session_id TEXT,state TEXT NOT NULL,message TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,created TEXT NOT NULL,updated TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS codex_rounds (id TEXT PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES codex_batches(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL,kind TEXT NOT NULL,slot_id TEXT,request TEXT NOT NULL,request_sha TEXT NOT NULL,
        state TEXT NOT NULL,result TEXT NOT NULL,error TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL,
        UNIQUE(batch_id,ordinal))''')
    c.execute('''CREATE TABLE IF NOT EXISTS codex_copy_candidates (id TEXT PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES codex_batches(id) ON DELETE CASCADE,
        round_id TEXT NOT NULL,values_json TEXT NOT NULL,revision INTEGER NOT NULL,adopted_revision INTEGER,created TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS codex_image_candidates (id TEXT PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES codex_batches(id) ON DELETE CASCADE,
        round_id TEXT NOT NULL,slot_id TEXT NOT NULL,asset_id TEXT NOT NULL REFERENCES assets(id),adopted_version TEXT,created TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS codex_image_choices (batch_id TEXT NOT NULL REFERENCES codex_batches(id) ON DELETE CASCADE,
        slot_id TEXT NOT NULL,selected_id TEXT,redo INTEGER NOT NULL DEFAULT 0,feedback TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(batch_id,slot_id))''')


def media_identity(detail):
    return sorted([dict(slot=s['id'], source=s['source_asset_id'], version=s['adopted_version_id'])
                   for s in detail['slots'] if s['active']], key=lambda x: x['slot'])


def matching_media(c, batch, current):
    from .content_audits import derived
    expected = {item['slot']: item for item in json.loads(batch['media'])}
    if not current:
        raise CodexResubmitRequired('请至少保留一张目标图片。')
    for slot in current:
        before = expected.get(slot['id'])
        if before is None or before['source'] != slot['source_asset_id']:
            raise CodexResubmitRequired('用图已新增或更换，请从“更多处理方式”重新准备 Codex 任务包。')
        version = slot['adopted_version_id']
        if before['version'] != version and not derived(c, slot['id'], version, before['version']):
            raise CodexResubmitRequired('当前图片版本已变化，请从“更多处理方式”重新准备 Codex 任务包。')


class CodexJobs:
    def __init__(self, library):
        self.library = library
        self.db = library.db
        self.production = Production(library)

    def directory(self, key):
        if not isinstance(key, str) or len(key) != 32 or any(c not in '0123456789abcdef' for c in key):
            raise ValueError('无效任务包编号。')
        return self.library.root / 'codex-jobs' / key

    def batch(self, key):
        found = self.library.query('SELECT * FROM codex_batches WHERE id=?', (key,))
        if not found:
            raise CodexResubmitRequired('Codex 任务包不存在。')
        return found[0]

    def latest(self, draft):
        found = self.library.query('SELECT * FROM codex_batches WHERE draft_id=? AND active=1 ORDER BY rowid DESC LIMIT 1', (draft,))
        return found[0] if found else None

    def rounds(self, key):
        return self.library.query('SELECT * FROM codex_rounds WHERE batch_id=? ORDER BY ordinal', (key,))

    def choices(self, key):
        return self.library.query('SELECT * FROM codex_image_choices WHERE batch_id=?', (key,))

    def image_guidance(self, draft):
        found = self.library.query('SELECT value FROM app_meta WHERE key=?', ('image_guidance:' + draft,))
        return json.loads(found[0]['value']) if found else {}

    def save_image_guidance(self, draft, slot, guidance):
        key = 'image_guidance:' + draft
        guidance = guidance.strip()

        def save(c):
            self.production._slot(c, draft, slot)
            found = c.execute('SELECT value FROM app_meta WHERE key=?', (key,)).fetchone()
            values = json.loads(found[0]) if found else {}
            if guidance:
                values[slot] = guidance
            else:
                values.pop(slot, None)
            if values:
                c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', (key, encode(values)))
            else:
                c.execute('DELETE FROM app_meta WHERE key=?', (key,))

        with self.library.lock:
            self.db.submit(save).result()

    def copies(self, key):
        return self.library.query('SELECT * FROM codex_copy_candidates WHERE batch_id=? ORDER BY rowid DESC', (key,))

    def images(self, key):
        values=self.library.query('''SELECT v.*,a.path,a.sha256,COALESCE(m.value,r.result) AS result_json FROM codex_image_candidates v JOIN assets a ON a.id=v.asset_id
            LEFT JOIN codex_rounds r ON r.id=v.round_id LEFT JOIN app_meta m ON m.key='codex_recovered_image:'||r.id
            WHERE v.batch_id=? ORDER BY v.rowid DESC''', (key,))
        for value in values:
            value['image_review']=json.loads(value.pop('result_json') or '{}').get('image_review')
        return values

    @staticmethod
    def guard(c,batch,idle=False,slot=None,copy_revision=None):
        """Repeat the package checkpoint inside the transaction that mutates it."""
        from .content_audits import product,media
        live=rows(c,'SELECT * FROM codex_batches WHERE id=?',(batch['id'],))
        if not live or not live[0]['active'] or any(live[0][k]!=batch[k] for k in ('request_sha','media')):
            raise ValueError('Codex 任务包已变化，请重新查看。')
        if product(c,batch['draft_id'])!=json.loads(batch['request'])['product']:
            raise ValueError('商品资料已变化，请重新准备任务包。')
        current=media(c,batch['draft_id'])
        matching_media(c,batch,current)
        if slot is not None and not any(s['id']==slot for s in current):
            raise ValueError('本轮目标图片已移除。')
        if copy_revision is not None:
            current=c.execute('SELECT revision FROM copy_drafts WHERE draft_id=?',(batch['draft_id'],)).fetchone()
            if not current or current[0]!=copy_revision:
                raise ValueError('当前文案已变化，请核对当前文案后继续。')
        if idle and c.execute("SELECT 1 FROM codex_rounds WHERE batch_id=? AND state IN ('queued','running')",(batch['id'],)).fetchone():
            raise ValueError('Codex 仍在运行，请等待或停止后审核。')

    def compatible(self, batch, *, allow_empty=False):
        if not batch['active']:
            raise CodexResubmitRequired('这是已归档的任务包，请使用当前任务包。')
        detail = self.production.detail(batch['track_id'], batch['draft_id'])
        request = json.loads(batch['request'])
        if {k:v for k,v in detail['product'].items() if k != 'updated'} != request['product']:
            raise CodexResubmitRequired('商品资料已变化，请重新准备 Codex 任务包。')
        current = [s for s in detail['slots'] if s['active']]
        if current or not allow_empty:
            self.db.submit(lambda c: matching_media(c, batch, current)).result()
        current_copy = Copywriting(self.library).get(batch['track_id'], batch['draft_id'])['current']
        return detail, current_copy

    def previous_image_batch(self, batch):
        """Only offer recovery when the replacement package is still unused."""
        previous = self.library.query('''SELECT * FROM codex_batches WHERE draft_id=? AND rowid<
            (SELECT rowid FROM codex_batches WHERE id=?) ORDER BY rowid DESC LIMIT 1''',
            (batch['draft_id'], batch['id']))
        if not previous or not self.images(previous[0]['id']) or self.rounds(batch['id']) or self.choices(batch['id']):
            return None
        old = previous[0]
        inputs = lambda item: {k: v for k, v in json.loads(item['request']).items() if k not in ('batch_id', 'original')}
        if old['active'] or old['media'] != batch['media'] or inputs(old) != inputs(batch):
            return None
        return old

    def restore_previous_images(self, key):
        from .skill_jobs import safe_path, verify_image
        with self.library.lock:
            batch = self.batch(key)
            old = self.previous_image_batch(batch)
            if not old:
                raise ValueError('没有与当前空任务包素材一致的上一批图片可恢复。')
            root = self.directory(old['id'])
            if sha(root/'request.json') != old['request_sha']:
                raise ValueError('上一任务包输入清单已变化。')
            request = json.loads(old['request'])
            for item in request['references'] + request['targets']:
                verify_image(safe_path(root,item['path']),item['sha256'])
            for value in self.images(old['id']):
                verify_image(safe_path(self.library.root,value['path']),value['sha256'])
            def save(c):
                c.execute('BEGIN IMMEDIATE')
                self.guard(c,batch,idle=True)
                if c.execute('SELECT 1 FROM codex_rounds WHERE batch_id=? UNION ALL SELECT 1 FROM codex_image_choices WHERE batch_id=?', (key,key)).fetchone():
                    raise ValueError('当前任务包已有操作记录，无法恢复上一包。')
                c.execute('UPDATE codex_batches SET active=0 WHERE id=?',(key,))
                c.execute("""UPDATE codex_batches SET active=1,state='awaiting_review',
                    message='已恢复上一任务包的图片候选和重做勾选。',updated=? WHERE id=?""",(now(),old['id']))
                self.guard(c,old,idle=True)
            self.db.submit(save).result()

    def original_target(self,slot,root,position,existing=None):
        from .skill_jobs import verify_image
        source,origin=self.production.original_image(slot)
        if existing and existing['sha256']==origin['sha256']:
            return {**existing,**origin,'edit_base':'initial_original'}
        destination=root/'input'/('original-'+slot['id']+source.suffix.lower())
        if destination.exists():verify_image(destination,origin['sha256'])
        else:
            shutil.copyfile(source,destination);verify_image(destination,origin['sha256'])
        return dict(slot_id=slot['id'],position=position,path=destination.relative_to(root).as_posix(),
                    edit_base='initial_original',**origin)

    def prepare(self, track, draft, settings, *, preserve_copy_from=None):
        from .skill_jobs import SkillJobs
        from .storage import write_json
        with self.library.lock:
            if self.library.query("SELECT r.id FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id WHERE b.draft_id=? AND r.state IN ('queued','running')", (draft,)):
                raise ValueError('本篇 Codex 仍在运行，不能重新准备。')
            detail = self.production.detail(track, draft)
            current = Copywriting(self.library).get(track, draft)['current']
            config = SkillJobs(self.library).preferences(detail['product']['id'])
            slots = [s for s in detail['slots'] if s['active']]
            if not slots:
                raise ValueError('请至少保留一张目标图片。')
            from . import manual_notes
            gallery = []
            if not manual_notes.ENABLED and not config.get('product_paths'):
                from .qianfan_products import gallery as shelf_gallery
                gallery = shelf_gallery(self.library, detail['product']['id'])
                if not gallery or any(not item['asset'] for item in gallery):
                    raise ValueError('请先补齐千帆主图或手动添加商品参考图。')
            key = uuid4().hex
            root = self.directory(key)
            (root/'input').mkdir(parents=True)
            (root/'output').mkdir()
            def copy(path, label):
                from .skill_jobs import verify_image
                path = Path(path)
                verify_image(path)
                destination = root/'input'/(label+path.suffix.lower())
                shutil.copyfile(path, destination)
                if sha(path) != sha(destination):
                    raise ValueError('素材复制核验失败。')
                return dict(path=destination.relative_to(root).as_posix(), sha256=sha(destination))
            references = [dict(role=role, **copy(p,f'{role}-{i}')) for role in ('product','wearing') for i,p in enumerate(config.get(role+'_paths', []))]
            targets = [self.original_target(s,root,i+1) for i,s in enumerate(slots)]
            request = dict(protocol_version=2, batch_id=key, draft_id=draft,
                product={k:v for k,v in detail['product'].items() if k!='updated'},
                original={f:current[f] for f in FIELDS}, references=references, targets=targets,
                instructions=config.get('instructions',''), product_size=config.get('product_size',''),
                prompts=Copywriting(self.library).preferences(track)['prompts'], settings=settings,
                manual=manual_notes.ENABLED)
            if gallery:
                request['reference_candidates'] = [copy(path, f'catalog-{index}')
                    for index, path in enumerate(self.library.paths([item['asset'] for item in gallery]), 1)]
            write_json(root/'request.json', request)
            def save(c):
                c.execute('BEGIN IMMEDIATE')
                old = c.execute('SELECT request FROM codex_batches WHERE id=? AND draft_id=? AND active=1',
                                (preserve_copy_from, draft)).fetchone() if preserve_copy_from else None
                c.execute('UPDATE codex_batches SET active=0 WHERE draft_id=?', (draft,))
                c.execute('INSERT INTO codex_batches VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (key,draft,track,detail['product']['id'],encode(request),sha(root/'request.json'),current['revision'],
                     encode(media_identity(detail)),None,'prepared','任务包已准备',1,now(),now()))
                if old and json.loads(old[0])['product'] == request['product']:
                    # Keep copy candidates when only the image inputs changed.
                    candidates = c.execute('''SELECT round_id,values_json,revision,created FROM codex_copy_candidates
                        WHERE batch_id=? AND adopted_revision IS NULL ORDER BY rowid''', (preserve_copy_from,)).fetchall()
                    c.executemany('INSERT INTO codex_copy_candidates VALUES (?,?,?,?,?,NULL,?)',
                                  ((uuid4().hex, key, *candidate) for candidate in candidates))
            self.db.submit(save).result()
            return self.batch(key)

    def start_round(self, key, kind, fields=None, feedback='', candidate=None, slot=None,session_config=None,
                    creative=None, daily_day=None, parallel=False, expected=None, allow_unconfirmed_copy=False):
        from .storage import write_json
        with self.library.lock:
            batch = self.batch(key)
            detail, current = self.compatible(batch)
            checks_copy = kind == 'copy' or (kind == 'reference' and expected and not expected.get('for_image'))
            if expected and checks_copy and current['revision'] != expected['copy']:
                raise CodexResubmitRequired('排队后图文已变化，请核对后重新提交。')
            if sha(self.directory(key)/'request.json') != batch['request_sha']:
                raise CodexResubmitRequired('任务包输入清单已变化。')
            if kind not in ('copy','image','reference'):
                raise ValueError('未知 Codex 阶段。')
            request = json.loads(batch['request'])
            active={s['id']:s for s in detail['slots'] if s['active']}
            targets=[t for t in request['targets'] if t['slot_id'] in active]
            target = next((t for t in targets if t['slot_id']==slot), None) if kind=='image' else targets[0]
            if target is None:
                raise ValueError('目标图片不属于当前用图。')
            paths = request['references'] + targets
            for item in paths:
                from .skill_jobs import safe_path, verify_image
                verify_image(safe_path(self.directory(key),item['path']), item['sha256'])
            fields = list(FIELDS) if fields is None else fields
            if kind == 'copy' and (not fields or any(f not in FIELDS for f in fields)):
                raise ValueError('请选择要改写的字段。')
            target=self.original_target(active[target['slot_id']],self.directory(key),target['position'],target)
            ordinal = len(self.rounds(key))+1
            identity = uuid4().hex
            payload = dict(batch_id=key, round_id=identity, round_no=ordinal, kind=kind, slot_id=slot,
                fields=fields, feedback=feedback, values={f:current[f] for f in FIELDS}, candidate=candidate,
                product=request['product'], references=request['references'], target=target,
                instructions=request['instructions'], prompts=request['prompts'], manual=request['manual'])
            payload['product_size'] = request['product_size']
            if (kind == 'image' and not active[slot]['adopted_version_id']
                    and not any(image['slot_id'] == slot for image in self.images(key))):
                guidance = self.image_guidance(batch['draft_id']).get(slot)
                if guidance:
                    payload['image_guidance'] = guidance
            if request.get('reference_candidates'):
                from .qianfan_products import selected
                chosen = selected(self.library, batch['product_id'])
                if kind == 'reference':
                    if chosen:
                        raise ValueError('该商品已有选图记录。')
                    payload['references'] = request['reference_candidates']
                    payload['target'] = None
                else:
                    if not chosen:
                        raise ValueError('请先完成商品参考图选择。')
                    from .skill_jobs import verify_image
                    root = self.directory(key)
                    for item in chosen:
                        if item['role'] == 'wearing' and any(ref['role'] == 'wearing' for ref in request['references']):
                            continue
                        source, = self.library.paths([item['asset']])
                        destination = root / 'input' / ('selected-' + item['asset'] + source.suffix)
                        if not destination.exists():
                            verify_image(source, item['asset'])
                            shutil.copyfile(source, destination)
                        verify_image(destination, item['asset'])
                        payload['references'] = [*payload['references'], dict(
                            role=item['role'], path=destination.relative_to(root).as_posix(), sha256=item['asset'])]
            elif kind == 'reference':
                raise ValueError('当前任务没有需要选择的千帆主图。')
            if kind == 'copy':
                payload['copy_revision'] = current['revision']
            if kind=='image' and not request['manual']:
                from . import image_creative
                options = (image_creative.snapshot(self.library, batch['draft_id'])
                           if creative is None else image_creative.normalize(creative))
                if image_creative.changed(options):
                    payload['image_creative'] = {key: options[key] for key in ('camera', 'background', 'person')}
                    payload['source_display_size'] = image_creative.display_size(self.directory(key) / target['path'])
                    if options['person'] == 'uploaded':
                        model = image_creative.freeze_model(self.library, self.directory(key), options)
                        payload['references'] = [*payload['references'], model]
            if kind=='image':payload['image_handoff_required']=True
            payload_sha = __import__('hashlib').sha256(encode(payload).encode('utf-8')).hexdigest()
            payload['request_sha256'] = payload_sha
            def save(c):
                c.execute('BEGIN IMMEDIATE')
                self.guard(c,batch,idle=True,slot=target['slot_id'],copy_revision=payload.get('copy_revision'))
                if kind == 'reference':
                    if c.execute("""SELECT 1 FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id
                        WHERE b.product_id=? AND r.kind='reference' AND r.state IN ('queued','running')""",
                                 (batch['product_id'],)).fetchone():
                        from .codex_sessions import SessionDeferred
                        raise SessionDeferred('正在为该商品选择参考图，请等待。')
                if kind == 'image' or (kind == 'reference' and expected and expected.get('for_image')):
                    from .content_audits import status
                    started = c.execute("SELECT 1 FROM codex_rounds WHERE batch_id=? AND kind='image'", (key,)).fetchone()
                    continuing_redo = bool(started and expected and expected.get('redo'))
                    if not allow_unconfirmed_copy and not continuing_redo and (expected or not started) and not status(c,batch['draft_id'])['copy']:
                        raise CodexResubmitRequired('请先审核确认当前文案，再开始图片。')
                active=rows(c,"""SELECT b.* FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id
                                 WHERE r.state IN ('queued','running')""")
                if len(active)>=(2 if parallel else 1):
                    raise ValueError('已有 Codex 请求在处理，请等待或停止后再开始。')
                from .codex_sessions import lane_key, reserve
                launch_day=reserve(c,batch,payload,session_config or request['settings'],daily_day)
                current_batch=rows(c,'SELECT * FROM codex_batches WHERE id=?',(key,))[0]
                if any(lane_key(c,item)==lane_key(c,current_batch)
                       or current_batch['session_id'] and item['session_id']==current_batch['session_id']
                       for item in active):
                    raise ValueError('本会话已有 Codex 请求，需等待上一轮结束。')
                c.execute('INSERT INTO codex_rounds VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    (identity,key,ordinal,kind,slot,encode(payload),payload_sha,'queued','', '',now(),now()))
                if kind == 'image':
                    c.execute("UPDATE content_audits SET image_snapshot='' WHERE draft_id=?", (batch['draft_id'],))
                c.execute("UPDATE codex_batches SET state='running',message='正在处理',updated=? WHERE id=?", (now(),key))
                return launch_day
            launch_day=self.db.submit(save).result()
            return dict(self.round(identity), launch_day=launch_day)

    def round(self, identity):
        return self.library.query('SELECT * FROM codex_rounds WHERE id=?', (identity,))[0]

    def set_session(self, round_id, session):
        from uuid import UUID
        UUID(session)
        record = self.round(round_id)
        def save(c):
            current = c.execute('SELECT session_id FROM codex_batches WHERE id=?',(record['batch_id'],)).fetchone()[0]
            if current and current != session:
                raise ValueError('会话身份不匹配，已停止。')
            from .codex_sessions import record_session
            record_session(c,record['batch_id'],session)
            c.execute('UPDATE codex_batches SET session_id=? WHERE id=?',(session,record['batch_id']))
        self.db.submit(save).result()

    def shared_session(self,key):
        from .codex_sessions import info
        return self.db.submit(lambda c:info(c,key)).result()

    def mark_running(self, identity):
        self.db.submit(lambda c:c.execute("UPDATE codex_rounds SET state='running',updated=? WHERE id=? AND state='queued'",(now(),identity))).result()

    def pending_handoff(self,key):
        for record in self.unreceived_image_rounds(key):
            path=self.directory(key)/'rounds'/f"{record['ordinal']:04d}-image"/'image-receipt.json'
            if path.is_file():return record

    def unreceived_image_rounds(self,key):
        return self.library.query('''SELECT r.* FROM codex_rounds r
            JOIN codex_batches b ON b.id=r.batch_id
            WHERE r.batch_id=? AND r.kind='image' AND r.state NOT IN ('queued','running')
            AND NOT EXISTS (SELECT 1 FROM app_meta WHERE key='codex_ignored_image:' || r.id)
            AND NOT EXISTS (SELECT 1 FROM codex_image_candidates v WHERE v.round_id=r.id)
            ORDER BY r.ordinal''',(key,))

    def recover_handoff(self,identity,result):
        from .codex_image_handoff import receive
        record=self.round(identity);batch=self.batch(record['batch_id'])
        if record['kind']!='image' or record['state'] in ('queued','running'):raise ValueError('本轮尚未结束，不能恢复图片交接。')
        _, current = self.compatible(batch)
        request=json.loads(record['request'])
        if any(current[field] != request['values'][field] for field in FIELDS):
            raise CodexResubmitRequired('文案已经修改。')
        receive(self,record,result)
        for field in ('batch_id','round_id','request_sha256','kind','slot_id'):
            if result.get(field)!=request[field]:raise ValueError('恢复结果身份不匹配。')
        if any(result.get(f)!=request['values'][f] for f in FIELDS):raise ValueError('恢复结果改变了已确认文案。')
        def save(c):
            c.execute('BEGIN IMMEDIATE');self.guard(c,batch,idle=True,slot=record['slot_id'],copy_revision=current['revision'])
            if self._session_running(c,batch):raise ValueError('请先等待本会话的当前请求结束。')
            existing=c.execute('SELECT id FROM codex_image_candidates WHERE round_id=?',(identity,)).fetchone()
            if existing:return existing[0]
            self.library.register(c,[asset]);candidate=uuid4().hex
            c.execute('INSERT INTO codex_image_candidates VALUES (?,?,?,?,?,?,?)',(candidate,batch['id'],identity,record['slot_id'],asset['id'],None,now()))
            c.execute('INSERT OR REPLACE INTO codex_image_choices VALUES (?,?,?,0,?)',(batch['id'],record['slot_id'],candidate,''))
            c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)',('codex_recovered_image:'+identity,encode(result)))
            c.execute("UPDATE codex_batches SET state='awaiting_review',message='已有图片已完成交接，请审核',updated=? WHERE id=?",(now(),batch['id']))
            from .storage import write_json
            directory = self.directory(batch['id'])/'rounds'/f"{record['ordinal']:04d}-image"
            write_json(directory/'handoff-recovery.json', dict(round_id=identity, candidate_id=candidate,
                       state='awaiting_review', message='此前生成的图片已接收为待审核候选。', ai_requests=0))
            return candidate
        with self.library.lock:
            asset=self.library.stage_asset(ImageInput(result['saved_image']))
            if asset['sha256']!=result['image_sha256']:raise ValueError('交接期间图片哈希变化。')
            return self.db.submit(save).result()

    @staticmethod
    def _session_running(c,batch):
        return c.execute("""SELECT 1 FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id
                            WHERE b.session_id=? AND r.state IN ('queued','running')""",
                         (batch['session_id'],)).fetchone() is not None

    def session_running(self,batch):
        return self.db.submit(lambda c:self._session_running(c,batch)).result()

    def release_unused_session(self, batch_id):
        from .codex_sessions import release_unused
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            release_unused(c, [batch_id])
        self.db.submit(save).result()

    def finish_round(self, identity, result=None, error='', state='failed', *, unstarted=False, launch_day=None):
        record = self.round(identity)
        batch = self.batch(record['batch_id'])
        if record['state'] not in ('queued','running'):
            raise ValueError('本轮已收尾，拒绝迟到结果。')
        asset = None
        saved = None
        choices = None
        if not error:
            self.compatible(batch)
            request = json.loads(record['request'])
            for field, expected in (('batch_id',batch['id']),('round_id',identity),('request_sha256',record['request_sha']),('kind',record['kind']),('slot_id',record['slot_id'])):
                if result.get(field) != expected:
                    raise ValueError('返回身份不匹配：'+field)
            if record['kind'] == 'reference':
                from .qianfan_products import reference_choices
                choices = reference_choices(request['references'], result)
            elif record['kind'] == 'image':
                if any(result.get(f)!=request['values'][f] for f in FIELDS):
                    raise ValueError('图片阶段改变了已确认文案。')
                if result.get('image_status')!='generated' or not result.get('saved_image'):
                    raise ValueError(result.get('image_error') or '没有有效图片结果。')
                if request.get('image_handoff_required'):
                    from .codex_image_handoff import receive
                    receive(self,record,result)
                from .skill_jobs import safe_path, verify_image
                saved = Path(result['saved_image']).resolve()
                if not saved.is_relative_to((self.directory(batch['id'])/'output').resolve()):
                    raise ValueError('图片结果超出当前任务包。')
                verify_image(saved,result['image_sha256'])
            else:
                if result.get('image_status')!='not_requested':
                    raise ValueError('文案阶段不能生成图片。')
                values = {f:result[f] for f in FIELDS}
                if any(not isinstance(value,str) for value in values.values()):
                    raise ValueError('文案格式无效。')
                if any(values[f]!=request['values'][f] for f in FIELDS if f not in request['fields']):
                    raise ValueError('Codex 改动了未勾选字段。')
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            if c.execute('SELECT state FROM codex_rounds WHERE id=?',(identity,)).fetchone()[0] not in ('queued','running'):
                raise ValueError('本轮已结束。')
            if not error:
                copy_revision = request.get('copy_revision', batch['copy_revision']) if record['kind'] == 'copy' else None
                self.guard(c,batch,slot=(request['target'] or {}).get('slot_id'),copy_revision=copy_revision)
                if choices is not None:
                    c.executemany('INSERT INTO qianfan_product_references VALUES (?,?,?,?)',
                                  ((batch['product_id'], index, role, image)
                                   for index, (role, image) in enumerate(choices)))
                else:
                    from .codex_sessions import mark_seeded
                    mark_seeded(c,batch['id'])
                if asset:
                    self.library.register(c,[asset])
                    candidate = uuid4().hex
                    c.execute('INSERT INTO codex_image_candidates VALUES (?,?,?,?,?,?,?)', (candidate,batch['id'],identity,record['slot_id'],asset['id'],None,now()))
                    c.execute('INSERT OR REPLACE INTO codex_image_choices VALUES (?,?,?,0,?)',(batch['id'],record['slot_id'],candidate,''))
                elif choices is None:
                    c.execute('INSERT INTO codex_copy_candidates VALUES (?,?,?,?,?,?,?)', (uuid4().hex,batch['id'],identity,encode(values),1,None,now()))
                    c.execute('UPDATE codex_batches SET copy_revision=? WHERE id=?',(copy_revision,batch['id']))
            stored_result={'process_started':False} if unstarted else result or {}
            c.execute('UPDATE codex_rounds SET state=?,result=?,error=?,updated=? WHERE id=?',('succeeded' if not error else state,encode(stored_result),error,now(),identity))
            success_state, success_message = ('prepared', '商品参考图已保存') if choices else ('awaiting_review', '候选已返回，请审核')
            c.execute('UPDATE codex_batches SET state=?,message=?,updated=? WHERE id=?',
                      (success_state if not error else state, success_message if not error else error, now(), batch['id']))
            if unstarted:
                from .codex_sessions import release_unused
                release_unused(c, [batch['id']], launch_day)
        with self.library.lock:
            if saved is not None:
                asset = self.library.stage_asset(ImageInput(str(saved)))
                if asset['sha256'] != result['image_sha256']:
                    raise ValueError('图片结果哈希变化。')
            self.db.submit(save).result()

    def save_copy(self, candidate_id, revision, values):
        candidate_revision, _ = self._save_copy(candidate_id, revision, values)
        return candidate_revision

    def save_manual_copy(self, candidate_id, revision, values, draft, current_revision):
        return self._save_copy(candidate_id, revision, values, manual=(draft, current_revision))

    def _save_copy(self, candidate_id, revision, values, *, manual=None):
        if set(values)!=set(FIELDS) or any(not isinstance(v,str) for v in values.values()):
            raise ValueError('候选文案格式无效。')
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            found=c.execute('''SELECT a.revision,a.adopted_revision,a.batch_id,b.draft_id,b.track_id,b.active
                FROM codex_copy_candidates a JOIN codex_batches b ON b.id=a.batch_id WHERE a.id=?''',
                (candidate_id,)).fetchone()
            if not found or found[0] != revision:
                raise ValueError('候选已变化，请重新查看。')
            _, adopted_revision, batch, draft, track, active = found
            if manual and (draft != manual[0] or not active):
                raise ValueError('当前任务包已变化，请重新查看。')
            if manual and valid_copy(values):
                from .content_audits import confirm_copy
                current = Copywriting.require(c, track, draft)
                if current['revision'] != manual[1]:
                    raise ValueError('当前文案已变化，请重新核对。')
                confirmed = Copywriting.update(c, draft, current, values, '采用 Codex 结果 '+candidate_id)
                c.execute('''UPDATE codex_copy_candidates
                    SET values_json=?,revision=revision+1,adopted_revision=? WHERE id=?''',
                    (encode(values), confirmed, candidate_id))
                confirm_copy(c, draft, confirmed)
                c.execute('UPDATE codex_batches SET copy_revision=? WHERE id=?', (confirmed, batch))
                return revision+1, {**current, **values, 'revision': confirmed}
            if adopted_revision is not None:
                c.execute('''UPDATE content_audits SET copy_revision=NULL WHERE copy_revision=?
                    AND draft_id=?''', (adopted_revision, draft))
            c.execute('UPDATE codex_copy_candidates SET values_json=?,revision=revision+1,adopted_revision=NULL WHERE id=?',(encode(values),candidate_id))
            return revision+1, None
        return self.db.submit(save).result()

    def adopt_copy(self, key, candidate_id=None):
        with self.library.lock:
            adopt = self._copy_adoption(key, candidate_id)

            def save(c):
                c.execute('BEGIN IMMEDIATE')
                adopt(c)

            self.db.submit(save).result()

    def _copy_adoption(self, key, candidate_id):
        from . import content_audits

        batch = self.batch(key)
        _, current = self.compatible(batch)
        candidates = self.copies(key)
        selected = next((x for x in candidates if x['id']==candidate_id),None) if candidate_id else None
        if candidate_id and selected is None:
            raise ValueError('文案候选不属于此任务包。')
        values = json.loads(selected['values_json']) if selected else {f:current[f] for f in FIELDS}
        if not valid_copy(values):
            raise ValueError('请填写正文与20字以内标题，再审核文案。')
        def save(c):
            self.guard(c,batch,idle=True,copy_revision=current['revision'])
            actual = Copywriting.require(c,batch['track_id'],batch['draft_id'])
            if selected:
                candidates = rows(c, '''SELECT a.revision,r.request FROM codex_copy_candidates a
                    JOIN codex_rounds r ON r.id=a.round_id AND r.kind='copy'
                    JOIN codex_batches origin ON origin.id=r.batch_id AND origin.draft_id=?
                    WHERE a.id=? AND a.batch_id=?''', (batch['draft_id'], candidate_id, key))
                if not candidates or candidates[0]['revision'] != selected['revision']:
                    raise ValueError('候选已变化。')
                request = json.loads(candidates[0]['request'])
                base_revision = request.get('copy_revision')
                if base_revision is None:
                    inputs = request.get('values', {})
                    revisions = [row[0] for row in c.execute('''SELECT revision FROM copy_history
                        WHERE draft_id=? AND json_extract(snapshot,'$.title')=?
                        AND json_extract(snapshot,'$.body')=? AND json_extract(snapshot,'$.topics')=?''',
                        (batch['draft_id'], *(inputs.get(field) for field in FIELDS)))]
                    if len(revisions) == 1:
                        base_revision = revisions[0]
                reason = '采用 Codex 结果 '+candidate_id
                current_revision = actual['revision']
                if current_revision != base_revision:
                    # Deleting or resampling a source updates the left-hand field.
                    # The user can still explicitly confirm the right-hand candidate.
                    expected_revision = current_revision
                    compatible_revision = False
                    history = c.execute('''SELECT revision,reason FROM copy_history
                        WHERE draft_id=? AND revision BETWEEN ? AND ? ORDER BY revision DESC''',
                        (batch['draft_id'], base_revision or 1, current_revision))
                    for revision, change in history:
                        if revision != expected_revision:
                            break
                        if revision == base_revision or change == reason:
                            compatible_revision = True
                            break
                        if not (
                            change in ('永久删除来源标题', '永久删除来源正文', '采用随机参考文案')
                            or (change or '').startswith('重新取材：')
                        ):
                            break
                        expected_revision -= 1
                    if not compatible_revision:
                        raise ValueError('生成候选后当前文案已变化，请重新生成文案，或核对后从“更多处理方式”确认当前文案。')
                revision = Copywriting.update(c,batch['draft_id'],actual,values,reason)
                c.execute('UPDATE codex_copy_candidates SET adopted_revision=? WHERE id=?',(revision,candidate_id))
            else:
                revision = actual['revision']
            content_audits.confirm_copy(c, batch['draft_id'], revision)
            c.execute('UPDATE codex_batches SET copy_revision=? WHERE id=?',(revision,key))
        return save

    def select_image(self, key, slot, candidate_id=None, redo=None, feedback=None, clear=False):
        def save(c):
            batch=rows(c,'SELECT * FROM codex_batches WHERE id=? AND active=1',(key,))
            if not batch or not c.execute('SELECT 1 FROM image_slots WHERE id=? AND draft_id=? AND active=1',(slot,batch[0]['draft_id'])).fetchone():
                raise ValueError('图片或任务包已变化。')
            if c.execute("SELECT 1 FROM codex_rounds WHERE batch_id=? AND state IN ('queued','running')",(key,)).fetchone():
                raise ValueError('Codex 处理中不能更改图片选择。')
            c.execute('INSERT OR IGNORE INTO codex_image_choices(batch_id,slot_id) VALUES (?,?)',(key,slot))
            current=rows(c,'SELECT * FROM codex_image_choices WHERE batch_id=? AND slot_id=?',(key,slot))[0]
            changed=(candidate_id is not None and candidate_id!=current['selected_id']) or (clear and current['selected_id'] is not None) or (redo is not None and bool(redo)!=bool(current['redo'])) or (feedback is not None and feedback!=current['feedback'])
            if not changed:return
            if clear:c.execute('UPDATE codex_image_choices SET selected_id=NULL WHERE batch_id=? AND slot_id=?',(key,slot))
            if candidate_id is not None:
                if not c.execute('SELECT 1 FROM codex_image_candidates WHERE id=? AND batch_id=? AND slot_id=?',(candidate_id,key,slot)).fetchone():
                    raise ValueError('图片候选不匹配。')
                c.execute('UPDATE codex_image_choices SET selected_id=? WHERE batch_id=? AND slot_id=?',(candidate_id,key,slot))
            if redo is not None:
                c.execute('UPDATE codex_image_choices SET redo=? WHERE batch_id=? AND slot_id=?',(int(redo),key,slot))
            if feedback is not None:
                c.execute('UPDATE codex_image_choices SET feedback=? WHERE batch_id=? AND slot_id=?',(feedback,key,slot))
            draft = c.execute('SELECT draft_id FROM codex_batches WHERE id=?',(key,)).fetchone()[0]
            c.execute("UPDATE content_audits SET image_snapshot='' WHERE draft_id=?",(draft,))
        self.db.submit(save).result()

    def adopt_images(self, key, *, allow_existing=False, approve_copy=None, after_save=None):
        from . import content_audits
        with self.library.lock:
            batch = self.batch(key)
            detail, _ = self.compatible(batch)
            choices = {x['slot_id']:x for x in self.choices(key)}
            candidates = {x['id']:x for x in self.images(key)}
            active = [s for s in detail['slots'] if s['active']]
            selected = []
            for slot in active:
                choice = choices.get(slot['id'],{})
                candidate = candidates.get(choice.get('selected_id'))
                if allow_existing and not choice.get('redo') and not candidate and slot['adopted_version_id']:
                    continue
                if not candidate or candidate['slot_id'] != slot['id'] or choice.get('redo'):
                    raise ValueError('请先完成并审核全部图片，仍有未生成或需重做的图片。')
                path = self.library.paths([candidate['asset_id']])[0]
                if sha(path) != candidate['sha256']:
                    raise ValueError('候选图片文件已变化。')
                selected.append(candidate)
            def change(c,draft):
                self.guard(c,batch,idle=True)
                live_choices={v['slot_id']:v for v in rows(c,'SELECT * FROM codex_image_choices WHERE batch_id=?',(key,))}
                if live_choices!=choices:raise ValueError('图片选择已变化，请重新审核。')
                if approve_copy is not None:
                    approve_copy(c)
                for value in selected:
                    version = value['adopted_version']
                    if not version:
                        version = uuid4().hex
                        c.execute('INSERT INTO image_versions VALUES (?,?,?,?,?)',(version,value['slot_id'],value['asset_id'],now(),'Codex AI 成品'))
                        c.execute('UPDATE codex_image_candidates SET adopted_version=? WHERE id=?',(version,value['id']))
                    current=c.execute('SELECT adopted_version_id FROM image_slots WHERE id=?',(value['slot_id'],)).fetchone()[0]
                    if not content_audits.derived(c,value['slot_id'],current,version):
                        c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?',(version,value['slot_id']))
                content_audits.confirm(c,batch['draft_id'],'image')
                checkpoint = {item['slot']: item for item in json.loads(batch['media'])}
                for slot in content_audits.media(c,batch['draft_id']):
                    checkpoint[slot['id']]['version'] = slot['adopted_version_id']
                c.execute('UPDATE codex_batches SET media=? WHERE id=?',(encode(list(checkpoint.values())),key))
            self.production._edit(batch['track_id'],batch['draft_id'],detail['draft']['revision'],
                                  '审核采用 Codex 全部图片', change, after_save=after_save)

    def approve_all(self, track, draft, copy_revision, image_revision, *, batch=None, candidate=None,
                    confirm_copy=False, confirm_images=False, adopt_images=False, after_save):
        """Commit both audit decisions and the local-queue entry together."""
        from .content_progress import ContentProgress
        progress = ContentProgress(self.library)
        with self.library.lock:
            if candidate:
                approve_copy = self._copy_adoption(batch, candidate)
            elif confirm_copy:
                def approve_copy(c):
                    progress.confirm_in_transaction(c, track, draft, 'copy', copy_revision)
            else:
                approve_copy = None
            if adopt_images:
                self.adopt_images(batch, allow_existing=True, approve_copy=approve_copy, after_save=after_save)
                return

            def save(c):
                c.execute('BEGIN IMMEDIATE')
                if approve_copy is not None:
                    approve_copy(c)
                if confirm_images:
                    progress.confirm_in_transaction(c, track, draft, 'image', image_revision)
                after_save(c)

            self.db.submit(save).result()
