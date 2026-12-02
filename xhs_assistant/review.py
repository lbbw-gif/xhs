"""Whole-note approvals are immutable snapshots; candidates never alter approvals."""
import json
from uuid import uuid4

from .library import encode, now, rows, sha
from .title_policy import count_title


# Used by task rows and counts. Only explicitly adopted successful output is ready.
STATE_SQL = """CASE
 WHEN EXISTS(SELECT 1 FROM reviews r WHERE r.draft_id=d.id AND r.valid=1) THEN '可用成稿'
 WHEN EXISTS(SELECT 1 FROM reviews r WHERE r.draft_id=d.id) OR (
 EXISTS(SELECT 1 FROM copy_drafts cd WHERE cd.draft_id=d.id AND trim(cd.title)!='' AND trim(cd.body)!='')
 AND EXISTS(SELECT 1 FROM image_slots s WHERE s.draft_id=d.id AND s.active=1)
 AND NOT EXISTS(SELECT 1 FROM image_slots s WHERE s.draft_id=d.id AND s.active=1 AND NOT EXISTS(
 SELECT 1 FROM image_jobs j WHERE j.draft_id=d.id AND j.slot_id=s.id
 AND j.output_version=s.adopted_version_id AND j.state='succeeded'))) THEN '待审核'
 ELSE '制作中' END"""


class Review:
    def __init__(self, library):
        self.library = library
        self.db = library.db

    @staticmethod
    def _snapshot(c, track, key, *, include_audits=True):
        draft = rows(c, 'SELECT * FROM drafts WHERE id=? AND track_id=?', (key, track))
        if not draft: raise ValueError('任务不属于当前赛道。')
        draft = draft[0]
        product = rows(c, 'SELECT * FROM products WHERE id=? AND track_id=?', (draft['product_id'], track))
        if not product: raise ValueError('商品绑定无效。')
        product = {k: v for k, v in product[0].items() if k != 'updated'}
        copy = rows(c, 'SELECT * FROM copy_drafts WHERE draft_id=?', (key,))[0]
        images = rows(c, '''SELECT s.id AS slot_id,s.position,s.adopted_version_id AS version_id,
            coalesce(v.asset_id,s.source_asset_id) AS asset_id,a.path,a.sha256,a.size,
            EXISTS(SELECT 1 FROM image_jobs j WHERE j.draft_id=s.draft_id AND j.slot_id=s.id
                AND j.output_version=v.id AND j.state='succeeded') AS processed
            FROM image_slots s LEFT JOIN image_versions v ON v.id=s.adopted_version_id AND v.slot_id=s.id
            LEFT JOIN assets a ON a.id=coalesce(v.asset_id,s.source_asset_id) WHERE s.draft_id=? AND s.active=1 ORDER BY s.position,s.id''', (key,))
        result = {'draft_id': key, 'track_id': track, 'image_revision': draft['revision'],
                'copy_revision': copy['revision'], 'product': product,
                'copy': {f: copy[f] for f in ('title', 'body', 'topics')}, 'images': images}
        from . import manual_notes
        from .content_audits import status
        if include_audits:
            result['content_audits'] = status(c,key)
        if manual_notes.ENABLED:
            if product['id'] != 'manual-notes:' + track:
                raise ValueError('手动笔记版只处理本版新建的无商品笔记。')
            result['publication_mode'] = 'manual_no_product'
        return result

    def errors(self, snapshot):
        errors = []
        if not all(snapshot.get('content_audits',{}).get(field) for field in ('copy','images')):
            errors.append('请先审核确认当前文案和全部当前图片，两项缺一不可。')
        for field, label in [('title', '标题'), ('body', '正文')]:
            if not snapshot['copy'][field].strip(): errors.append('请填写'+label+'。')
        if count_title(snapshot['copy']['title']) > 20: errors.append('标题不能超过 20 字。')
        if not snapshot['images']: errors.append('请至少保留一张图片。')
        for i, image in enumerate(snapshot['images'], 1):
            if not image['version_id'] or not image['processed']:
                errors.append(f'第 {i} 张图片：当前用图尚无有效处理结果，请处理或选择已有成功版本。')
                continue
            try:
                path = (self.library.root / image['path']).resolve()
                if not path.is_relative_to(self.library.root.resolve()) or sha(path) != image['sha256']:
                    raise ValueError('图片内容已改变')
                from PIL import Image
                with Image.open(path) as picture: picture.verify()
            except Exception:
                errors.append(f'第 {i} 张图片：文件缺失或损坏，请重新导入并处理。')
        return errors

    def preview(self, track, key):
        snapshot = self.db.submit(lambda c: self._snapshot(c, track, key)).result()
        return {'snapshot': snapshot, 'errors': self.errors(snapshot)}

    def approve(self, track, key, expected, *, live_motion=None):
        # The serialized DB transaction compares both revisions and every reviewed value.
        # Hash checks happen within this transaction, so edits cannot slip into approval.
        def save(c):
            live_batch = None
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM image_jobs WHERE draft_id=? AND state IN ('queued','running')", (key,)).fetchone():
                raise ValueError('本篇图片仍在处理，请等待完成或停止后续后再入库。')
            current = self._snapshot(c, track, key)
            from .content_audits import require
            if current != expected: raise ValueError('图文或商品已变化，请查看更新后的内容再完成制作。')
            errors = self.errors(current)
            if errors: raise ValueError('\n'.join(errors))
            require(c,key,self.library.root,clean=True)
            if live_motion is not None:
                from .note_android_live import NoteAndroidLive
                versions = [image['version_id'] for image in current['images']]
                live = NoteAndroidLive(self.library, key)
                if not live.current_files(versions, live_motion, verify=True, connection=c):
                    raise ValueError('请先完成当前图片的安卓 Live 生成并核对成品。')
                live_batch = live.saved_batch()
            c.execute('INSERT OR IGNORE INTO content_confirmations(draft_id) VALUES (?)', (key,))
            c.execute('UPDATE content_confirmations SET copy_revision=? WHERE draft_id=?', (current['copy_revision'], key))
            existing = rows(c, 'SELECT id FROM reviews WHERE draft_id=? AND valid=1', (key,))
            identity = existing[0]['id'] if existing else uuid4().hex
            if not existing:
                c.execute('INSERT INTO reviews VALUES (?,?,?,?,?,?,1)',
                          (identity, key, current['image_revision'], current['copy_revision'], encode(current), now()))
            if live_batch is not None:
                c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)',
                          ('mobile_live_review:' + identity, encode(live_batch)))
            return identity
        with self.library.lock:
            return self.db.submit(save).result()

    def history(self, track, key):
        return self.library.query('''SELECT r.* FROM reviews r JOIN drafts d ON d.id=r.draft_id
            WHERE d.track_id=? AND d.id=? ORDER BY r.rowid DESC''', (track, key))

    def available(self, track):
        result = self.library.query('''SELECT r.* FROM reviews r JOIN drafts d ON d.id=r.draft_id
            WHERE d.track_id=? AND r.valid=1 ORDER BY r.rowid DESC''', (track,))
        from .content_audits import status
        approved=self.db.submit(lambda c:{r['draft_id']:all(status(c,r['draft_id']).values()) for r in result}).result()
        result=[r for r in result if approved[r['draft_id']]]
        for item in result: item['content'] = json.loads(item['snapshot'])
        return result

    def finish(self, track, key, image_revision, copy_revision, product=None, *, live_motion=''):
        value = self.preview(track, key)
        snapshot = value['snapshot']
        if snapshot['image_revision'] != image_revision or snapshot['copy_revision'] != copy_revision:
            raise ValueError('当前图文已变化，请查看更新后的内容再完成制作。')
        if product is not None and snapshot['product'] != {k: v for k, v in product.items() if k != 'updated'}:
            raise ValueError('商品资料已变化，请重新查看后完成制作。')
        if value['errors']: raise ValueError('\n'.join(value['errors']))
        return self.approve(track, key, snapshot, live_motion=live_motion)
