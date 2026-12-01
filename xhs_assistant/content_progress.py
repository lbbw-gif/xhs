"""Persistent production progress, derived from the current business revisions."""
from .library import rows
from .title_policy import count_title
from .copywriting import copy_was_edited


class ContentProgress:
    def __init__(self, library):
        self.library = library

    def state(self, track, key):
        def read(c):
            draft = rows(c, "SELECT * FROM drafts WHERE id=? AND track_id=?", (key, track))
            if not draft:
                raise ValueError('任务不属于当前赛道。')
            copy = rows(c, 'SELECT * FROM copy_drafts WHERE draft_id=?', (key,))[0]
            confirmations = rows(c, 'SELECT * FROM content_confirmations WHERE draft_id=?', (key,))
            confirmation = confirmations[0] if confirmations else {}
            slots = rows(c, """SELECT s.id,s.adopted_version_id,
                EXISTS(SELECT 1 FROM image_jobs j WHERE j.slot_id=s.id AND j.output_version=s.adopted_version_id AND j.state='succeeded') AS processed
                FROM image_slots s WHERE draft_id=? AND active=1 ORDER BY s.position,s.rowid""", (key,))
            reviewed = bool(c.execute('SELECT 1 FROM reviews WHERE draft_id=? AND valid=1', (key,)).fetchone())
            queued = bool(c.execute('SELECT 1 FROM publication_queue WHERE draft_id=?', (key,)).fetchone())
            jobs = rows(c, "SELECT state FROM image_jobs WHERE draft_id=? ORDER BY rowid DESC", (key,))
            copy_ok = bool(copy['title'].strip() and copy['body'].strip() and count_title(copy['title']) <= 20)
            made = sum(bool(s['adopted_version_id']) for s in slots)
            clean = sum(bool(s['processed']) for s in slots)
            total = len(slots)
            edited = copy_was_edited(c, key)
            from .content_audits import status
            audits = status(c, key)
            return dict(copy=audits['copy'],
                copy_edited=edited,
                images=audits['images'],
                clean=bool(total and clean == total), review=reviewed and copy_ok and audits['copy'] and audits['images'],
                copy_valid=copy_ok, total=total, made=made, processed=clean, queued=queued,
                unprocessed=[i for i,s in enumerate(slots,1) if not s['processed']],
                running=any(j['state'] in ('running','queued') for j in jobs),
                copy_revision=copy['revision'], image_revision=draft[0]['revision'])
        return self.library.db.submit(read).result()

    def require_clean(self, track, key):
        self.require_reviewed(track, key, clean=True)
        state = self.state(track, key)
        if not state['total']: raise ValueError('请先采用图片并完成去暗水印，才能进入成稿预览。')
        if state['unprocessed']:
            numbers = '、'.join(map(str,state['unprocessed']))
            raise ValueError('图 '+numbers+' 的当前版本尚未完成去暗水印，不能进入下一步。')
        if state['running']: raise ValueError('图片仍在处理，请等待处理结束后再进入下一步。')
        return state

    def require_reviewed(self, track, key, clean=False):
        from .content_audits import require
        def check(c):
            if not c.execute('SELECT 1 FROM drafts WHERE id=? AND track_id=?',(key,track)).fetchone():
                raise ValueError('任务不属于当前赛道。')
            return require(c,key,self.library.root,clean=clean)
        with self.library.lock:
            return self.library.db.submit(check).result()

    def confirm(self, track, key, kind, revision):
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            self.confirm_in_transaction(c, track, key, kind, revision)
        with self.library.lock:
            self.library.db.submit(save).result()

    def confirm_in_transaction(self, c, track, key, kind, revision):
        if kind not in ('copy', 'image'):
            raise ValueError('未知确认类型')
        draft = rows(c, 'SELECT * FROM drafts WHERE id=? AND track_id=?', (key, track))
        if not draft: raise ValueError('任务不属于当前赛道。')
        if c.execute("SELECT 1 FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id WHERE b.draft_id=? AND r.state IN ('queued','running')",(key,)).fetchone():
            raise ValueError('Codex 正在处理，请等待或停止后审核。')
        value = rows(c, 'SELECT * FROM copy_drafts WHERE draft_id=?', (key,))[0] if kind == 'copy' else draft[0]
        if value['revision'] != revision: raise ValueError('内容已变化，请刷新后重新确认。')
        if kind == 'copy' and (not value['title'].strip() or not value['body'].strip() or count_title(value['title']) > 20):
            raise ValueError('请填写正文以及 20 字以内的标题。')
        if kind == 'image' and not c.execute('SELECT 1 FROM image_slots WHERE draft_id=? AND active=1', (key,)).fetchone():
            raise ValueError('请至少保留一张图片。')
        c.execute('INSERT OR IGNORE INTO content_confirmations(draft_id) VALUES (?)', (key,))
        c.execute(f'UPDATE content_confirmations SET {kind}_revision=? WHERE draft_id=?', (revision, key))
        from .content_audits import confirm, require
        confirm(c,key,kind)
        if kind == 'image':
            require(c,key,self.library.root)
