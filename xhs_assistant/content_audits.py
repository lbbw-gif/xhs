"""Revision-bound explicit approvals shared by every production entry point."""
import json
from pathlib import Path


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS content_audits (draft_id TEXT PRIMARY KEY REFERENCES drafts(id) ON DELETE CASCADE,
        copy_revision INTEGER, copy_product TEXT NOT NULL DEFAULT '', image_snapshot TEXT NOT NULL DEFAULT '')''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS invalidate_review_audits AFTER UPDATE ON content_audits
        WHEN OLD.copy_revision IS NOT NEW.copy_revision OR OLD.copy_product!=NEW.copy_product OR OLD.image_snapshot!=NEW.image_snapshot
        BEGIN UPDATE reviews SET valid=0 WHERE draft_id=NEW.draft_id AND valid=1; END''')
    fields=[v[1] for v in c.execute('PRAGMA table_info(products)') if v[1]!='updated']
    changed=' OR '.join(f'OLD."{field}" IS NOT NEW."{field}"' for field in fields)
    c.execute(f'''CREATE TRIGGER IF NOT EXISTS invalidate_audits_product AFTER UPDATE ON products WHEN {changed}
        BEGIN UPDATE content_audits SET copy_revision=NULL,image_snapshot=''
        WHERE draft_id IN (SELECT id FROM drafts WHERE product_id=NEW.id); END''')


def rows(c, sql, args=()):
    cursor = c.execute(sql, args)
    names = [x[0] for x in cursor.description]
    return [dict(zip(names, value)) for value in cursor.fetchall()]


def media(c, key):
    return rows(c, '''SELECT s.id,s.position,s.source_asset_id,s.adopted_version_id,
        v.asset_id,a.sha256,a.path FROM image_slots s
        LEFT JOIN image_versions v ON v.id=s.adopted_version_id AND v.slot_id=s.id
        LEFT JOIN assets a ON a.id=v.asset_id
        WHERE s.draft_id=? AND s.active=1 ORDER BY s.position,s.rowid''', (key,))


def product(c, key):
    value = rows(c, 'SELECT p.* FROM products p JOIN drafts d ON d.product_id=p.id WHERE d.id=?', (key,))
    return {k: v for k, v in value[0].items() if k != 'updated'} if value else {}


def derived(c, slot, current, approved):
    """Only successful local cleanup lineage can carry an approved version forward."""
    seen = set()
    while current and current != approved and current not in seen:
        seen.add(current)
        parent = c.execute("SELECT input_version FROM image_jobs WHERE slot_id=? AND output_version=? AND state='succeeded' ORDER BY rowid DESC LIMIT 1", (slot, current)).fetchone()
        if not parent:
            return False
        current = parent[0]
    return bool(current and current == approved)


def status(c, key):
    from .title_policy import count_title
    copy = rows(c, 'SELECT * FROM copy_drafts WHERE draft_id=?', (key,))
    audit = rows(c, 'SELECT * FROM content_audits WHERE draft_id=?', (key,))
    copy_ok = bool(copy and audit and audit[0]['copy_revision'] == copy[0]['revision']
                   and audit[0]['copy_product'] and json.loads(audit[0]['copy_product']) == product(c,key)
                   and copy[0]['title'].strip() and copy[0]['body'].strip() and count_title(copy[0]['title']) <= 20)
    current = media(c, key)
    images_ok = False
    if audit and audit[0]['image_snapshot']:
        saved = json.loads(audit[0]['image_snapshot'])
        expected = {image['id']: image for image in saved['images']}
        images_ok = bool(current and saved['product'] == product(c, key) and len(current) == len(expected))
        for after in current:
            before = expected.get(after['id'])
            if (not before or before['source_asset_id'] != after['source_asset_id']
                    or not derived(c, after['id'], after['adopted_version_id'], before['adopted_version_id'])):
                images_ok = False
    # Pending redo is an explicit withdrawal of image approval.
    pending = c.execute('''SELECT 1 FROM codex_image_choices ch JOIN codex_batches b ON b.id=ch.batch_id
        JOIN image_slots s ON s.id=ch.slot_id AND s.draft_id=b.draft_id AND s.active=1
        WHERE b.draft_id=? AND b.active=1 AND ch.redo=1 LIMIT 1''', (key,)).fetchone()
    if pending:
        images_ok = False
    return dict(copy=copy_ok, images=images_ok)


def require(c, key, root=None, clean=False):
    value = status(c, key)
    missing = [label for field, label in (('copy', '当前文案'), ('images', '全部当前图片')) if not value[field]]
    if missing:
        raise ValueError('请先审核确认' + '和'.join(missing) + '；两项均通过后才能进入下一步。')
    if c.execute("SELECT 1 FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id WHERE b.draft_id=? AND r.state IN ('queued','running')", (key,)).fetchone():
        raise ValueError('本篇 Codex 仍在处理，请等待完成或停止后再继续。')
    images = media(c, key)
    pending=[str(i) for i,image in enumerate(images,1) if not c.execute("SELECT 1 FROM image_jobs WHERE slot_id=? AND output_version=? AND state='succeeded'", (image['id'], image['adopted_version_id'])).fetchone()] if clean else []
    if pending:
        raise ValueError('图 '+'、'.join(pending)+' 的当前版本尚未完成去暗水印，不能进入下一步。')
    if root is not None:
        from .library import sha
        from PIL import Image
        for image in images:
            path = (Path(root) / image['path']).resolve()
            if not path.is_relative_to(Path(root).resolve()) or sha(path) != image['sha256']:
                raise ValueError('审核后的图片文件缺失、损坏或内容已变化，请重新核对。')
            with Image.open(path) as picture:
                picture.verify()
    return value


def confirm(c, key, kind):
    c.execute('INSERT OR IGNORE INTO content_audits(draft_id) VALUES (?)', (key,))
    if kind == 'copy':
        revision = c.execute('SELECT revision FROM copy_drafts WHERE draft_id=?', (key,)).fetchone()[0]
        c.execute('UPDATE content_audits SET copy_revision=?,copy_product=? WHERE draft_id=?', (revision,json.dumps(product(c,key),ensure_ascii=False),key))
    else:
        images = media(c, key)
        if not images or any(not x['adopted_version_id'] or not x['asset_id'] for x in images):
            raise ValueError('请先采用或导入全部图片成品，再审核确认图片。')
        snapshot = json.dumps(dict(product=product(c, key), images=images), ensure_ascii=False)
        c.execute('UPDATE content_audits SET image_snapshot=? WHERE draft_id=?', (snapshot, key))


def confirm_copy(c, key, revision):
    confirm(c, key, 'copy')
    c.execute('INSERT OR IGNORE INTO content_confirmations(draft_id) VALUES (?)', (key,))
    c.execute('UPDATE content_confirmations SET copy_revision=? WHERE draft_id=?', (revision, key))
