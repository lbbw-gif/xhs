"""Single-account, pre-submit filling. This module never publishes a note."""
import json
from pathlib import Path
from uuid import uuid4

from .integrations.bitbrowser import BitBrowser
from .library import encode, now
from .review import Review
from .storage import write_json


class FillError(ValueError):
    """A safe message which may be shown to the user (no raw browser errors)."""


class BrowserSettings:
    def __init__(self, root): self.path = Path(root) / 'browser-settings.json'

    def load(self):
        return json.loads(self.path.read_text('utf-8')) if self.path.exists() else {
            'base_url': 'http://127.0.0.1:54345', 'profile_id': '', 'sequence': '',
            'account_id': '', 'account_name': ''}

    def save(self, value):
        BitBrowser(value['base_url'])
        if not value.get('profile_id') or not value.get('account_id'):
            raise FillError('请连接所选环境并确认实际账号后保存。')
        write_json(self.path, {k: value[k] for k in
                   ('base_url', 'profile_id', 'sequence', 'account_id', 'account_name')})


class BrowserFill:
    def __init__(self, library): self.library = library; self.db = library.db

    def _current(self, c, track, key):
        if not c.execute('SELECT 1 FROM publication_queue WHERE draft_id=?', (key,)).fetchone():
            raise FillError('请先将当前任务加入本次清单。')
        if c.execute("SELECT 1 FROM publication_records WHERE draft_id=? AND state='uncertain'", (key,)).fetchone():
            raise FillError('本篇有待核实的发布记录，请先核实，避免重复填写。')
        if c.execute("SELECT 1 FROM image_jobs WHERE draft_id=? AND state IN ('queued','running')", (key,)).fetchone():
            raise FillError('本篇图片仍在处理，请等待完成。')
        snapshot = Review._snapshot(c, track, key)
        if not snapshot['product']['external_id'].strip(): raise FillError('缺少商品 ID。')
        if not all(snapshot['copy'][f].strip() for f in ('title', 'body')):
            raise FillError('请先保存完整的标题和正文。')
        if not snapshot['images']: raise FillError('请至少保留一张成品图片。')
        if any(not image['version_id'] for image in snapshot['images']):
            raise FillError('仍有参考图片未替换为成品，请先导入或处理。')
        return snapshot

    def files(self, snapshot):
        from PIL import Image
        from io import BytesIO
        import mimetypes
        files = []
        for i, item in enumerate(snapshot['images'], 1):
            try:
                path = (self.library.root / item['path']).resolve()
                if not path.is_relative_to(self.library.root.resolve()): raise ValueError()
                content = path.read_bytes()
                import hashlib
                if hashlib.sha256(content).hexdigest() != item['sha256']: raise ValueError()
                with Image.open(BytesIO(content)) as picture: picture.verify()
                files.append({'name': f'{i:02d}{path.suffix}', 'mimeType': mimetypes.guess_type(path.name)[0] or 'application/octet-stream',
                              'buffer': content, 'source_path': str(path)})
            except Exception as exc:
                raise FillError(f'第 {i} 张图片缺失、损坏或内容已变化。') from exc
        return files

    def prepare(self, track, key, account):
        def work(c):
            c.execute('BEGIN IMMEDIATE')
            return self._prepare(c, track, key, account)
        return self.db.submit(work).result()

    def _prepare(self, c, track, key, account, *, plan_item_id=None):
        BitBrowser(account['base_url'])
        if not account.get('profile_id') or (account.get('identity_mode') != 'window' and not account.get('account_id')):
            raise FillError('请先连接并保存发布账号。')
        from .publication_plans import assert_execution_allowed
        assert_execution_allowed(c, key, account, plan_item_id)
        if c.execute("SELECT 1 FROM browser_fill_attempts WHERE state='running'").fetchone():
            raise FillError('已有一篇正在填写，请等待结束。')
        if c.execute("SELECT 1 FROM publication_records WHERE draft_id=? AND state='succeeded'", (key,)).fetchone():
            raise FillError('此任务已经发布，不重复提交。')
        snapshot = self._current(c, track, key)
        from .integrations.xhs_page import validate_content
        validate_content(snapshot)
        self.files(snapshot)
        snapshot['account'] = dict(account)
        identity = uuid4().hex
        c.execute('INSERT INTO browser_fill_attempts VALUES (?,?,?,?,?,?,?,?,?)',
                  (identity, key, encode(snapshot), 'running', '准备检查', '【本地模拟】' if account.get('simulation') else '', '{}', now(), now()))
        return {'id': identity, 'snapshot': snapshot}

    def unchanged(self, snapshot):
        def check(c):
            try: current = self._current(c, snapshot['track_id'], snapshot['draft_id'])
            except ValueError: return False
            return current == {k: v for k, v in snapshot.items() if k != 'account'}
        return self.db.submit(check).result()

    def update(self, identity, state, stage, message='', evidence=None):
        self.db.submit(lambda c: c.execute('''UPDATE browser_fill_attempts SET state=?,stage=?,message=?,evidence=?,updated=?
            WHERE id=? AND state='running' ''', (state, stage, message, encode(evidence or {}), now(), identity))).result()

    def run(self, attempt, adapter, stop, progress=lambda message: None):
        snapshot = attempt['snapshot']; identity = attempt['id']; stage = '准备检查'
        simulated = snapshot['account'].get('simulation', False)
        def update(state, stage, message='', evidence=None):
            if simulated:
                message = '【本地模拟】' + message
                evidence = {**(evidence or {}), 'simulation': True}
            self.update(identity, state, stage, message, evidence)
        def claim(c):
            return c.execute("UPDATE browser_fill_attempts SET stage='连接窗口' WHERE id=? AND state='running' AND stage='准备检查'",
                             (identity,)).rowcount == 1
        if not self.db.submit(claim).result(): return '本次填写已启动或结束，未重复执行。'
        def checkpoint(value):
            nonlocal stage
            stage = value
            if stop.is_set(): raise FillError('已停止填写，请检查浏览器中已填写的内容。')
            if not self.unchanged(snapshot): raise FillError('任务图文、商品或清单已变化；已停止，请检查浏览器内容。')
            update('running', stage); progress(('本地模拟 · ' if simulated else '') + stage)
        page = None
        try:
            checkpoint('连接窗口')
            with adapter.connect(snapshot['account']) as page:
                if hasattr(page, 'set_checkpoint'): page.set_checkpoint(checkpoint)
                checkpoint('检查页面')
                status = page.inspect()
                if snapshot['account'].get('identity_mode') != 'window' and status.get('account_id') != snapshot['account']['account_id']:
                    raise FillError('浏览器账号与所选账号不一致，未填写。')
                self.fill_page(page, attempt, status, checkpoint)
                checkpoint('回读核对'); evidence = page.verify(snapshot)
                if not evidence.get('verified'): raise FillError('页面内容未通过回读核对，请在浏览器检查；未发布。')
                result = self.complete(page, attempt, checkpoint, update, stop)
                if result is not None:
                    return result
                checkpoint('已填写')
                message = '模拟填写完成；未发布。' if simulated else '已填写，待浏览器检查；未发布。'
                update('filled', '已填写', message, evidence)
                return message
        except Exception as exc:
            changed = not self.unchanged(snapshot)
            message = str(exc) if isinstance(exc, FillError) else '浏览器操作未完成，请检查连接及页面已有内容；未自动重试。'
            state = 'stale' if changed else ('interrupted' if stop.is_set() else 'failed')
            update(state, stage, message,
                        {'product_search': getattr(page, 'product_diagnostics', []),
                         'failure_scope':getattr(exc,'failure_scope',
                             'item' if changed else 'window' if isinstance(exc,FillError) and stage in ('连接窗口','检查页面')
                             else 'item' if isinstance(exc,FillError) else 'system')})
            return message

    def complete(self, page, attempt, checkpoint, update, stop):
        """The developer fill-only path stops here; publishing overrides this hook."""
        return None

    def fill_page(self, page, attempt, status, checkpoint):
        snapshot = attempt['snapshot']
        if not status.get('empty'): raise FillError('页面已有未提交内容，请先在浏览器中处理，未覆盖。')
        if not status.get('ready'): raise FillError('当前页面不支持完整图文与商品填写，请检查登录及页面。')
        checkpoint('上传图片'); page.upload(self.files(snapshot))
        checkpoint('填写文案'); page.fill_copy(dict(snapshot['copy']))
        checkpoint('挂载商品'); page.attach_product(dict(snapshot['product']))

    def history(self, track, key):
        return self.library.query('''SELECT a.* FROM browser_fill_attempts a JOIN drafts d ON d.id=a.draft_id
            WHERE d.track_id=? AND d.id=? ORDER BY a.rowid DESC''', (track, key))
