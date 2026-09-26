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
from contextlib import closing
from zipfile import ZipFile, ZIP_DEFLATED
from PIL import Image
from .importers import ImageInput, preview_notes, preview_products, sha, zip_entries
from .storage import write_json, APP_ID, SCHEMA_VERSION


def now(): return datetime.now(timezone.utc).isoformat()
def encode(value): return json.dumps(value, ensure_ascii=False)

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
                'tracks':self.query('SELECT * FROM tracks ORDER BY name')}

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

    def list_notes(self, track):
        return self.query('''SELECT n.*,v.title,v.body,v.topics,v.images,v.warnings,v.created,
            (SELECT count(*) FROM note_versions z WHERE z.note_id=n.id) AS versions
            FROM notes n JOIN note_versions v ON v.rowid=(SELECT max(rowid) FROM note_versions WHERE note_id=n.id)
            WHERE n.track_id=? ORDER BY v.rowid DESC''',(track,))

    def note_versions(self, note_id):
        return self.query('SELECT * FROM note_versions WHERE note_id=? ORDER BY rowid DESC',(note_id,))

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
        items=preview_notes(source,attachments) if kind=='note' else preview_products(source)
        seen=set()
        for item in items:
            if kind=='product':
                existing=self.query('SELECT p.id,t.name FROM products p JOIN tracks t ON t.id=p.track_id WHERE p.external_id=?',(item.external_id,))
                if existing: item.status='已存在（'+existing[0]['name']+'）'; item.selected=False
                key=item.external_id
            else:
                existing=self.query('SELECT id FROM notes WHERE track_id=? AND source_key=?',(track,item.source_key))
                if existing:
                    same=self.query('SELECT id FROM note_versions WHERE note_id=? AND fingerprint=?',(existing[0]['id'],item.fingerprint))
                    item.status='重复，跳过' if same else '新增来源版本'
                    if same: item.selected=False
                key=(item.source_key,item.fingerprint)
            if key in seen: item.status='本批重复'; item.selected=False
            seen.add(key)
        return items

    def import_items(self, track, items):
        with self.lock:
            self.require_track(track)
            report={'added':0,'versions':0,'skipped':0,'failed':[]}
            for item in items:
                if not item.selected: report['skipped']+=1; continue
                try:
                    if item.kind=='product':
                        self.save_product(track,item.external_id,item.title,images=item.images)
                        report['added']+=1
                        continue
                    existing=self.query('SELECT id FROM notes WHERE track_id=? AND source_key=?',(track,item.source_key))
                    if existing and self.query('SELECT id FROM note_versions WHERE note_id=? AND fingerprint=?',(existing[0]['id'],item.fingerprint)):
                        report['skipped']+=1; continue
                    assets=[self.stage_asset(i) for i in item.images]
                    note_id=existing[0]['id'] if existing else uuid4().hex
                    def commit(c):
                        self.register(c,assets)
                        if not existing: c.execute('INSERT INTO notes VALUES (?,?,?,?)',(note_id,track,item.source_key,item.external_id))
                        c.execute('INSERT INTO note_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                  (uuid4().hex,note_id,item.fingerprint,item.title,item.body,item.topics,item.link,
                                   encode([a['id'] for a in assets]),encode(item.warnings),item.source,now()))
                    self.db.submit(commit).result()
                    report['versions' if existing else 'added']+=1
                except Exception as exc:
                    report['failed'].append({'item':item.external_id or item.title,'error':str(exc)})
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
            staging=self.root/'cache'/('backup-'+uuid4().hex)
            staging.mkdir()
            database=staging/'xhs.sqlite3'
            def snapshot(c):
                with closing(sqlite3.connect(database)) as target: c.backup(target)
            self.db.submit(snapshot).result()
            files=[('xhs.sqlite3',database)]+[(a['path'],self.root/a['path']) for a in self.query('SELECT path FROM assets')]
            manifest={'format':1,'schema':SCHEMA_VERSION,'created':now(),'files':{name:sha(p) for name,p in files}}
            temporary=destination.with_name(destination.name+'.'+uuid4().hex+'.tmp')
            try:
                with ZipFile(temporary,'x',ZIP_DEFLATED) as z:
                    z.writestr('manifest.json',encode(manifest))
                    for name,p in files: z.write(p,name)
                # Exclusive destination creation, including race protection.
                with destination.open('xb') as out, temporary.open('rb') as inp:
                    import shutil
                    shutil.copyfileobj(inp,out)
                return str(destination)
            finally:
                temporary.unlink(missing_ok=True)
                database.unlink(missing_ok=True)
                staging.rmdir()

    @staticmethod
    def restore(archive, destination):
        target=Path(destination).resolve()
        if target.exists(): raise ValueError('恢复目录必须是尚不存在的新目录，避免覆盖现有资料。')
        with ZipFile(archive) as z:
            infos=zip_entries(z)
            manifest=json.loads(z.read('manifest.json'))
            if manifest.get('format')!=1 or manifest.get('schema') not in range(2,SCHEMA_VERSION+1): raise ValueError('备份格式或版本不兼容。')
            files=manifest['files']
            actual={i.filename for i in infos if not i.is_dir()}
            if actual!=set(files)|{'manifest.json'} or 'xhs.sqlite3' not in files: raise ValueError('备份文件清单不一致。')
            for name in files:
                if name!='xhs.sqlite3' and not name.startswith('assets/'): raise ValueError('备份含非素材文件。')
                if hashlib.sha256(z.read(name)).hexdigest()!=files[name]: raise ValueError('备份文件校验失败：'+name)
            target.mkdir(parents=True,exist_ok=False)
            try:
                for name in files:
                    p=(target/name).resolve()
                    if not p.is_relative_to(target): raise ValueError('恢复路径越界。')
                    p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(z.read(name))
                c=sqlite3.connect(target/'xhs.sqlite3')
                try:
                    if c.execute('PRAGMA application_id').fetchone()[0]!=APP_ID or c.execute('PRAGMA user_version').fetchone()[0]!=manifest['schema']:
                        raise ValueError('备份数据库身份或版本不符。')
                    if c.execute('PRAGMA quick_check').fetchone()[0]!='ok' or c.execute('PRAGMA foreign_key_check').fetchall(): raise ValueError('备份数据库检查失败。')
                    asset_ids=set()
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
                            for version in sources.values():
                                if version is not None and not c.execute('''SELECT 1 FROM note_versions v JOIN notes n ON n.id=v.note_id
                                    JOIN drafts d ON d.track_id=n.track_id WHERE d.id=? AND v.id=?''',(draft_id,version)).fetchone():
                                    raise ValueError('备份文案来源与任务赛道不符。')
                    if manifest['schema'] >= 6:
                        from .review import Review
                        for review in rows(c, 'SELECT * FROM reviews'):
                            snap = json.loads(review['snapshot'])
                            if snap['draft_id'] != review['draft_id'] or snap['image_revision'] != review['image_revision'] or snap['copy_revision'] != review['copy_revision']:
                                raise ValueError('备份审核快照的任务或版本不符。')
                            current = Review._snapshot(c, snap['track_id'], review['draft_id'])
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
                finally: c.close()
            except Exception:
                # Keep diagnostic output; do not open a partially restored directory.
                (target/'RESTORE_FAILED.txt').write_text('恢复失败，请勿作为数据目录使用。',encoding='utf-8')
                raise
        return str(target)
