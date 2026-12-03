"""Library services. UI calls are serialized by its worker; DB owns all SQL access."""
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4
from io import BytesIO
from threading import RLock
import hashlib
import json
import os
import sqlite3
import re
import shutil
from contextlib import closing
from zipfile import ZipFile, ZIP_DEFLATED
from PIL import Image
from .importers import ImageInput, preview_notes, preview_products, preview_product_workbook, sha, zip_entries
from .storage import write_json, APP_ID, SCHEMA_VERSION


def now(): return datetime.now(timezone.utc).isoformat()
def encode(value): return json.dumps(value, ensure_ascii=False)

_XHS_NOTE_ID_RE = re.compile(r'^[a-f0-9]{24}$', re.IGNORECASE)
_XHS_LINK_ID_RE = re.compile(r'/(?:explore|discovery/item)/([a-f0-9]{24})(?:[/?#]|$)', re.IGNORECASE)


def _extract_peer_note_id(external_id='', link='', source_key=''):
    for value in (external_id, source_key):
        text = str(value or '').strip()
        if _XHS_NOTE_ID_RE.fullmatch(text):
            return text.lower()
    match = _XHS_LINK_ID_RE.search(str(link or ''))
    return match.group(1).lower() if match else ''

def rows(conn, sql, args=()):
    cursor = conn.execute(sql,args)
    keys = [c[0] for c in cursor.description]
    return [dict(zip(keys,r)) for r in cursor.fetchall()]


class Library:
    def __init__(self, runtime):
        self.runtime = runtime
        self.db = runtime.db
        self.root = runtime.root
        self.lock = RLock()

    def query(self, sql, args=()): return self.db.submit(lambda c: rows(c,sql,args)).result()

    def overview(self):
        return {'shop':self.query('SELECT * FROM shops')[0],
                'tracks':self.track_overview()}

    def track_overview(self):
        return self.query('''SELECT t.*,
            (SELECT count(*) FROM products p WHERE p.track_id=t.id) AS products,
            (SELECT count(*) FROM notes n WHERE n.track_id=t.id) AS notes,
            (SELECT count(*) FROM drafts d WHERE d.track_id=t.id) AS tasks
            FROM tracks t ORDER BY t.name''')

    def delete_track(self, track):
        def delete(c):
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM tracks WHERE id=?',(track,)).fetchone():
                raise ValueError('赛道不存在，请刷新后重试。')
            counts=[(label,c.execute(f'SELECT count(*) FROM {table} WHERE track_id=?',(track,)).fetchone()[0])
                    for table,label in (('products','商品'),('notes','对标笔记'),('drafts','任务'))]
            if any(count for _,count in counts):
                raise ValueError('该赛道还有'+ '、'.join(f'{count} 条{label}' for label,count in counts if count)+
                                 '，不能删除。请到内容制作删除不需要的任务，再到商品库、对标笔记清理资料。')
            c.execute('DELETE FROM production_plans WHERE track_id=? AND NOT EXISTS '
                      '(SELECT 1 FROM plan_items WHERE plan_id=production_plans.id)',(track,))
            c.execute('DELETE FROM copy_preferences WHERE track_id=?',(track,))
            # A track without drafts can still have empty legacy plans.
            for plan, in c.execute('''SELECT id FROM publication_plans p WHERE track_id=?
                    AND NOT EXISTS (SELECT 1 FROM publication_plan_items WHERE plan_id=p.id)''', (track,)).fetchall():
                c.execute('DELETE FROM publication_execution_owner WHERE plan_id=?', (plan,))
                c.execute('DELETE FROM publication_plan_windows WHERE plan_id=?', (plan,))
                c.execute('DELETE FROM publication_plans WHERE id=?', (plan,))
            c.execute('DELETE FROM track_browser_bindings WHERE track_id=?',(track,))
            c.execute('DELETE FROM excluded_notes WHERE track_id=?',(track,))
            c.execute('DELETE FROM tracks WHERE id=?',(track,))
        with self.lock:self.db.submit(delete).result()

    def save_shop(self, name):
        if not name.strip(): raise ValueError('请输入店铺名称。')
        self.db.submit(lambda c:c.execute('UPDATE shops SET name=?',(name.strip(),))).result()

    def save_track(self, name, track_id=None):
        name = name.strip()
        if not name: raise ValueError('请输入赛道名称。')
        def save(c):
            if track_id:
                if not c.execute('SELECT 1 FROM tracks WHERE id=?',(track_id,)).fetchone(): raise ValueError('赛道不存在。')
                c.execute('UPDATE tracks SET name=? WHERE id=?',(name,track_id))
                return track_id
            key=uuid4().hex
            c.execute('INSERT INTO tracks VALUES (?,?,?)',(key,c.execute('SELECT id FROM shops').fetchone()[0],name))
            return key
        try:
            return self.db.submit(save).result()
        except sqlite3.IntegrityError as exc:
            raise ValueError('当前店铺已有同名赛道，请换一个名称。') from exc

    def require_track(self, track):
        if not self.query('SELECT id FROM tracks WHERE id=?',(track,)): raise ValueError('请先选择赛道。')

    def list_products(self, track):
        return self.query('SELECT * FROM products WHERE track_id=? ORDER BY updated DESC,id',(track,))

    def product_preview_paths(self, product, references=None):
        if references is None:
            references = self.paths(product['images'])
        if references:
            return references
        from .qianfan_products import gallery_paths
        return gallery_paths(self, product['id'])

    def delete_product(self, track, product_id):
        """Remove an unused product and its unreferenced managed images."""
        def delete(c):
            c.execute('BEGIN IMMEDIATE')
            product = c.execute('SELECT images FROM products WHERE id=? AND track_id=?',
                                (product_id, track)).fetchone()
            if product is None:
                raise ValueError('商品不存在或不属于当前赛道。')
            for table, label in (('drafts', '制作任务'),):
                count = c.execute(f'SELECT count(*) FROM {table} WHERE product_id=?',
                                  (product_id,)).fetchone()[0]
                if count:
                    raise ValueError(f'该商品关联 {count} 条{label}，暂不能删除。请到内容制作选择此商品，将任务筛选设为“全部”并清空搜索后查看。')
            plans=[r[0] for r in c.execute('SELECT plan_id FROM plan_items WHERE product_id=?',(product_id,))]
            c.execute('DELETE FROM plan_items WHERE product_id=? AND NOT EXISTS '
                      '(SELECT 1 FROM drafts WHERE item_id=plan_items.id)',(product_id,))
            for plan in plans:
                c.execute('DELETE FROM production_plans WHERE id=? AND NOT EXISTS '
                          '(SELECT 1 FROM plan_items WHERE plan_id=?)',(plan,plan))
            c.execute('DELETE FROM publication_baselines WHERE product_id=?', (product_id,))
            preference = c.execute('SELECT value FROM skill_preferences WHERE product_id=?',
                                   (product_id,)).fetchone()
            settings = json.loads(preference[0]) if preference else {}
            candidates = set(json.loads(product[0]))
            candidates.update(asset for asset, in c.execute(
                'SELECT asset FROM qianfan_product_images WHERE product_id=? AND asset IS NOT NULL', (product_id,)))
            candidates.update(asset for asset, in c.execute(
                'SELECT asset FROM qianfan_product_references WHERE product_id=?', (product_id,)))
            candidates.update(settings.get('product_assets', ()))
            candidates.update(settings.get('wearing_assets', ()))
            c.execute('DELETE FROM skill_preferences WHERE product_id=?', (product_id,))
            c.execute('DELETE FROM products WHERE id=? AND track_id=?', (product_id, track))
            return self.remove_unreferenced_assets(c, candidates)
        with self.lock:
            paths, retained = self.db.submit(delete).result()
            removed, failed = self.unlink_managed_images(paths)
            return removed, retained, failed

    def remove_unreferenced_assets(self, c, candidates):
        if not candidates:
            return [], 0

        shared = {asset for (asset,) in c.execute('''
            SELECT j.value FROM products, json_each(products.images) j
            UNION SELECT j.value FROM note_versions, json_each(note_versions.images) j
            UNION SELECT j.value FROM skill_preferences, json_each(skill_preferences.value, '$.product_assets') j
            UNION SELECT j.value FROM skill_preferences, json_each(skill_preferences.value, '$.wearing_assets') j
            UNION SELECT json_extract(value, '$.model_asset') FROM app_meta WHERE key GLOB 'image_creative:*'
        ''')}
        removable = []
        retained = len(candidates & shared)
        for asset in sorted(candidates - shared):
            record = c.execute('SELECT path,sha256 FROM assets WHERE id=?', (asset,)).fetchone()
            if not record:
                continue
            path = self.root / record[0]
            expected = self.root / 'assets' / asset[:2] / (asset + path.suffix)
            if (asset != record[1] or len(asset) != 64 or any(ch not in '0123456789abcdef' for ch in asset)
                    or path != expected or path.resolve() != expected):
                retained += 1
                continue
            try:
                c.execute('DELETE FROM assets WHERE id=?', (asset,))
            except sqlite3.IntegrityError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY:
                    raise
                retained += 1
            else:
                removable.append(path)
        return removable, retained

    @staticmethod
    def unlink_managed_images(paths):
        removed, failed = 0, []
        for path in paths:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                failed.append(str(path))
            else:
                removed += 1
        return removed, failed

    def list_notes(self, track):
        return self.query('''SELECT n.*,v.title,v.body,v.topics,v.images,v.warnings,v.created,
            (SELECT count(*) FROM note_versions z WHERE z.note_id=n.id) AS versions
            FROM notes n JOIN note_versions v ON v.rowid=(SELECT max(rowid) FROM note_versions WHERE note_id=n.id)
            WHERE n.track_id=? ORDER BY COALESCE((SELECT max(i.rowid) FROM note_versions i
                WHERE i.note_id=n.id AND i.fingerprint NOT LIKE 'manual:%'),v.rowid) DESC''',(track,))

    @staticmethod
    def _linked_note_tasks(c, keys):
        return rows(c, '''WITH chosen AS (
                SELECT id FROM note_versions WHERE note_id IN (SELECT value FROM json_each(?))
            ), linked AS (
                SELECT id FROM drafts WHERE source_version_id IN (SELECT id FROM chosen)
                UNION SELECT draft_id FROM draft_sources WHERE version_id IN (SELECT id FROM chosen)
            )
            SELECT d.id, COALESCE(cd.title,'') AS title FROM linked
            JOIN drafts d ON d.id=linked.id LEFT JOIN copy_drafts cd ON cd.draft_id=d.id
            ORDER BY d.created,d.id''', (encode(keys),))

    def linked_note_tasks(self, keys):
        return self.db.submit(lambda c:self._linked_note_tasks(c, keys)).result()

    def delete_notes(self, track, keys, *, confirmed_tasks=None):
        """Delete the selected notes and any explicitly confirmed linked task records."""
        keys=list(dict.fromkeys(keys))
        if not keys:raise ValueError('请先勾选对标笔记。')
        def delete(c):
            c.execute('BEGIN IMMEDIATE')
            note_rows = []
            for key in keys:
                row = c.execute(
                    '''SELECT n.id, n.source_key, n.external_id,
                              COALESCE((SELECT v.title FROM note_versions v WHERE v.note_id=n.id ORDER BY v.rowid DESC LIMIT 1), '')
                       FROM notes n WHERE n.id=? AND n.track_id=?''',
                    (key, track),
                ).fetchone()
                if not row:
                    raise ValueError('笔记不存在或不属于当前赛道，请刷新后重试。')
                note_rows.append(row)
            linked = [row['id'] for row in self._linked_note_tasks(c, keys)]
            if confirmed_tasks is None and linked:
                raise ValueError(f'所勾选笔记仍被 {len(linked)} 个任务引用，整批未删除。')
            if confirmed_tasks is not None and set(confirmed_tasks) != set(linked):
                raise ValueError('关联任务已变化，整批未删除。请重新确认删除范围。')
            if linked:
                from .production import Production
                Production(self).delete_task_records(c, track, linked, source_cascade=True)
            stamp = now()
            for key, source_key, external_id, title in note_rows:
                c.execute('DELETE FROM note_versions WHERE note_id=?',(key,))
                c.execute('DELETE FROM notes WHERE id=?',(key,))
                if source_key:
                    c.execute(
                        '''INSERT INTO excluded_notes(track_id, source_key, external_id, title, reason, excluded_at)
                           VALUES (?,?,?,?,?,?)
                           ON CONFLICT(track_id, source_key) DO UPDATE SET
                               external_id=excluded.external_id,
                               title=excluded.title,
                               reason=excluded.reason,
                               excluded_at=excluded.excluded_at''',
                        (track, source_key, external_id or '', title or '', 'deleted', stamp),
                    )
            return len(keys)
        with self.lock:return self.db.submit(delete).result()

    def note_versions(self, note_id):
        return self.query('SELECT * FROM note_versions WHERE note_id=? ORDER BY rowid DESC',(note_id,))

    def note_image_source(self, track, version, asset):
        found = self.query('''SELECT v.id, v.note_id, v.title, v.images FROM note_versions v
            JOIN notes n ON n.id=v.note_id WHERE v.id=? AND n.track_id=?''', (version, track))
        if found and asset in json.loads(found[0]['images']):
            source = found[0]
            return dict(source, position=json.loads(source['images']).index(asset) + 1)
        return None

    @staticmethod
    def _source_material_plan(c, track, note_id, version, fields, assets):
        from .field_sampling import allowed, state
        from .production import Production

        if not fields and not assets:
            raise ValueError('请先勾选要删除的素材。')
        if any(field not in ('title', 'body') or not value.strip() for field, value in fields.items()):
            raise ValueError('只可删除有原文的标题或正文。')
        versions = rows(c, '''SELECT v.id,v.title,v.body,v.images FROM note_versions v
            JOIN notes n ON n.id=v.note_id WHERE n.id=? AND n.track_id=? ORDER BY v.id''', (note_id, track))
        selected = next((item for item in versions if item['id'] == version), None)
        if (not selected or any(selected[field] != value for field, value in fields.items())
                or not assets.issubset(json.loads(selected['images']))):
            raise ValueError('来源素材已变化，请重新查看。')
        affected = {field: [item['id'] for item in versions if item[field] == value]
                    for field, value in fields.items()}
        image_snapshot = {}
        if assets:
            image_snapshot = {item['id']: item['images'] for item in versions
                              if assets.intersection(json.loads(item['images']))}
            affected['images'] = list(image_snapshot)

        candidates = set()
        for field in fields:
            refs = rows(c, '''SELECT d.id, cd.draft_id AS has_copy FROM drafts d
                LEFT JOIN copy_drafts cd ON cd.draft_id=d.id WHERE d.track_id=? AND (
                    json_extract(cd.sources, ?) IN (SELECT value FROM json_each(?))
                    OR (cd.draft_id IS NULL AND d.source_version_id IN (SELECT value FROM json_each(?))))''',
                (track, '$.'+field, encode(affected[field]), encode(affected[field])))
            if any(not row['has_copy'] for row in refs):
                source = dict(selected, sampling=state(c, note_id))
                use_legacy = allowed(source, field)
            else:
                use_legacy = False
            candidates.update(row['id'] for row in refs if row['has_copy'] or use_legacy)
        if assets:
            candidates.update(key for key, in c.execute('''SELECT DISTINCT d.id FROM drafts d
                JOIN note_versions v ON v.id=d.source_version_id JOIN image_slots s ON s.draft_id=d.id
                WHERE d.track_id=? AND v.note_id=? AND s.active=1
                AND s.source_asset_id IN (SELECT value FROM json_each(?))''',
                (track, note_id, encode(sorted(assets)))))
        tasks = [{'id': row['id'], 'title': row['copy_title'] or '', 'revision': row['revision'],
                  'copy_revision': row['copy_revision'], 'category': row['task_category']}
                 for row in Production.draft_records(c, track, draft_ids=sorted(candidates))]
        plan = {'versions': affected, 'tasks': tasks}
        if assets:
            plan.update(assets=sorted(assets), image_snapshot=image_snapshot)
        return plan

    def preview_source_material_removal(self, track, note_id, version, fields, asset=None):
        assets = frozenset((asset,) if isinstance(asset, str) else asset or ())
        return self.db.submit(lambda c: self._source_material_plan(c, track, note_id, version, fields, assets)).result()

    def remove_source_materials(self, track, note_id, version, fields, asset, *, confirmed):
        from .codex_queue import KEY as AI_QUEUE, PENDING as AI_PENDING
        from .local_pipeline_queue import KEY as LOCAL_QUEUE, PENDING as LOCAL_PENDING
        from .mobile_distribution import get_meta
        from .production import Production

        assets = frozenset((asset,) if isinstance(asset, str) else asset or ())

        def remove(c):
            c.execute('BEGIN IMMEDIATE')
            plan = self._source_material_plan(c, track, note_id, version, fields, assets)
            if plan != confirmed:
                raise ValueError('来源素材或关联任务已变化，请重新确认删除范围。')
            tasks = [row['id'] for row in plan['tasks'] if row['category'] == '制作中']
            paths = []
            if tasks:
                for queue, pending in ((AI_QUEUE, AI_PENDING), (LOCAL_QUEUE, LOCAL_PENDING)):
                    items = get_meta(c, queue, {}).get('items', [])
                    if any(item['draft'] in tasks and item['state'] in pending for item in items):
                        raise ValueError('关联任务仍在排队或处理中。请先停止对应任务，再重新确认。')
                paths = Production(self).delete_task_records(c, track, tasks)
            for field, versions in plan['versions'].items():
                for version_id in versions:
                    if field == 'images':
                        images, raw = c.execute('SELECT images,warnings FROM note_versions WHERE id=?',
                                                (version_id,)).fetchone()
                        remaining = [item for item in json.loads(images) if item not in assets]
                        value, warning = encode(remaining), '' if remaining else '无图片，可稍后补充'
                    else:
                        raw, = c.execute('SELECT warnings FROM note_versions WHERE id=?', (version_id,)).fetchone()
                        value, warning = '', '缺标题' if field == 'title' else '缺正文'
                    warnings = json.loads(raw)
                    if warning and warning not in warnings:
                        warnings.append(warning)
                    c.execute(f'UPDATE note_versions SET {field}=?,warnings=? WHERE id=?',
                              (value, encode(warnings), version_id))
            if assets:
                images, _ = self.remove_unreferenced_assets(c, assets)
                paths.extend(images)
            return len(tasks), paths

        with self.lock:
            count, paths = self.db.submit(remove).result()
            _, failed = self.unlink_managed_images(paths)
        return count, bool(failed)

    def sampling_state(self, track, note_id):
        from .field_sampling import state
        def read(c):
            if not c.execute('SELECT 1 FROM notes WHERE id=? AND track_id=?',(note_id,track)).fetchone():
                raise ValueError('笔记不属于当前赛道。')
            return state(c,note_id)
        return self.db.submit(read).result()

    def set_sampling_enabled(self, track, note_id, field, enabled):
        from .field_sampling import state, FIELDS, LABELS
        if field not in FIELDS or type(enabled) is not bool:raise ValueError('随机字段或状态无效。')
        def write(c):
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM notes WHERE id=? AND track_id=?',(note_id,track)).fetchone():
                raise ValueError('笔记不属于当前赛道。')
            current=state(c,note_id)[field]
            if current['enabled']!=enabled:
                c.execute('''INSERT INTO note_field_sampling VALUES (?,?,?,?)
                    ON CONFLICT(note_id,field) DO UPDATE SET enabled=excluded.enabled,revision=excluded.revision''',
                          (note_id,field,int(enabled),current['revision']+1))
                c.execute('INSERT INTO operation_events(created,source,task_id,level,stage,message) VALUES (?,?,?,?,?,?)',
                          (now(),'资料管理',note_id,'信息','随机池管理',LABELS[field]+('已恢复随机。' if enabled else '已移出随机池，原文及已有任务保留。')))
            return state(c,note_id)
        with self.lock:return self.db.submit(write).result()

    def sampling_references(self, track):
        from .field_sampling import state
        def read(c):
            versions=rows(c,'''SELECT v.* FROM notes n JOIN note_versions v ON v.note_id=n.id
                WHERE n.track_id=? AND v.rowid=(SELECT max(rowid) FROM note_versions WHERE note_id=n.id)
                ORDER BY n.rowid DESC''',(track,))
            return [dict(v,sampling=state(c,v['note_id'])) for v in versions]
        return self.db.submit(read).result()

    def save_note(self, track, note_id, expected_version, title, body, topics, link):
        """Append an edited snapshot without changing imported versions or task sources."""
        def write(c):
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM notes WHERE id=? AND track_id=?',(note_id,track)).fetchone():
                raise ValueError('笔记不属于当前赛道。')
            latest=rows(c,'SELECT * FROM note_versions WHERE note_id=? ORDER BY rowid DESC LIMIT 1',(note_id,))[0]
            if latest['id']!=expected_version:raise ValueError('笔记已有新版本，请关闭编辑窗口并刷新后重试。')
            from .topics import canonical_topics
            values=(title,body,canonical_topics(c,track,topics),link)
            if values==tuple(latest[k] for k in ('title','body','topics','link')):return latest['id']
            warnings=[w for w in json.loads(latest['warnings']) if w not in ('缺标题','缺正文')]
            if not title.strip():warnings.append('缺标题')
            if not body.strip():warnings.append('缺正文')
            key=uuid4().hex
            c.execute('INSERT INTO note_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                      (key,note_id,'manual:'+key,*values,latest['images'],encode(warnings),latest['source'],now()))
            from .topics import sync
            sync(c,track)
            return key
        with self.lock:return self.db.submit(write).result()

    def paths(self, asset_ids):
        ids = json.loads(asset_ids) if isinstance(asset_ids,str) else asset_ids
        result=[]
        for key in ids:
            found=self.query('SELECT path FROM assets WHERE id=?',(key,))
            if not found: raise ValueError('素材记录不存在。')
            p=(self.root/found[0]['path']).resolve()
            if not p.is_relative_to((self.root/'assets').resolve()): raise ValueError('素材路径异常。')
            result.append(p)
        return result

    def stage_asset(self, item):
        data=item.read()
        digest=hashlib.sha256(data).hexdigest()
        if item.digest and digest != item.digest: raise ValueError('预览后图片已发生变化，请重新预览：'+item.name)
        with Image.open(BytesIO(data)) as im:
            fmt=im.format
            im.verify()
        suffix={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp','BMP':'.bmp'}.get(fmt)
        if not suffix: raise ValueError('图片格式不支持：'+item.name)
        relative='assets/'+digest[:2]+'/'+digest+suffix
        path=self.root/relative
        path.parent.mkdir(parents=True,exist_ok=True)
        if path.exists():
            if sha(path)!=digest: raise ValueError('受管理素材校验失败：'+relative)
        else:
            temp=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
            with temp.open('xb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
            temp.replace(path)
        return {'id':digest,'path':relative,'sha256':digest,'size':len(data),
                'source':item.location+('!'+item.member if item.member else '')}

    @staticmethod
    def register(c, assets):
        for a in assets:
            c.execute('INSERT OR IGNORE INTO assets VALUES (?,?,?,?,?)',tuple(a[k] for k in ('id','path','sha256','size','source')))

    def save_product(self, track, external_id, name='', features='', specs='', images=(), product_id=None):
        with self.lock:
            self.require_track(track)
            external_id=external_id.strip()
            if not external_id: raise ValueError('商品ID不能为空。')
            existing=self.query('SELECT id FROM products WHERE external_id=?',(external_id,))
            if existing and existing[0]['id']!=product_id: raise ValueError('此商品ID已存在，请编辑已有商品。')
            assets=[]; ids=[]
            for image in images:
                if isinstance(image,ImageInput):
                    asset=self.stage_asset(image); assets.append(asset); ids.append(asset['id'])
                else:
                    self.paths([image]); ids.append(image)
            key=product_id or uuid4().hex
            def save(c):
                if product_id and not c.execute('SELECT 1 FROM products WHERE id=? AND track_id=?',(product_id,track)).fetchone():
                    raise ValueError('商品不属于当前赛道。')
                self.register(c,assets)
                values=(track,external_id,name.strip(),features,specs,encode(ids),now())
                if product_id:
                    c.execute('UPDATE products SET track_id=?,external_id=?,name=?,features=?,specs=?,images=?,updated=? WHERE id=?',values+(key,))
                else:
                    c.execute('INSERT INTO products VALUES (?,?,?,?,?,?,?,?)',(key,)+values)
            self.db.submit(save).result()
            return key

    def preview(self, track, kind, source, attachments=None):
        self.require_track(track)
        items=(preview_notes(source,attachments) if kind=='note' else
               preview_product_workbook(source) if Path(source).is_file() else preview_products(source))
        excluded_map = {}
        peer_dismissed_ids = set()
        if kind == 'note':
            excluded_map = {
                r['source_key']: r
                for r in self.query(
                    'SELECT source_key, reason, excluded_at FROM excluded_notes WHERE track_id=?',
                    (track,),
                )
            }
            peer_dismissed_ids = {
                str(r['note_id']).strip().lower()
                for r in self.query(
                    'SELECT note_id FROM peer_collected_notes WHERE track_id=? AND dismissed=1',
                    (track,),
                )
                if r.get('note_id')
            }
        seen=set()
        for item in items:
            if kind=='product':
                existing=self.query('SELECT p.id,t.name FROM products p JOIN tracks t ON t.id=p.track_id WHERE p.external_id=?',(item.external_id,))
                if existing: item.status='已存在（'+existing[0]['name']+'）'; item.selected=False
                key=item.external_id
            else:
                existing=self.query('SELECT id FROM notes WHERE track_id=? AND source_key=?',(track,item.source_key))
                if existing:
                    note_id=existing[0]['id']
                    fps={r['fingerprint'] for r in self.query('SELECT fingerprint FROM note_versions WHERE note_id=?',(note_id,))}
                    item.existing_note_id=note_id
                    item.existing_fingerprints=fps
                    st=self.sampling_state(track,note_id)
                    item.existing_sampling={f:st[f]['enabled'] for f in ('title','body')}
                    item.status='重复，跳过'
                    item.selected=False
                else:
                    excluded_row = excluded_map.get(item.source_key)
                    peer_id = _extract_peer_note_id(item.external_id, item.link, item.source_key)
                    if excluded_row is not None:
                        item.previously_excluded = True
                        item.excluded_reason = excluded_row.get('reason') or 'import_skipped'
                        item.status = '曾剔除，跳过'
                        item.selected = False
                    elif peer_id and peer_id in peer_dismissed_ids:
                        item.previously_excluded = True
                        item.excluded_reason = 'peer_dismissed'
                        item.status = '曾剔除，跳过'
                        item.selected = False
                key=(item.source_key,item.fingerprint)
            if key in seen: item.status='本批重复'; item.selected=False
            seen.add(key)
        return items

    def import_items(self, track, items):
        with self.lock:
            self.require_track(track)
            report={'added':0,'versions':0,'skipped':0,'excluded':0,'failed':[]}
            imported_source_keys = set()
            for item in items:
                if not item.selected: report['skipped']+=1; continue
                try:
                    if item.kind=='product':
                        self.save_product(track,item.external_id,item.title,images=item.images)
                        report['added']+=1
                        continue
                    existing=self.query('SELECT id FROM notes WHERE track_id=? AND source_key=?',(track,item.source_key))
                    note_id=existing[0]['id'] if existing else uuid4().hex
                    def save_sampling(c):
                        from .field_sampling import state as sampling_state, FIELDS, LABELS
                        sampling=getattr(item,'sampling',None) or {}
                        changed=False
                        if sampling:
                            current=sampling_state(c,note_id)
                            for field in FIELDS:
                                if field in sampling:
                                    enabled=bool(sampling[field])
                                    if current[field]['enabled']!=enabled:
                                        c.execute('''INSERT INTO note_field_sampling VALUES (?,?,?,?)
                                            ON CONFLICT(note_id,field) DO UPDATE SET enabled=excluded.enabled,revision=excluded.revision''',
                                                  (note_id,field,int(enabled),current[field]['revision']+1))
                                        c.execute('INSERT INTO operation_events(created,source,task_id,level,stage,message) VALUES (?,?,?,?,?,?)',
                                                  (now(),'资料管理',note_id,'信息','随机池管理',LABELS[field]+('已恢复随机。' if enabled else '已移出随机池，原文及已有任务保留。')))
                                        changed=True
                        return changed
                    if existing and (
                        item.status in ('重复，跳过', '仅更新随机池')
                        or self.query('SELECT id FROM note_versions WHERE note_id=? AND fingerprint=?',(note_id,item.fingerprint))
                    ):
                        imported_source_keys.add(item.source_key)
                        if item.sampling and self.db.submit(save_sampling).result():
                            report['sampling_updated'] = report.get('sampling_updated', 0) + 1
                        else:
                            report['skipped'] += 1
                        continue
                    assets=[self.stage_asset(i) for i in item.images]
                    def commit(c):
                        from .topics import canonical_topics
                        self.register(c,assets)
                        if not existing: c.execute('INSERT INTO notes VALUES (?,?,?,?)',(note_id,track,item.source_key,item.external_id))
                        c.execute('INSERT INTO note_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                  (uuid4().hex,note_id,item.fingerprint,item.title,item.body,canonical_topics(c,track,item.topics),item.link,
                                   encode([a['id'] for a in assets]),encode(item.warnings),item.source,now()))
                        c.execute('DELETE FROM excluded_notes WHERE track_id=? AND source_key=?', (track, item.source_key))
                        save_sampling(c)
                        from .topics import sync
                        sync(c, track)
                    self.db.submit(commit).result()
                    imported_source_keys.add(item.source_key)
                    report['versions' if existing else 'added']+=1
                except Exception as exc:
                    report['failed'].append({'item':item.external_id or item.title,'error':str(exc)})
            pending_exclusions = []
            seen_excl = set()
            for item in items:
                if (item.kind == 'note'
                        and not item.selected
                        and getattr(item, 'record_exclusion', False)
                        and item.source_key
                        and item.source_key not in imported_source_keys
                        and item.source_key not in seen_excl):
                    seen_excl.add(item.source_key)
                    pending_exclusions.append(item)
            if pending_exclusions:
                def record_excluded(c):
                    c.execute('BEGIN IMMEDIATE')
                    stamp = now()
                    saved = 0
                    for item in pending_exclusions:
                        if c.execute('SELECT 1 FROM notes WHERE track_id=? AND source_key=?', (track, item.source_key)).fetchone():
                            continue
                        c.execute(
                            '''INSERT INTO excluded_notes(track_id, source_key, external_id, title, reason, excluded_at)
                               VALUES (?,?,?,?,?,?)
                               ON CONFLICT(track_id, source_key) DO UPDATE SET
                                   external_id=excluded.external_id,
                                   title=excluded.title,
                                   reason=excluded.reason,
                                   excluded_at=excluded.excluded_at''',
                            (track, item.source_key, item.external_id or '', item.title or '', 'import_skipped', stamp),
                        )
                        saved += 1
                    return saved
                report['excluded'] = self.db.submit(record_excluded).result()
            write_json(self.root/'jobs'/('import-'+uuid4().hex+'.json'),report)
            return report

    def audit_assets(self):
        with self.lock:
            registered=self.query('SELECT path,sha256 FROM assets')
            bad=[]
            for a in registered:
                p=(self.root/a['path']).resolve()
                if not p.is_relative_to((self.root/'assets').resolve()) or not p.is_file() or sha(p)!=a['sha256']: bad.append(a['path'])
            known={a['path'] for a in registered}
            orphan=[p.relative_to(self.root).as_posix() for p in (self.root/'assets').rglob('*') if p.is_file() and p.relative_to(self.root).as_posix() not in known]
            return {'damaged':bad,'unregistered':orphan}

    def backup(self, destination):
        with self.lock:
            destination=Path(destination)
            if destination.exists(): raise ValueError('备份文件已经存在，请使用新名称。')
            check=self.audit_assets()
            if check['damaged']: raise ValueError('素材缺失或损坏，不能生成完整备份：'+str(len(check['damaged'])))
            files=[(a['path'],self.root/a['path']) for a in self.query('SELECT path FROM assets')]
            if self.query("SELECT id FROM codex_rounds WHERE state IN ('queued','running')"):
                raise ValueError('Codex 正在处理，请先停止或等待完成后备份。')
            from .codex_jobs import CodexJobs
            codex=CodexJobs(self)
            codex_directories=[]
            def codex_files(directory):
                if (directory/'execution.lock').exists():raise ValueError('Codex 任务仍有执行锁，请停止并核对后备份。')
                selected=[]
                for p in directory.rglob('*'):
                    if not p.is_file():continue
                    relative=p.relative_to(directory).as_posix()
                    from .skill_jobs import safe_path
                    safe_path(directory,relative)
                    selected.append((p.relative_to(self.root).as_posix(),p))
                return selected
            for batch in self.query('SELECT id,request_sha FROM codex_batches'):
                directory=codex.directory(batch['id'])
                if sha(directory/'request.json')!=batch['request_sha']:raise ValueError('Codex 输入清单哈希不符。')
                codex_directories.append(directory);files.extend(codex_files(directory))
            from .skill_jobs import SkillJobs, safe_path
            skill=SkillJobs(self)
            skill_directories=[]
            def skill_files(directory):
                if (directory/'execution.lock').exists():raise ValueError('Skill 正在执行或遗留执行锁，请确认暂停并释放锁后备份。')
                selected=[]
                for p in directory.rglob('*'):
                    if not p.is_file():continue
                    relative=p.relative_to(directory).as_posix()
                    if relative not in ('request.json','result.json') and not relative.startswith(('input/','output/')):continue
                    safe_path(directory,relative);selected.append((p.relative_to(self.root).as_posix(),p))
                return selected
            for batch in skill.batches():
                directory=skill.directory(batch)
                skill.request(batch)
                skill_directories.append(directory)
                files.extend(skill_files(directory))
            staging=self.root/'cache'/('backup-'+uuid4().hex)
            from .note_android_live import NoteAndroidLive
            live_hashes = {}
            for row in self.query('SELECT id FROM drafts'):
                live = NoteAndroidLive(self, row['id'])
                if not live.receipt.exists():
                    continue
                safe_path(self.root, live.receipt.relative_to(self.root).as_posix())
                receipt = live.receipt.read_bytes()
                prefix = live.work.relative_to(self.root).as_posix()
                try:
                    live_files = json.loads(receipt).get('files')
                except ValueError:
                    live_files = None
                if not isinstance(live_files, dict):
                    continue
                live_entries = []
                missing_live = False
                for name, digest in live_files.items():
                    if not re.fullmatch(r'[0-9]{2,}_MP\.jpg', name):
                        raise ValueError('安卓 Live 文件名无效。')
                    member = prefix + '/成品/' + name
                    image = live.existing_output() / name
                    safe_path(self.root, image.relative_to(self.root).as_posix())
                    if not image.is_file():
                        missing_live = True
                        break
                    live_entries.append((member, image, digest))
                if missing_live:
                    continue
                files.append((prefix + '/batch.json', live.receipt))
                live_hashes[prefix + '/batch.json'] = hashlib.sha256(receipt).hexdigest()
                for member, image, digest in live_entries:
                    files.append((member, image))
                    live_hashes[member] = digest
            staging.mkdir()
            database=staging/'xhs.sqlite3'
            temporary=destination.with_name(destination.name+'.'+uuid4().hex+'.tmp')
            try:
                def snapshot(c):
                    with closing(sqlite3.connect(database)) as target: c.backup(target)
                self.db.submit(snapshot).result()
                files.insert(0,('xhs.sqlite3',database))
                from .manual_notes import MARKER
                if (self.root/MARKER).is_file():files.append((MARKER,self.root/MARKER))
                manifest={'format':1,'schema':SCHEMA_VERSION,'created':now(),'files':{name:sha(p) for name,p in files}}
                from .mobile_distribution import managed_account_folders
                with closing(sqlite3.connect(database)) as snapshot_db:
                    manifest['managed_phone_folders'] = managed_account_folders(snapshot_db, self.root)
                with ZipFile(temporary,'x',ZIP_DEFLATED) as z:
                    z.writestr('manifest.json',encode(manifest))
                    for name,p in files:
                        digest = hashlib.sha256()
                        with p.open('rb') as source, z.open(name,'w',force_zip64=True) as out:
                            while block := source.read(1024 * 1024):
                                digest.update(block)
                                out.write(block)
                        if digest.hexdigest()!=manifest['files'][name] or (name in live_hashes and digest.hexdigest()!=live_hashes[name]):
                            raise ValueError('备份期间文件发生变化，请等待修图暂停后重试：'+name)
                current_skill={name for directory in skill_directories for name,_ in skill_files(directory)}
                if current_skill!={name for name,_ in files if name.startswith('skill-jobs/')}:
                    raise ValueError('备份期间修图文件发生变化，请暂停后重试。')
                if any(sha(self.root/name)!=manifest['files'][name] for name in current_skill):
                    raise ValueError('备份期间修图文件内容发生变化，请暂停后重试。')
                current_codex={name for directory in codex_directories for name,_ in codex_files(directory)}
                if current_codex!={name for name,_ in files if name.startswith('codex-jobs/')} or any(sha(self.root/name)!=manifest['files'][name] for name in current_codex):
                    raise ValueError('备份期间 Codex 文件变化，请暂停后重试。')
                # Exclusive destination creation, including race protection.
                with destination.open('xb') as out, temporary.open('rb') as inp:
                    shutil.copyfileobj(inp,out)
                return str(destination)
            finally:
                temporary.unlink(missing_ok=True)
                database.unlink(missing_ok=True)
                staging.rmdir()

    @staticmethod
    def restore(archive, destination, *, original_root=None):
        target=Path(destination).resolve()
        if target.exists(): raise ValueError('恢复目录必须是尚不存在的新目录，避免覆盖现有资料。')
        with ZipFile(archive) as z:
            infos=zip_entries(z, limit_import_size=False)
            volume = target.parent
            while not volume.exists() and volume != volume.parent:
                volume = volume.parent
            if sum(info.file_size for info in infos) > shutil.disk_usage(volume).free:
                raise ValueError('恢复位置的可用空间不足。')
            manifest=json.loads(z.read('manifest.json'))
            if manifest.get('format')!=1 or manifest.get('schema') not in range(2,SCHEMA_VERSION+1): raise ValueError('备份格式或版本不兼容。')
            files=manifest['files']
            actual={i.filename for i in infos if not i.is_dir()}
            if actual!=set(files)|{'manifest.json'} or 'xhs.sqlite3' not in files: raise ValueError('备份文件清单不一致。')
            for name in files:
                from .manual_notes import MARKER
                live_member = re.fullmatch(r'cache/android-live/[A-Za-z0-9_-]+/(?:batch\.json|成品/[0-9]{2,}_MP\.jpg)', name)
                if name not in ('xhs.sqlite3',MARKER) and not name.startswith(('assets/','skill-jobs/','codex-jobs/')) and not live_member:
                    raise ValueError('备份含非素材文件。')
                with z.open(name) as stream:
                    if hashlib.file_digest(stream,'sha256').hexdigest()!=files[name]:
                        raise ValueError('备份文件校验失败：'+name)
            target.mkdir(parents=True,exist_ok=False)
            try:
                for name in files:
                    p=(target/name).resolve()
                    if not p.is_relative_to(target): raise ValueError('恢复路径越界。')
                    p.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(name) as source, p.open('xb') as out:
                        shutil.copyfileobj(source,out,length=1024 * 1024)
                c=sqlite3.connect(target/'xhs.sqlite3')
                try:
                    if c.execute('PRAGMA application_id').fetchone()[0]!=APP_ID or c.execute('PRAGMA user_version').fetchone()[0]!=manifest['schema']:
                        raise ValueError('备份数据库身份或版本不符。')
                    if c.execute('PRAGMA quick_check').fetchone()[0]!='ok' or c.execute('PRAGMA foreign_key_check').fetchall(): raise ValueError('备份数据库检查失败。')
                    asset_ids=set()
                    if manifest['schema']>=21:
                        for key,request_sha in c.execute('SELECT id,request_sha FROM codex_batches'):
                            if files.get('codex-jobs/'+key+'/request.json')!=request_sha:
                                raise ValueError('Codex 任务包缺失或请求哈希不符。')
                    if manifest['schema'] >= 14:
                        for key,request_sha in c.execute('SELECT id,request_sha FROM skill_batches'):
                            if files.get('skill-jobs/'+key+'/request.json')!=request_sha:
                                raise ValueError('修图任务包缺失或请求哈希不符。')
                    for key,relative,digest in c.execute('SELECT id,path,sha256 FROM assets'):
                        if not relative.startswith('assets/') or files.get(relative)!=digest:
                            raise ValueError('数据库素材关联与备份清单不符。')
                        asset_ids.add(key)
                    for table in ('products','note_versions'):
                        for (raw,) in c.execute('SELECT images FROM '+table):
                            image_ids=json.loads(raw)
                            if not isinstance(image_ids,list) or any(key not in asset_ids for key in image_ids):
                                raise ValueError('备份有缺失的图片关联。')
                    if manifest['schema'] >= 3:
                        if c.execute('''SELECT 1 FROM image_slots s JOIN image_versions v ON v.id=s.adopted_version_id
                                        WHERE v.slot_id!=s.id LIMIT 1''').fetchone():
                            raise ValueError('备份图片采用版本与位置不符。')
                        if c.execute('''SELECT 1 FROM drafts d JOIN products p ON p.id=d.product_id
                                        JOIN plan_items i ON i.id=d.item_id JOIN production_plans pl ON pl.id=i.plan_id
                                        WHERE d.track_id!=p.track_id OR d.product_id!=i.product_id OR d.track_id!=pl.track_id LIMIT 1''').fetchone():
                            raise ValueError('备份制作任务的商品或赛道关联不符。')
                    if manifest['schema'] >= 4:
                        for draft_id, raw in c.execute('SELECT draft_id,sources FROM copy_drafts'):
                            sources=json.loads(raw)
                            if not isinstance(sources,dict) or set(sources)!={'title','body','topics'}:
                                raise ValueError('备份文案来源记录格式不符。')
                            for field, version in sources.items():
                                if isinstance(version, dict):
                                    # Topic pool and manual-topic provenance are snapshots, not note version IDs.
                                    manual = version == {'manual': True}
                                    sampled = (set(version) == {'items', 'requested', 'available'}
                                               and type(version['requested']) is int
                                               and type(version['available']) is int
                                               and isinstance(version['items'], list)
                                               and bool(version['items'])
                                               and all(isinstance(item, dict)
                                                       and set(item) == {'id', 'name', 'versions'}
                                                       and isinstance(item['id'], str)
                                                       and isinstance(item['name'], str)
                                                       and isinstance(item['versions'], list)
                                                       and all(isinstance(key, str) for key in item['versions'])
                                                       for item in version['items']))
                                    if field != 'topics' or not (manual or sampled):
                                        raise ValueError('备份文案来源格式不符。')
                                    continue
                                if version is not None and (not isinstance(version, str) or not c.execute('''SELECT 1 FROM note_versions v JOIN notes n ON n.id=v.note_id
                                    JOIN drafts d ON d.track_id=n.track_id WHERE d.id=? AND v.id=?''',(draft_id,version)).fetchone()):
                                    raise ValueError('备份文案来源与任务赛道不符。')
                    if manifest['schema'] >= 6:
                        from .review import Review
                        for review in rows(c, 'SELECT * FROM reviews'):
                            snap = json.loads(review['snapshot'])
                            if snap['draft_id'] != review['draft_id'] or snap['image_revision'] != review['image_revision'] or snap['copy_revision'] != review['copy_revision']:
                                raise ValueError('备份审核快照的任务或版本不符。')
                            current = Review._snapshot(c, snap['track_id'], review['draft_id'],
                                                       include_audits='content_audits' in snap)
                            if current['product']['id'] != snap['product']['id'] or (review['valid'] and current != snap):
                                raise ValueError('备份审核快照与当前成稿不符。')
                            for image in snap['images']:
                                found = rows(c, '''SELECT a.path,a.sha256 FROM image_versions v JOIN assets a ON a.id=v.asset_id
                                    JOIN image_slots s ON s.id=v.slot_id WHERE v.id=? AND v.slot_id=? AND v.asset_id=? AND s.draft_id=?''',
                                    (image['version_id'], image['slot_id'], image['asset_id'], review['draft_id']))
                                if not found or found[0]['path'] != image['path'] or found[0]['sha256'] != image['sha256']:
                                    raise ValueError('备份审核快照的图片关联不符。')
                    if manifest['schema'] >= 8:
                        for attempt in rows(c, 'SELECT * FROM browser_fill_attempts'):
                            snap = json.loads(attempt['snapshot'])
                            found = c.execute('SELECT product_id,track_id FROM drafts WHERE id=?', (attempt['draft_id'],)).fetchone()
                            if not found or snap['draft_id'] != attempt['draft_id'] or (snap['product']['id'], snap['track_id']) != tuple(found):
                                raise ValueError('备份填写快照的任务或商品关联不符。')
                            for image in snap['images']:
                                found = c.execute('''SELECT a.path,a.sha256 FROM image_versions v JOIN assets a ON a.id=v.asset_id
                                    JOIN image_slots s ON s.id=v.slot_id WHERE v.id=? AND s.id=? AND s.draft_id=?''',
                                    (image['version_id'], image['slot_id'], attempt['draft_id'])).fetchone()
                                if not found or tuple(found) != (image['path'], image['sha256']):
                                    raise ValueError('备份填写快照的图片关联不符。')
                    from .mobile_distribution import managed_account_folders, restore_account_folders
                    with c:
                        managed = manifest.get('managed_phone_folders')
                        if managed is None and original_root is not None:
                            managed = managed_account_folders(c, Path(original_root))
                        restore_account_folders(c, target, managed or {})
                finally: c.close()
            except Exception:
                # Keep diagnostic output; do not open a partially restored directory.
                (target/'RESTORE_FAILED.txt').write_text('恢复失败，请勿作为数据目录使用。',encoding='utf-8')
                raise
        return str(target)
