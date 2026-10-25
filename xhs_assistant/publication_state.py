"""Local publication snapshots and ownership. No browser integration imports."""
import json
from pathlib import Path
from uuid import uuid4
from .library import encode, now
from .review import Review
from .publication_contracts import content_snapshot
from .publication_settings import freeze_options, validate_options


class FillError(ValueError):
    pass


class PublicationState:
    def __init__(self, library, *, clock=None, draw=None):
        import random
        from .publication_cooldown import utcnow
        self.library = library
        self.db = library.db
        self.clock = clock or utcnow
        self.draw = draw or random.randint

    def _current(self, c, track, key):
        if not c.execute('SELECT 1 FROM publication_queue WHERE draft_id=?', (key,)).fetchone():
            raise FillError('请先将当前任务加入本次清单。')
        if c.execute("SELECT 1 FROM publication_records WHERE draft_id=? AND state IN ('succeeded','uncertain')", (key,)).fetchone():
            raise FillError('本篇已发布或待核实，禁止重复发布。')
        if c.execute("SELECT 1 FROM image_jobs WHERE draft_id=? AND state IN ('queued','running')", (key,)).fetchone():
            raise FillError('本篇图片仍在处理，请等待完成。')
        snapshot = Review._snapshot(c, track, key)
        from .content_audits import require
        require(c,key,self.library.root,clean=True)
        approved = c.execute('SELECT snapshot FROM reviews WHERE draft_id=? AND valid=1', (key,)).fetchone()
        if not approved or json.loads(approved[0]) != snapshot:
            raise FillError('请先完成当前图文的成稿确认，再发布。')
        return snapshot

    def files(self, snapshot):
        from PIL import Image
        from .library import sha
        paths = []
        for index, item in enumerate(snapshot['images'], 1):
            try:
                path = (self.library.root / item['path']).resolve()
                if not path.is_relative_to(self.library.root.resolve()) or sha(path) != item['sha256']:
                    raise ValueError()
                with Image.open(path) as picture:
                    picture.verify()
                paths.append(str(path))
            except Exception as exc:
                raise FillError(f'第 {index} 张图片缺失、损坏或内容已变化。') from exc
        return paths

    def prepare(self, track, key, account):
        def work(c):
            c.execute('BEGIN IMMEDIATE')
            return self._prepare(c, track, key, account)
        return self.db.submit(work).result()

    def _prepare(self, c, track, key, account, *, plan_item_id=None):
        from .publication_plans import assert_execution_allowed
        from .caopanshou_publication import validate_account, task_fields
        validate_account(account)
        from .publication_cooldown import require_available
        bound = c.execute('SELECT 1 FROM track_browser_bindings WHERE track_id=? AND sequence=?', (track,account['sequence'])).fetchone()
        if not account.get('simulation') and not bound:
            raise FillError('发布窗口不属于当前赛道，请重新连接。')
        assert_execution_allowed(c, key, account, plan_item_id)
        require_available(c, self.clock(), plan_item_id=plan_item_id)
        if c.execute("SELECT 1 FROM browser_fill_attempts WHERE state='running'").fetchone():
            raise FillError('已有一篇正在执行，请等待结束。')
        snapshot = self._current(c, track, key)
        snapshot['account'] = dict(account)
        if plan_item_id is None:
            snapshot['publication_options'] = freeze_options(self.library.root, snapshot)
        else:
            planned = c.execute('SELECT snapshot FROM publication_plan_items WHERE id=?', (plan_item_id,)).fetchone()
            options = json.loads(planned[0]).get('publication_options') if planned else None
            if options is None:
                raise FillError('旧计划未冻结绑定商品选项，请重新预览保存计划。')
            snapshot['publication_options'] = validate_options(options)
        task_fields(snapshot, self.files(snapshot))
        identity = uuid4().hex
        from .publication_cooldown import freeze
        freeze(c, identity, track, self.draw, plan_item_id)
        c.execute('INSERT INTO browser_fill_attempts VALUES (?,?,?,?,?,?,?,?,?)',
                  (identity, key, encode(snapshot), 'running', '准备检查', '', '{}', now(), now()))
        return {'id': identity, 'snapshot': snapshot}

    def unchanged(self, snapshot):
        def check(c):
            try:
                return self._current(c, snapshot['track_id'], snapshot['draft_id']) == content_snapshot(snapshot)
            except ValueError:
                return False
        return self.db.submit(check).result()

    def update(self, identity, state, stage, message='', evidence=None):
        self.db.submit(lambda c:c.execute("""UPDATE browser_fill_attempts SET state=?,stage=?,message=?,evidence=?,updated=?
            WHERE id=? AND state='running'""", (state,stage,message,encode(evidence or {}),now(),identity))).result()

    def history(self, track, key):
        return self.library.query('''SELECT a.* FROM browser_fill_attempts a JOIN drafts d ON d.id=a.draft_id
            WHERE d.track_id=? AND d.id=? ORDER BY a.rowid DESC''', (track,key))
