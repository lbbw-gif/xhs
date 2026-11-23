"""Persistent, single-note file handoffs. No AI or browser calls."""
import json
import shutil
from pathlib import Path, PureWindowsPath
from uuid import uuid4
from PIL import Image
from .library import encode, now, rows, sha
from .storage import write_json
from .production import Production
from .importers import ImageInput


def install(c):
    # IDs are historical identities, intentionally retained when a draft is deleted.
    c.execute('''CREATE TABLE skill_batches (id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        track_id TEXT NOT NULL, product_id TEXT NOT NULL, request TEXT NOT NULL,
        request_sha TEXT NOT NULL, expected_revision INTEGER NOT NULL, copy_revision INTEGER NOT NULL,
        state TEXT NOT NULL, message TEXT NOT NULL, result_sha TEXT NOT NULL, created TEXT NOT NULL)''')
    c.execute('CREATE INDEX skill_draft ON skill_batches(draft_id)')
    c.execute('''CREATE TABLE skill_attempts (batch_id TEXT NOT NULL REFERENCES skill_batches(id),
        slot_id TEXT NOT NULL, attempt INTEGER NOT NULL, payload TEXT NOT NULL,
        adopted_version TEXT, processing_job TEXT, PRIMARY KEY(batch_id,slot_id,attempt))''')
    c.execute('CREATE TABLE skill_preferences (product_id TEXT PRIMARY KEY, value TEXT NOT NULL)')


def safe_path(root, relative, output=False):
    if not isinstance(relative, str) or not relative or '\\' in relative or ':' in relative:
        raise ValueError('任务包路径无效')
    p = Path(relative)
    if p.is_absolute() or PureWindowsPath(relative).is_absolute() or '..' in p.parts:
        raise ValueError('任务包路径越界')
    if output and (not p.parts or p.parts[0] != 'output'):
        raise ValueError('成品必须位于 output 目录')
    result = (root / p).resolve()
    if not result.is_relative_to(root.resolve()): raise ValueError('任务包路径逃逸')
    return result


def verify_image(path, digest=None):
    if digest is not None and sha(path) != digest: raise ValueError('图片哈希不符')
    with Image.open(path) as im:
        if getattr(im, 'n_frames', 1) != 1: raise ValueError('仅支持静态图片')
        info = (im.width, im.height, im.format)
        if im.format not in ('PNG','JPEG','WEBP','BMP'):raise ValueError('图片格式不支持')
        im.verify()
    return info


def product_matches_request(product, request):
    """Allow only the exact schema-18 reference merge, not arbitrary product edits."""
    original=request['product_snapshot']
    if product==original:return True
    if any(product.get(k)!=v for k,v in original.items() if k not in ('images','specs')):return False
    if set(product)!=set(original):return False
    try:
        old=json.loads(original['images']);current=json.loads(product['images'])
        expected=list(dict.fromkeys(old+[r['sha256'] for r in request['references'] if r['role']=='product']))
        return current==expected and product['specs']==(original['specs'] or request.get('product_size',''))
    except (KeyError,TypeError,ValueError):return False


def batch_matches_media(batch, detail):
    """Order-only revisions preserve slot identity, including revisions from old EXEs.

    Keep the immutable request and the batch's adoption checkpoint unchanged.
    Any missing revision or edit other than reorder still invalidates the batch.
    """
    if not batch or not detail:return False
    draft=detail['draft'];request=json.loads(batch['request'])
    if (draft['id']!=batch['draft_id'] or draft['track_id']!=batch['track_id']
            or draft['product_id']!=batch['product_id']
            or not product_matches_request(detail['product'],request)):return False
    active=[s['id'] for s in detail['slots'] if s['active']]
    targets=[t['slot_id'] for t in request['targets']]
    if len(active)!=len(targets) or set(active)!=set(targets):return False
    expected=batch['expected_revision'];current=draft['revision']
    if current==expected:return True
    if current<expected:return False
    history=[r for r in detail['revisions'] if expected<r['revision']<=current]
    return (len(history)==current-expected
            and {r['revision'] for r in history}==set(range(expected+1,current+1))
            and all(r['reason']=='调整图片顺序 / 首图' for r in history))


class SkillJobs:
    def __init__(self, library):
        self.library = library
        self.db = library.db
        self.production = Production(library)
        self.root = library.root / 'skill-jobs'

    def directory(self, batch):
        key = batch['id'] if isinstance(batch, dict) else batch
        if not isinstance(key, str) or not key or any(ch not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for ch in key):
            raise ValueError('批次编号无效')
        return safe_path(self.library.root, 'skill-jobs/' + key)

    def batches(self, draft=None):
        return self.library.query('SELECT * FROM skill_batches'+(' WHERE draft_id=?' if draft else '')+' ORDER BY rowid DESC', (draft,) if draft else ())

    def batch(self, key):
        found = self.library.query('SELECT * FROM skill_batches WHERE id=?', (key,))
        if not found: raise ValueError('未登记的任务包')
        return found[0]

    def preferences(self, product):
        found = self.library.query('SELECT value FROM skill_preferences WHERE product_id=?', (product,))
        value=json.loads(found[0]['value']) if found else {}
        for role in ('product','wearing'):
            if role+'_assets' in value:value[role+'_paths']=list(map(str,self.library.paths(value.pop(role+'_assets'))))
        record=self.library.query('SELECT images,specs FROM products WHERE id=?',(product,))
        from . import manual_notes
        if record and not manual_notes.ENABLED:
            value['product_paths']=list(map(str,self.library.paths(json.loads(record[0]['images']))))
            value['product_size']=record[0]['specs']
            if not value['product_paths']:
                from .qianfan_products import selected
                chosen = selected(self.library, product)
                value['product_paths'] = list(map(str, self.library.paths([item['asset'] for item in chosen if item['role'] == 'product'])))
                if not value.get('wearing_paths'):
                    value['wearing_paths'] = list(map(str, self.library.paths([item['asset'] for item in chosen if item['role'] == 'wearing'])))
        return value

    def save_references(self, track, product_id, config):
        with self.library.lock:
            product=self.library.query('SELECT * FROM products WHERE id=? AND track_id=?',(product_id,track))
            if not product: raise ValueError('商品不属于当前赛道。')
            product=product[0]
            assets={role:[self.library.stage_asset(ImageInput(str(p))) for p in config.get(role+'_paths',[])] for role in ('product','wearing')}
            prefs={'wearing_assets':[a['id'] for a in assets['wearing']], 'instructions':config.get('instructions','')}
            from . import manual_notes
            if manual_notes.ENABLED:
                prefs.update(product_assets=[a['id'] for a in assets['product']],product_size=config.get('product_size',''))
            def save(c):
                current=rows(c,'SELECT * FROM products WHERE id=? AND track_id=?',(product_id,track))
                if not current or current[0]!=product: raise ValueError('商品已变化，请重新打开后保存。')
                self.library.register(c,assets['product']+assets['wearing'])
                images=encode([a['id'] for a in assets['product']]);specs=config.get('product_size',product['specs'])
                if not manual_notes.ENABLED and (images!=product['images'] or specs!=product['specs']):
                    c.execute('UPDATE products SET images=?,specs=?,updated=? WHERE id=?',
                        (images,specs,now(),product_id))
                c.execute('INSERT OR REPLACE INTO skill_preferences VALUES (?,?)',(product_id,encode(prefs)))
            self.db.submit(save).result()

    def prepare(self, track, draft, config):
        with self.library.lock:
            detail = self.production.detail(track, draft)
            product = detail['product']; slots = [s for s in detail['slots'] if s['active']]
            config={**self.preferences(product['id']),**config}
            if not slots: raise ValueError('当前笔记没有图片')
            references = config.get('product_paths', detail['product_paths'])
            from . import manual_notes
            if manual_notes.ENABLED:
                if not config.get('instructions','').strip():raise ValueError('请填写本次参考图修改或生成要求。')
            elif not references: raise ValueError('请补充商品参考图')
            if 'product_paths' in config:
                self.save_references(track,product['id'],config)
                detail=self.production.detail(track,draft);product=detail['product']
            key = uuid4().hex; directory = self.directory(key)
            directory.mkdir(parents=True); (directory/'input').mkdir(); (directory/'output').mkdir()
            def copy(path, label):
                path = Path(path); verify_image(path)
                target = directory/'input'/(label+path.suffix.lower())
                shutil.copyfile(path, target)
                if sha(path) != sha(target): raise ValueError('素材复制校验失败')
                return {'path': target.relative_to(directory).as_posix(), 'sha256': sha(target)}
            refs = [{'role':'product', **copy(p, f'product-{i}')} for i,p in enumerate(references)]
            refs += [{'role':'wearing', **copy(p, f'wearing-{i}')} for i,p in enumerate(config.get('wearing_paths', []))]
            request = {'protocol_version':1, 'execution_lock_required':True, 'batch_id':key,
                'draft_id':draft, 'product_id':product['id'], 'draft_revision':detail['draft']['revision'],
                'instructions':config.get('instructions',''), 'product_size':config.get('product_size',''),
                'references':refs, 'targets':[{'slot_id':s['id'], 'position':i+1,
                    'source_version':s['adopted_version_id'], **copy(s['path'], s['id'])} for i,s in enumerate(slots)],
                'product_snapshot':product}
            if manual_notes.ENABLED:
                request['workflow']='reference_image_edit'
                request['publication_mode']='manual_no_product'
            write_json(directory/'request.json', request)
            reference_assets=[(ref['role'],self.library.stage_asset(ImageInput(str(directory/ref['path'])))) for ref in refs]
            preferences={'instructions':config.get('instructions',''), 'wearing_assets':[asset['id'] for r,asset in reference_assets if r=='wearing']}
            if manual_notes.ENABLED:
                preferences.update(product_assets=[asset['id'] for r,asset in reference_assets if r=='product'],product_size=config.get('product_size',''))
            copy_revision = self.library.query('SELECT revision FROM copy_drafts WHERE draft_id=?',(draft,))[0]['revision']
            def save(c):
                self.library.register(c,[asset for _,asset in reference_assets])
                c.execute('INSERT INTO skill_batches VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    (key,draft,track,product['id'],encode(request),sha(directory/'request.json'),
                     detail['draft']['revision'],copy_revision,'prepared','已准备／等待执行','',now()))
                c.execute('INSERT OR REPLACE INTO skill_preferences VALUES (?,?)',(product['id'],encode(preferences)))
            self.db.submit(save).result()
            return self.batch(key)

    def request(self, batch):
        directory = self.directory(batch)
        if sha(safe_path(directory, 'request.json')) != batch['request_sha']: raise ValueError('请求清单已变化')
        request = json.loads(batch['request'])
        for item in request['references'] + request['targets']:
            verify_image(safe_path(directory,item['path']),item['sha256'])
        return request

    def attempts(self, key):
        return [{**r, 'value':json.loads(r['payload'])} for r in self.library.query(
            'SELECT * FROM skill_attempts WHERE batch_id=? ORDER BY slot_id,attempt DESC',(key,))]

    def receive(self, key, force=False):
        with self.library.lock:
            batch = self.batch(key); directory = self.directory(batch)
            path = safe_path(directory,'result.json')
            if not path.exists(): return False
            digest = sha(path)
            if not force and digest == batch['result_sha']: return False
            request = self.request(batch)
            result = json.loads(path.read_text(encoding='utf-8'))
            if request.get('execution_lock_required') and (not isinstance(result.get('executor_id'),str) or not result['executor_id'].strip()):
                raise ValueError('结果缺少执行者标识，请更新 Skill')
            if result.get('simulated') or result.get('mode') == 'simulation': raise ValueError('模拟结果不能进入正式采用流程')
            for field, expected in [('protocol_version',1),('batch_id',key),('draft_id',batch['draft_id']),('request_sha256',batch['request_sha'])]:
                if result.get(field) != expected: raise ValueError('结果身份或请求哈希不符：'+field)
            if result.get('state') not in ('running','paused','awaiting_review'): raise ValueError('结果状态无效')
            if not isinstance(result.get('message'),str): raise ValueError('缺少进度说明')
            items = result.get('items',[]); ids = [r['slot_id'] for r in items]
            if len(set(ids)) != len(ids) or set(ids) != {t['slot_id'] for t in request['targets']}:
                raise ValueError('未知、重复或缺少图片位置')
            old = {(a['slot_id'],a['attempt']):a for a in self.attempts(key)}
            incoming = {}; outputs = set()
            allowed = ('pending','ready','needs_review','failed','needs_input')
            for item in items:
                if item.get('status') not in allowed: raise ValueError('图片状态无效')
                for number,a in enumerate(item['attempts'],1):
                    if type(a.get('attempt')) is not int or a['attempt'] != number: raise ValueError('尝试编号必须连续递增')
                    if a.get('status') not in allowed or not isinstance(a.get('issues'),list) or any(not isinstance(x,str) for x in a['issues']):
                        raise ValueError('尝试状态或检查说明无效')
                    if a.get('simulated') or a.get('tool') in ('simulation','mock','demo'): raise ValueError('模拟结果不能采用')
                    if a.get('output'):
                        if a['output'] in outputs: raise ValueError('输出文件重复')
                        outputs.add(a['output'])
                        output = safe_path(directory,a['output'],True)
                        if not isinstance(a.get('sha256'),str) or len(a['sha256']) != 64: raise ValueError('缺少图片哈希')
                        info = verify_image(output,a['sha256'])
                        # Compare format names case-insensitively without changing
                        # the manifest payload used for immutable attempt history.
                        declared_format = a.get('format')
                        if not isinstance(declared_format, str) or info != (a.get('width'),a.get('height'),declared_format.upper()):
                            raise ValueError('图片尺寸或格式不符')
                    elif a.get('status') in ('ready','needs_review') or any(a.get(f) is not None for f in ('sha256','width','height','format')):
                        raise ValueError('候选图片缺失或空结果元数据无效')
                    pair = (item['slot_id'],number); payload = encode(a)
                    if pair in old and old[pair]['value'] != a: raise ValueError('已接收尝试被修改')
                    incoming[pair] = payload
            if not set(old).issubset(incoming): raise ValueError('历史尝试被删除')
            if sha(path) != digest: raise ValueError('清单仍在写入，稍后重试')
            def save(c):
                for (slot,number),payload in incoming.items():
                    c.execute('INSERT OR IGNORE INTO skill_attempts VALUES (?,?,?,?,NULL,NULL)',(key,slot,number,payload))
                c.execute('UPDATE skill_batches SET state=?,message=?,result_sha=? WHERE id=?',
                    (result['state'],result['message'],digest,key))
            self.db.submit(save).result()
            return True

    def scan(self, force=False):
        """One worker scans every registered batch; bad writes never erase valid candidates."""
        errors = {}
        for batch in self.batches():
            try: self.receive(batch['id'],force)
            except Exception as exc: errors[batch['id']] = str(exc)
        batches = self.batches()
        return {'batches':batches, 'errors':errors,
                'attempts':{b['id']:self.attempts(b['id']) for b in batches},
                'jobs':{j['id']:j for j in self.library.query('SELECT id,state,message FROM image_jobs')}}

    def instruction(self, key, slots=None, feedback=''):
        batch = self.batch(key)
        detail = self.production.detail(batch['track_id'], batch['draft_id'])
        request = json.loads(batch['request'])
        copy_revision = self.library.query('SELECT revision FROM copy_drafts WHERE draft_id=?', (batch['draft_id'],))[0]['revision']
        if not batch_matches_media(batch,detail) or copy_revision != batch['copy_revision']:
            raise ValueError('当前图文或商品已变化，旧任务包不能继续复制执行指令；请重新准备任务包。')
        text = '$xhs-app-image-assistant\n请处理单篇任务包：'+str(self.directory(batch)/'request.json')
        if request.get('workflow')=='reference_image_edit':
            text += ('\n本批是通用参考图修改/生成任务，不是默认耳饰替换。请以 request.json 的 instructions 为本次用户要求，'
                     '逐张读取 targets 原图；references 仅为可选补充参考，可为空。不要因没有商品图要求补商品，'
                     '不要默认添加/替换耳饰或改变主体。沿用该 Skill 的执行锁、身份核验及 result.json 回传协议；'
                     '每个 slot 对应一张成品，原图保持不变，候选交回应用由用户采用。')
        if slots:
            valid = {t['slot_id'] for t in json.loads(batch['request'])['targets']}
            if not set(slots).issubset(valid) or not feedback.strip(): raise ValueError('请选择问题图并填写重做反馈')
            text += '\n仅重做这些 slot_id：'+', '.join(slots)+'\n反馈：'+feedback
        return text+'\n先按协议取得本批执行锁；逐张执行，不自动重试，不操作正式数据库。'

    def adopt(self, key, selected):
        """Stage files then atomically adopt and record idempotency in the same revision transaction."""
        with self.library.lock:
            batch = self.batch(key)
            request = self.request(batch)
            candidates = {(a['slot_id'],a['attempt']):a for a in self.attempts(key)}
            if not selected or len({s for s,n in selected}) != len(selected): raise ValueError('每个图片位置只能选择一个尝试')
            if any(pair not in candidates for pair in selected): raise ValueError('候选尚未接收')
            pending = [candidates[p] for p in selected if not candidates[p]['adopted_version']]
            if not pending: return []
            detail=self.production.detail(batch['track_id'],batch['draft_id'])
            if not batch_matches_media(batch,detail):
                raise ValueError('当前图片或商品已变化，请重新准备任务包；仅调整顺序不影响采用。')
            staged = []
            for a in pending:
                value = a['value']
                if value['status'] not in ('ready','needs_review') or not value['output']: raise ValueError('此尝试没有可采用的成品')
                path = safe_path(self.directory(batch),value['output'],True)
                verify_image(path,value['sha256'])
                asset=self.library.stage_asset(ImageInput(str(path)))
                if asset['sha256']!=value['sha256']:raise ValueError('采用期间候选文件发生变化')
                staged.append((a,asset))
            def change(c,draft):
                if draft['product_id'] != batch['product_id']: raise ValueError('商品已改变')
                product = rows(c,'SELECT * FROM products WHERE id=?',(batch['product_id'],))[0]
                if not product_matches_request(product, request): raise ValueError('商品资料已变化，请重新打包')
                if c.execute('SELECT revision FROM copy_drafts WHERE draft_id=?',(draft['id'],)).fetchone()[0] != batch['copy_revision']:
                    raise ValueError('笔记文案已变化，请重新打包核对')
                active = rows(c,'SELECT * FROM image_slots WHERE draft_id=? AND active=1 ORDER BY position,rowid',(draft['id'],))
                if len(active)!=len(request['targets']) or {s['id'] for s in active}!={t['slot_id'] for t in request['targets']}:
                    raise ValueError('图片位置已增删，请重新准备任务包')
                for a,asset in staged:
                    slot = self.production._slot(c,draft['id'],a['slot_id'])
                    # The current revision protects staging; only proven reorder history can bridge the batch checkpoint.
                    self.library.register(c,[asset]); version = uuid4().hex
                    c.execute('INSERT INTO image_versions VALUES (?,?,?,?,?)',(version,slot['id'],asset['id'],now(),'Skill AI 成品'))
                    c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?',(version,slot['id']))
                    c.execute('UPDATE skill_attempts SET adopted_version=? WHERE batch_id=? AND slot_id=? AND attempt=?',
                        (version,key,slot['id'],a['attempt']))
                c.execute('UPDATE skill_batches SET expected_revision=? WHERE id=?',(draft['revision']+1,key))
            self.production._edit(batch['track_id'],batch['draft_id'],detail['draft']['revision'],'采用 Skill 成品',change)
            return [a['slot_id'] for a in pending]

    def queue_processing(self, key, selected, settings):
        from .image_processing import ImageProcessing, validate_settings
        settings = validate_settings(settings)
        with self.library.lock:
            batch = self.batch(key); service = ImageProcessing(self.library)
            detail = self.production.detail(batch['track_id'],batch['draft_id'])
            candidates = {(a['slot_id'],a['attempt']):a for a in self.attempts(key)}
            jobs = []; updates = []
            for pair in selected:
                a = candidates[pair]
                if not a['adopted_version']: raise ValueError('请先采用 AI 成品')
                prior = self.library.query('SELECT state FROM image_jobs WHERE id=?',(a['processing_job'],)) if a['processing_job'] else []
                if prior and prior[0]['state'] in ('queued','running','succeeded'): continue
                slot = next(s for s in detail['slots'] if s['id']==a['slot_id'] and s['active'])
                if slot['adopted_version_id'] != a['adopted_version']: raise ValueError('当前图已改变，保留候选，请核对后处理')
                prepared,_ = service._prepare(detail,[slot['id']],settings)
                jobs.extend(prepared); updates.append((prepared[0]['id'],key,*pair))
            if not jobs:return []
            def save(c):
                if c.execute("SELECT 1 FROM image_jobs WHERE state IN ('queued','running')").fetchone(): raise ValueError('已有图片正在处理；AI 成品已保存，可稍后重试处理')
                for job in jobs:
                    job['parameters']['auto_guard'] = service.guard(c,job['draft_id'])
                    job['parameters']['replace_current'] = True
                    c.execute('INSERT INTO image_jobs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                        (job['id'],job['draft_id'],job['slot_id'],job['input_asset'],job['input_version'],None,'queued','等待处理',encode(job['parameters']),now(),now()))
                for update in updates: c.execute('UPDATE skill_attempts SET processing_job=? WHERE batch_id=? AND slot_id=? AND attempt=?',update)
            self.db.submit(save).result()
            return jobs
