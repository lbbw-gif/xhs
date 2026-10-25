"""Successful results update unchanged, unreviewed drafts; originals remain available."""
import json
from pathlib import Path
from uuid import uuid4
from PIL import Image
from .library import encode, now, rows, sha
from .importers import ImageInput
from .production import Production
from .integrations.cleaner import run_batch


def default_settings():
    legacy = Path.home() / 'Documents/Codex/2026-09-10/new-chat-2/outputs/ImageMarkCleaner-Windows-x64-v9-updates/ImageMarkCleaner.exe'
    return {'executable': str(legacy) if legacy.is_file() else '', 'intensity': 0.10, 'steps': 50, 'seed': 12345}


def validate_settings(value):
    executable = Path(value['executable'])
    if not executable.is_file() or executable.suffix.lower() != '.exe':
        raise ValueError('请选择已安装的 ImageMarkCleaner.exe')
    if not 0.01 <= float(value['intensity']) <= 1 or type(value['steps']) is not int or not 1 <= value['steps'] <= 200:
        raise ValueError('处理强度或步数无效')
    if value['seed'] is not None and (type(value['seed']) is not int or not 0 <= value['seed'] <= 2147483647):
        raise ValueError('随机种子须为空或 0 至 2147483647 的整数')
    return {k: value[k] for k in ('executable', 'intensity', 'steps', 'seed')}


class ImageProcessing:
    AUTO_REASON = '处理成功自动更新当前图片'

    @classmethod
    def guard(cls, c, draft):
        manual = c.execute('SELECT coalesce(max(revision),0) FROM draft_revisions WHERE draft_id=? AND reason!=?',
                           (draft, cls.AUTO_REASON)).fetchone()[0]
        reviews = c.execute('SELECT count(*),coalesce(max(valid),0) FROM reviews WHERE draft_id=?', (draft,)).fetchone()
        return {'manual': manual, 'reviews': reviews[0], 'approved': bool(reviews[1])}

    def __init__(self, library, runner=None):
        self.runner = runner
        self.library = library
        self.production = Production(library)
        self.db = library.db

    def settings(self):
        return {**default_settings(), **json.loads(self.db.get('ctrlregen_settings', '{}'))}

    def save_settings(self, value):
        self.db.set('ctrlregen_settings', encode(validate_settings(value)))

    def jobs(self, track, draft):
        if not self.library.query('SELECT id FROM drafts WHERE id=? AND track_id=?', (draft, track)):
            raise ValueError('制作任务不属于当前赛道。')
        return self.library.query('SELECT * FROM image_jobs WHERE draft_id=? ORDER BY rowid DESC', (draft,))

    def original_input(self, slot):
        """Trace legacy processing chains; never substitute the reference-note image."""
        version = slot['adopted_version_id']; seen = set()
        if version is None:
            return slot['source_asset_id'], None
        while version is not None:
            if version in seen: raise ValueError('原图关联存在循环，请重新导入制作原图')
            seen.add(version)
            found = self.library.query('SELECT * FROM image_versions WHERE id=? AND slot_id=?', (version, slot['id']))
            if not found: raise ValueError('原图版本缺失，请重新导入制作原图')
            item = found[0]
            if item['origin'] != 'CtrlRegen': return item['asset_id'], version
            parents = self.library.query('SELECT * FROM image_jobs WHERE output_version=? AND slot_id=?', (version, slot['id']))
            if len(parents) != 1: raise ValueError('无法确定处理原图，请重新导入制作原图')
            parent = parents[0]; parameters = json.loads(parent['parameters'])
            if parameters.get('original_asset'):
                asset = parameters['original_asset']; root_version = parameters.get('original_version')
                if asset != parent['input_asset']: raise ValueError('原图关联不一致，请重新导入制作原图')
                if root_version:
                    root = self.library.query('SELECT * FROM image_versions WHERE id=? AND slot_id=?', (root_version, slot['id']))
                    if not root or root[0]['asset_id'] != asset or root[0]['origin'] == 'CtrlRegen':
                        raise ValueError('原图版本关联异常，请重新导入制作原图')
                return asset, root_version
            version = parent['input_version']
            if version is None: return parent['input_asset'], None
            prior = self.library.query('SELECT asset_id FROM image_versions WHERE id=? AND slot_id=?', (version,slot['id']))
            if not prior or prior[0]['asset_id'] != parent['input_asset']:
                raise ValueError('历史原图关联缺失，请重新导入制作原图')
        raise ValueError('无法确定制作原图')

    def _prepare(self, detail, slot_ids, settings, reuse=False):
        slots = {s['id']: s for s in detail['slots'] if s['active']}
        if not slot_ids or len(set(slot_ids)) != len(slot_ids) or any(i not in slots for i in slot_ids):
            raise ValueError('请选择当前任务中的图片')
        jobs = []; skipped = 0
        for key in slot_ids:
            slot = slots[key]
            asset, original_version = self.original_input(slot)
            if not asset: raise ValueError('图片没有可处理的输入')
            path = self.library.paths([asset])[0]
            record = self.library.query('SELECT sha256 FROM assets WHERE id=?', (asset,))[0]
            if sha(path) != record['sha256']: raise ValueError('输入图片损坏或已被外部修改')
            with Image.open(path) as im:
                if getattr(im, 'n_frames', 1) != 1: raise ValueError('当前仅支持静态图片')
                im.verify()
            if reuse and self._reusable(slot, asset, settings):
                skipped += 1; continue
            jobs.append({'id': uuid4().hex, 'draft_id': detail['draft']['id'], 'slot_id': key,
                         'input_asset': asset, 'input_version': slot['adopted_version_id'], 'path': str(path),
                         'parameters': {**settings, 'original_asset': asset, 'original_version': original_version}})
        return jobs, skipped

    def _reusable(self, slot, asset, settings):
        prior = self.library.query("SELECT * FROM image_jobs WHERE slot_id=? AND input_asset=? AND state='succeeded' ORDER BY rowid DESC", (slot['id'], asset))
        for job in prior:
            if slot['adopted_version_id'] != job['output_version']: continue
            parameters = json.loads(job['parameters'])
            if any(parameters.get(k) != settings[k] for k in ('executable', 'intensity', 'steps', 'seed')): continue
            found = self.library.query('SELECT a.id,a.sha256 FROM image_versions v JOIN assets a ON a.id=v.asset_id WHERE v.id=? AND v.slot_id=?', (job['output_version'], slot['id']))
            if found:
                try:
                    if sha(self.library.paths([found[0]['id']])[0]) == found[0]['sha256']: return True
                except OSError: pass
        return False

    def _save_queue(self, jobs):
        def save(c):
            if c.execute("SELECT 1 FROM image_jobs WHERE state IN ('queued','running')").fetchone():
                raise ValueError('已有图片批次正在处理，请等待完成')
            for job in jobs:
                from .content_audits import require
                require(c,job['draft_id'],self.library.root)
                job['parameters']['auto_guard'] = self.guard(c, job['draft_id'])
                job['parameters']['replace_current'] = True
                c.execute('INSERT INTO image_jobs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (job['id'], job['draft_id'], job['slot_id'], job['input_asset'], job['input_version'], None,
                     'queued', '等待处理', encode(job['parameters']), now(), now()))
                # Keep partial Skill returns valid when cleaning is started in its own stage.
                c.execute('UPDATE skill_attempts SET processing_job=? WHERE slot_id=? AND adopted_version=?',
                          (job['id'],job['slot_id'],job['parameters'].get('original_version')))
        self.db.submit(save).result()

    def submit(self, track, draft, revision, slot_ids, settings):
        settings = validate_settings(settings)
        with self.library.lock:
            detail = self.production.detail(track, draft)
            if detail['draft']['revision'] != revision: raise ValueError('图片已变化，请重新选择后提交')
            jobs, _ = self._prepare(detail, slot_ids, settings)
            self._save_queue(jobs)
            return jobs

    def submit_adopted(self, track, draft, revision, slot_ids, settings, reuse=True):
        """Queue selected adopted products, always tracing back before CtrlRegen."""
        settings = validate_settings(settings)
        with self.library.lock:
            detail = self.production.detail(track, draft)
            if detail['draft']['revision'] != revision: raise ValueError('图片已变化，请重新核对后提交。')
            allowed = {s['id'] for s in detail['slots'] if s['active'] and s['adopted_version_id']}
            if not slot_ids or any(key not in allowed for key in slot_ids):
                raise ValueError('请勾选已采用的 AI 成品，不处理参考图。')
            for slot in detail['slots']:
                if slot['id'] in slot_ids and self.original_input(slot)[1] is None:
                    raise ValueError('此图片没有可追溯的 AI 成品，请先采用或导入成品。')
            jobs, skipped = self._prepare(detail, slot_ids, settings, reuse=reuse)
            self._save_queue(jobs)
            return {'jobs': jobs, 'skipped': skipped}

    def submit_confirmed(self, track, draft, revision, settings):
        """Only process adopted products; step confirmation never authorizes raw references."""
        settings = validate_settings(settings)
        with self.library.lock:
            detail = self.production.detail(track, draft)
            if detail['draft']['revision'] != revision: raise ValueError('图片已变化，请重新核对后提交。')
            slots = [s['id'] for s in detail['slots'] if s['active'] and s['adopted_version_id']]
            if not slots: raise ValueError('请先在“图片制作”中采用 AI 成品，再去除暗水印；不会处理未替换的参考图。')
            jobs, skipped = self._prepare(detail, slots, settings, reuse=True)
            self._save_queue(jobs)
            return {'jobs': jobs, 'skipped': skipped}

    def submit_checked(self, track, product, draft_ids, settings):
        """Snapshot and validate every checked draft before inserting any queued job."""
        settings = validate_settings(settings)
        if not draft_ids or len(set(draft_ids)) != len(draft_ids): raise ValueError('请勾选需要处理的任务')
        with self.library.lock:
            jobs = []; skipped = 0
            for draft in draft_ids:
                detail = self.production.detail(track, draft)
                if detail['draft']['product_id'] != product: raise ValueError('勾选任务不属于当前商品，请重新勾选')
                slots = [s['id'] for s in detail['slots'] if s['active']]
                if not slots: continue
                prepared, reused = self._prepare(detail, slots, settings, reuse=True)
                jobs.extend(prepared); skipped += reused
            self._save_queue(jobs)
            return {'jobs': jobs, 'skipped': skipped}

    def task_states(self, draft_ids):
        result = []
        for offset in range(0, len(draft_ids), 900):
            batch = draft_ids[offset:offset+900]
            result.extend(self.library.query("""SELECT j.draft_id,j.state FROM image_jobs j
                JOIN image_slots s ON s.id=j.slot_id AND s.active=1
                WHERE j.draft_id IN ("""+','.join('?' for _ in batch)+""")
                AND j.rowid=(SELECT max(k.rowid) FROM image_jobs k WHERE k.slot_id=j.slot_id)
                AND (j.state IN ('queued','running') OR s.adopted_version_id=j.output_version
                     OR (s.adopted_version_id IS j.input_version
                         AND (s.adopted_version_id IS NOT NULL OR s.source_asset_id=j.input_asset)))""", batch))
        return result

    def queue_status(self, ids):
        result = []
        for offset in range(0, len(ids), 900):
            batch = ids[offset:offset+900]
            result.extend(self.library.query('SELECT id,draft_id,slot_id,state,message FROM image_jobs WHERE id IN ('+','.join('?' for _ in batch)+')', batch))
        return result

    def _state(self, key, state, message):
        self.db.submit(lambda c: c.execute('UPDATE image_jobs SET state=?,message=?,updated=? WHERE id=?',
                                          (state, message, now(), key))).result()

    def run(self, jobs, settings, notify=lambda: None, runner=None):
        runner = runner or self.runner or run_batch
        directory = self.library.root / 'jobs' / ('ctrlregen-' + uuid4().hex)
        requests = [{'task_id': j['id'], 'input_path': j['path'], 'output_dir': str(directory/'output'/j['id']),
                     'mode': 'ctrlregen', 'score_synthid': False, 'generate_report': False,
                     'parameters': {k: settings[k] for k in ('intensity', 'steps', 'seed')}} for j in jobs]
        pending = {j['id'] for j in jobs}
        def event(e):
            key = e['task_id']
            if e['event'] == 'cancelled':
                if key not in pending: raise ValueError('停止记录不匹配')
                self._state(key, 'cancelled', '已停止，尚未开始处理'); pending.remove(key); notify(); return
            if e['event'] == 'stage':
                if key in pending: self._state(key, 'running', e.get('message', '处理中')); notify()
                return
            if key not in pending: raise ValueError('收到重复或未知图片结果')
            result = e['result']
            try:
                if result.get('task_status') != 'succeeded': raise ValueError(result.get('error') or '图片处理未完整成功')
                if result.get('mode') != 'ctrlregen': raise ValueError('返回的图片处理模式不匹配')
                output = Path(result.get('output_path') or '').resolve()
                if not output.is_relative_to((directory/'output'/key).resolve()) or not output.is_file():
                    raise ValueError('处理输出不存在或路径异常')
                with Image.open(output) as im:
                    im.load()
                    if im.format != 'PNG': raise ValueError('处理结果不是有效 PNG')
                self._complete(key, output, result.get('warnings', []))
            except Exception as exc: self._state(key, 'failed', str(exc))
            pending.remove(key); notify()
        try: runner(settings['executable'], requests, directory, event, timeout=3600*max(1,len(jobs)))
        except Exception as exc:
            for key in pending: self._state(key, 'failed', str(exc))
        finally:
            for key in pending:
                found = self.library.query('SELECT state FROM image_jobs WHERE id=?', (key,))[0]
                if found['state'] in ('queued', 'running'): self._state(key, 'failed', '进程未返回完整结果，请手动重试')
            notify()

    def _complete(self, key, output, warnings):
        with self.library.lock:
            asset = self.library.stage_asset(ImageInput(str(output)))
            def save(c):
                job = rows(c, 'SELECT * FROM image_jobs WHERE id=?', (key,))[0]
                if job['state'] not in ('queued', 'running'): return
                self.library.register(c, [asset]); version = uuid4().hex
                c.execute('INSERT INTO image_versions VALUES (?,?,?,?,?)',
                    (version, job['slot_id'], asset['id'], now(), 'CtrlRegen'))
                slot = rows(c, 'SELECT * FROM image_slots WHERE id=?', (job['slot_id'],))[0]
                guard = json.loads(job['parameters']).get('auto_guard')
                current_guard = self.guard(c, job['draft_id'])
                permitted = (guard is not None and
                    (all(guard[k] == current_guard[k] for k in ('manual', 'reviews'))
                     if json.loads(job['parameters']).get('replace_current') else not guard['approved'] and guard == current_guard))
                safe = (permitted
                        and slot['active'] and slot['adopted_version_id'] == job['input_version']
                        and (job['input_version'] is not None or slot['source_asset_id'] == job['input_asset']))
                message = '本次结果未应用：处理期间图片已被修改，请对当前图重新处理。'
                if safe:
                    c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?', (version, slot['id']))
                    c.execute('''UPDATE skill_batches SET expected_revision=expected_revision+1
                        WHERE expected_revision=(SELECT revision FROM drafts WHERE id=?)
                        AND id IN (SELECT batch_id FROM skill_attempts WHERE processing_job=?)''', (job['draft_id'],key))
                    c.execute('UPDATE drafts SET revision=revision+1,updated=? WHERE id=?', (now(), job['draft_id']))
                    self.production._snapshot(c, job['draft_id'], self.AUTO_REASON)
                    message = '已更新当前图片；不满意可调整参数重新处理，原图保留。'
                c.execute("UPDATE image_jobs SET state='succeeded',output_version=?,message=?,updated=? WHERE id=?",
                    (version, message+('；'+'；'.join(warnings) if warnings else ''), now(), key))
            self.db.submit(save).result()

        # A verification error must never turn a saved processing success into a failure.
        try:
            from .provenance import Provenance
            Provenance(self.library).automatic(key)
        except Exception as exc:
            self.library.runtime.logger.error('处理结果已保存；自动检测未排队（%s），请手动补检测。',type(exc).__name__)

    def adopt(self, track, draft, revision, job_id):
        # Compatibility for an explicit repeat on a result already in use: no new revision.
        detail = self.production.detail(track, draft)
        job = next((j for j in self.jobs(track, draft) if j['id'] == job_id), None)
        if job and job['state'] == 'succeeded' and any(s['active'] and s['adopted_version_id'] == job['output_version'] for s in detail['slots']):
            return
        def change(c, _):
            found = rows(c, 'SELECT * FROM image_jobs WHERE id=? AND draft_id=?', (job_id, draft))
            if not found or found[0]['state'] != 'succeeded': raise ValueError('没有可采用的成功结果')
            job = found[0]; slot = self.production._slot(c, draft, job['slot_id'])
            if slot['adopted_version_id'] != job['input_version']:
                raise ValueError('输入图片已改变，此结果仅保留为历史版本，请重新处理当前图')
            if slot['adopted_version_id'] is None and slot['source_asset_id'] != job['input_asset']:
                raise ValueError('参考图片已改变，请重新处理')
            c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?', (job['output_version'], slot['id']))
        self.production._edit(track, draft, revision, '采用 CtrlRegen 处理结果', change)

    def use_ready(self, track, draft, revision):
        """Explicit one-note transition for old pending results; never applied on upgrade."""
        def change(c, _):
            count = 0
            for slot in rows(c, 'SELECT * FROM image_slots WHERE draft_id=? AND active=1', (draft,)):
                jobs = rows(c, "SELECT * FROM image_jobs WHERE slot_id=? AND state='succeeded' ORDER BY rowid DESC", (slot['id'],))
                for job in jobs:
                    if slot['adopted_version_id'] == job['output_version']: break
                    if slot['adopted_version_id'] != job['input_version']: continue
                    if job['input_version'] is None and slot['source_asset_id'] != job['input_asset']: continue
                    asset = rows(c, 'SELECT a.* FROM assets a JOIN image_versions v ON v.asset_id=a.id WHERE v.id=? AND v.slot_id=?', (job['output_version'], slot['id']))
                    if not asset or sha(self.library.root / asset[0]['path']) != asset[0]['sha256']: continue
                    c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?', (job['output_version'], slot['id']))
                    count += 1; break
            if not count: raise ValueError('本篇没有可直接使用的待选结果，当前图片保持不变。')
        self.production._edit(track, draft, revision, '使用本篇已有处理结果', change)
