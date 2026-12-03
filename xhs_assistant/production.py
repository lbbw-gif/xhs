"""Persistent manual production. No generation, approval or publication side effects."""
import json
import random
from uuid import uuid4

from .library import encode, now, rows
from .review import STATE_SQL
from .publication_history import STATUS_SQL
from .field_sampling import tokens

REORDER_REASON = '调整图片顺序 / 首图'


class Production:
    def creation_preferences(self, track):
        raw=self.db.get('creation_preferences:track:'+track)
        return json.loads(raw) if raw else {}

    def save_creation_preferences(self, track, value):
        from .topics import Topics
        if value.get('mode') not in ('spread','boost') or value.get('material_mode') not in ('same','mixed'):
            raise ValueError('制作方式或取材方式无效。')
        if any(type(value.get(k)) is not int or not 1<=value[k]<=1000000 for k in ('target','quantity')):
            raise ValueError('目标与制作篇数须为有效正整数。')
        bounds=Topics.bounds(value.get('topic_quantity'))
        self.db.set('creation_preferences:track:'+track,encode({k:value[k] for k in ('mode','target','quantity','material_mode')}|{'topic_quantity':bounds}))

    def delete_tasks(self, track, keys, *, report_images=False):
        """Delete a confirmed batch and clean up its exclusive final images."""
        keys = list(dict.fromkeys(keys))
        if not keys: raise ValueError('请先选择任务。')

        def delete(c):
            c.execute('BEGIN IMMEDIATE')
            return self.delete_task_records(c, track, keys)

        with self.library.lock:
            paths = self.db.submit(delete).result()
            removed, failed = self.library.unlink_managed_images(paths)
            if failed:
                self.library.runtime.logger.warning('笔记已删除，成稿图片未能清理：%s', failed)
            return (len(keys), removed, failed) if report_images else len(keys)

    def delete_task_records(self, c, track, keys, *, source_cascade=False):
        """Delete task records in the caller's transaction."""
        items = set()
        final_assets, source_assets, live_files = set(), set(), []
        for key in keys:
            draft = c.execute('SELECT item_id FROM drafts WHERE id=? AND track_id=?', (key,track)).fetchone()
            if not draft: raise ValueError('任务不存在或不属于当前赛道，请刷新后重试。')
            if c.execute("SELECT 1 FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id WHERE b.draft_id=? AND r.state IN ('queued','running')",(key,)).fetchone():
                raise ValueError('Codex 正在处理，请先停止后再删除任务。')
            if not source_cascade and c.execute("SELECT 1 FROM publication_records WHERE draft_id=? AND state='uncertain'", (key,)).fetchone():
                raise ValueError('包含发布结果待核实的任务，不能删除；整批任务均已保留。')
            for table, states in (('copy_jobs', "'running'"), ('image_jobs', "'queued','running'")):
                if c.execute(f'SELECT 1 FROM {table} WHERE draft_id=? AND state IN ({states})', (key,)).fetchone():
                    raise ValueError('任务正在处理，请停止并等待结束后再删除；整批任务均已保留。')
            items.add(draft[0])
        for key in keys:
            if not source_cascade:
                source_assets.update(asset for (asset,) in c.execute(
                    'SELECT source_asset_id FROM image_slots WHERE draft_id=? AND source_asset_id IS NOT NULL', (key,)))
                published = c.execute('''SELECT COALESCE(a.snapshot, json_extract(r.evidence, '$.snapshot')) FROM publication_records r
                    LEFT JOIN browser_fill_attempts a ON a.id=r.id AND a.draft_id=r.draft_id
                    WHERE r.draft_id=? AND r.state='succeeded' ORDER BY r.created DESC,r.rowid DESC LIMIT 1''',
                    (key,)).fetchone()
                approval = (published if published and published[0] else None) or c.execute(
                    'SELECT snapshot FROM reviews WHERE draft_id=? ORDER BY valid DESC, rowid DESC LIMIT 1',
                    (key,)).fetchone()
                if approval:
                    images = json.loads(approval[0])['images']
                    final_assets.update(image['asset_id'] for image in images if image['version_id'] and image['asset_id'])
                    from .note_android_live import NoteAndroidLive
                    live = NoteAndroidLive(self.library, key)
                    versions = [image['version_id'] for image in images]
                    files = live.current_files(versions, verify=True, check_location=False)
                    live_files.extend(path for path in files
                                      if path.parent == live.output and path.resolve() == path)
            # These legacy tables still reference drafts, attempts and image versions.
            c.execute('DELETE FROM publication_reservations WHERE draft_id=?', (key,))
            for item, plan, sequence in c.execute('''SELECT id,plan_id,sequence
                    FROM publication_plan_items WHERE draft_id=?''', (key,)).fetchall():
                c.execute('DELETE FROM publication_item_images WHERE item_id=?', (item,))
                c.execute('DELETE FROM publication_plan_items WHERE id=?', (item,))
                if not c.execute('SELECT 1 FROM publication_plan_items WHERE plan_id=?', (plan,)).fetchone():
                    c.execute('DELETE FROM publication_execution_owner WHERE plan_id=?', (plan,))
                    c.execute('DELETE FROM publication_plan_windows WHERE plan_id=?', (plan,))
                    c.execute('DELETE FROM publication_plans WHERE id=?', (plan,))
                    continue
                siblings = c.execute('''SELECT id FROM publication_plan_items WHERE plan_id=? AND sequence=?
                                        ORDER BY position,id''', (plan,sequence)).fetchall()
                c.executemany('UPDATE publication_plan_items SET position=? WHERE id=?',
                              [(position, sibling[0]) for position, sibling in enumerate(siblings)])
                c.execute('UPDATE publication_plan_windows SET quantity=? WHERE plan_id=? AND sequence=?',
                          (len(siblings),plan,sequence))
                state, = c.execute('''UPDATE publication_plans SET revision=revision+1,updated=?,
                    state=CASE WHEN state='paused' AND started=1 AND NOT EXISTS (
                        SELECT 1 FROM publication_plan_items WHERE plan_id=publication_plans.id
                        AND state IN ('queued','running','uncertain')) THEN 'completed' ELSE state END
                    WHERE id=? RETURNING state''', (now(),plan)).fetchone()
                if state == 'completed':
                    c.execute('DELETE FROM publication_execution_owner WHERE plan_id=?', (plan,))
                    c.execute('''DELETE FROM publication_reservations WHERE item_id IN
                        (SELECT id FROM publication_plan_items WHERE plan_id=?)''', (plan,))
            c.execute('DELETE FROM publication_draft_targets WHERE draft_id=?', (key,))
            c.execute('DELETE FROM app_meta WHERE key IN (?,?,?)',
                      ('image_creative:'+key, 'photo_location:'+key, 'image_guidance:'+key))
            c.execute('''DELETE FROM app_meta WHERE key IN (
                SELECT 'publication_attempt_gap:' || id FROM browser_fill_attempts WHERE draft_id=?
                UNION SELECT 'mobile_live_review:' || id FROM reviews WHERE draft_id=?)''', (key,key))
            for table in ('provenance_checks','publication_queue','publication_records','browser_fill_attempts','reviews',
                          'image_jobs','copy_jobs','copy_history','copy_drafts','draft_revisions'):
                c.execute(f'DELETE FROM {table} WHERE draft_id=?', (key,))
            c.execute('UPDATE image_slots SET adopted_version_id=NULL WHERE draft_id=?', (key,))
            c.execute('DELETE FROM image_versions WHERE slot_id IN (SELECT id FROM image_slots WHERE draft_id=?)', (key,))
            c.execute('DELETE FROM image_slots WHERE draft_id=?', (key,))
            c.execute('DELETE FROM drafts WHERE id=?', (key,))
            c.execute('DELETE FROM operation_events WHERE task_id=?', (key,))
            c.execute("INSERT INTO operation_events(created,source,task_id,level,stage,message) VALUES (?,?,?,?,?,?)",
                      (now(),'内容制作',key,'信息','删除任务','已删除本地任务及其版本记录。'))
        for item in items:
            plan = c.execute('SELECT plan_id FROM plan_items WHERE id=?', (item,)).fetchone()[0]
            c.execute('DELETE FROM plan_items WHERE id=? AND NOT EXISTS(SELECT 1 FROM drafts WHERE item_id=?)', (item,item))
            c.execute('DELETE FROM production_plans WHERE id=? AND NOT EXISTS(SELECT 1 FROM plan_items WHERE plan_id=?)', (plan,plan))
        if source_cascade:
            return []
        paths, _ = self.library.remove_unreferenced_assets(c, final_assets - source_assets)
        return paths + live_files

    def __init__(self, library):
        self.library = library
        self.db = library.db

    def product(self, track, key):
        found = self.library.query('SELECT * FROM products WHERE id=? AND track_id=?', (key, track))
        if not found:
            raise ValueError('商品不属于当前赛道。')
        return found[0]

    def statistics(self, track, product_id, target=None):
        from .qianfan import statistics
        product = self.product(track, product_id)

        def read(c):
            count, through, complete = statistics(c, product['external_id'])
            states = rows(c, f'''SELECT {STATE_SQL} AS state,
                EXISTS(SELECT 1 FROM qianfan_notes q WHERE q.draft_id=d.id) AS counted
                FROM drafts d WHERE product_id=?''', (product_id,))
            remaining = sum(not row['counted'] for row in states)
            published = count if complete else None
            return dict(published=published, collected=count, through=through, scheduled=0,
                        available=sum(r['state']=='可用成稿' for r in states),
                        making=sum(r['state']=='制作中' for r in states),
                        pending=sum(r['state']=='待审核' for r in states),
                        gap=None if published is None or target is None else max(0, target-published),
                        suggested=None if published is None or target is None else max(0, target-published-remaining))

        return self.db.submit(read).result()

    def references(self, track):
        return [dict(v,paths=self.library.paths(v['images'])) for v in self.library.sampling_references(track)]

    def preview(self, track, product_id, mode, target, quantity):
        self.product(track, product_id)
        if mode not in ('spread', 'boost'):
            raise ValueError('请选择铺品或怼款。')
        if type(quantity) is not int or quantity <= 0:
            raise ValueError('本次制作数必须大于零。')
        if mode == 'spread' and (type(target) is not int or target <= 0):
            raise ValueError('铺品目标必须大于零。')
        refs = self.references(track)
        entries = []
        for _ in range(quantity):
            ref = random.choice(refs) if refs else None
            entries.append({'source_version_id': ref['id'] if ref else None,
                            'images': json.loads(ref['images']) if ref else [],
                            'sampling_tokens': tokens({f:ref for f in ('title','body')} if ref else {})})
        from .topics import Topics
        topics=Topics(self.library)
        pool=[dict(id=t['id'],name=t['name'],versions=[s['id'] for s in topics.sources(track,t['id'])])
              for t in topics.list(track) if t['enabled'] and (t['manual'] or t['source_count'])]
        return {'track': track, 'product_id': product_id, 'mode': mode, 'topic_pool':pool,'topic_quantity':topics.quantity_range(track),
                'target': target if mode == 'spread' else None, 'entries': entries,
                'statistics': self.statistics(track, product_id, target), 'references': refs}

    @staticmethod
    def _reference(c, track, version, images):
        if version is None:
            if images:
                raise ValueError('无来源任务不能附带猜测的参考图片。')
            return
        found = rows(c, '''SELECT v.images FROM note_versions v JOIN notes n ON n.id=v.note_id
                       WHERE v.id=? AND n.track_id=?''', (version, track))
        if not found or any(i not in json.loads(found[0]['images']) for i in images):
            raise ValueError('参考图片不属于当前赛道的所选来源版本。')

    @staticmethod
    def _snapshot(c, draft_id, reason):
        draft = rows(c, 'SELECT * FROM drafts WHERE id=?', (draft_id,))[0]
        slots = rows(c, 'SELECT * FROM image_slots WHERE draft_id=? ORDER BY position,id', (draft_id,))
        c.execute('INSERT INTO draft_revisions VALUES (?,?,?,?,?,?)',
                  (uuid4().hex, draft_id, draft['revision'], encode({'draft': draft, 'slots': slots}), reason, now()))

    def create_from_note(self, track, product_id, version_id):
        found = self.library.query('''SELECT v.images FROM note_versions v JOIN notes n ON n.id=v.note_id
            WHERE v.id=? AND n.track_id=?''', (version_id, track))
        if not found:
            raise ValueError('对标笔记不存在或不属于当前赛道。')
        entry = dict(source_version_id=version_id, images=json.loads(found[0]['images']))
        return self.create_plan(dict(track=track, product_id=product_id, mode='boost', target=None,
                                     entries=[entry]), explicit_reference=True)

    def create_plan(self, preview, *, explicit_reference=False):
        with self.library.lock:
            track, product_id = preview['track'], preview['product_id']
            product = self.product(track, product_id)
            entries = preview['entries']
            if not entries:
                raise ValueError('请至少创建一篇制作任务。')
            mode, target = preview['mode'], preview['target']
            if mode not in ('spread', 'boost') or (mode == 'spread' and (type(target) is not int or target <= 0)):
                raise ValueError('制作计划参数无效。')
            statistics = self.statistics(track, product_id, target)
            plan, item = uuid4().hex, uuid4().hex
            def save(c):
                c.execute('INSERT INTO production_plans VALUES (?,?,?,?)', (plan, track, mode, now()))
                c.execute('INSERT INTO plan_items VALUES (?,?,?,?,?,?,?)',
                          (item, plan, product_id, target, len(entries), encode(statistics), encode(product)))
                keys = []
                if 'topic_quantity' in preview:
                    number=preview['topic_quantity']
                    from .topics import Topics
                    Topics.write_range(c,track,number)
                for entry in entries:
                    from .field_sampling import validate_tokens, validate_field, validate_blank
                    validate_tokens(c,track,entry.get('sampling_tokens',{}))
                    self._reference(c, track, entry['source_version_id'], entry['images'])
                    if entry['source_version_id'] is not None and not c.execute('''SELECT 1 FROM note_versions v
                        WHERE v.id=? AND v.rowid=(SELECT max(rowid) FROM note_versions WHERE note_id=v.note_id)''',
                        (entry['source_version_id'],)).fetchone():raise ValueError('参考来源已变化，请重新取材。')
                    key = uuid4().hex
                    c.execute('INSERT INTO drafts VALUES (?,?,?,?,?,?,?,?)',
                              (key, item, product_id, track, entry['source_version_id'], 1, now(), now()))
                    for pos, asset in enumerate(entry['images']):
                        c.execute('INSERT INTO image_slots VALUES (?,?,?,?,?,?)', (uuid4().hex, key, asset, pos, 1, None))
                    self._snapshot(c, key, '创建制作任务')
                    from .copywriting import seed_copy
                    seed_copy(c, key, explicit_reference=explicit_reference)
                    if 'values' in entry:
                        from .copywriting import Copywriting
                        from .topics import Topics, clean_body, parse_topics
                        values,sources=entry['values'],entry['sources']
                        if set(values)!={'title','body','topics'} or set(sources)!=set(values):raise ValueError('预览字段不完整。')
                        for field,value in values.items():
                            source=sources[field]
                            if field=='topics' and isinstance(source,dict):
                                if source.get('manual') is True:
                                    expected=', '.join(parse_topics(value))
                                else:expected=Topics.validate(c,track,source)
                            elif source is None:
                                expected=''
                                if field in ('title','body') and entry['source_version_id'] is not None:
                                    validate_blank(c,track,entry['source_version_id'],field,value)
                            else:
                                found=rows(c,'SELECT v.* FROM note_versions v JOIN notes n ON n.id=v.note_id WHERE v.id=? AND n.track_id=?',(source,track))
                                if not found:raise ValueError('参考来源已变化。')
                                r=found[0]
                                if c.execute('SELECT id FROM note_versions WHERE note_id=? ORDER BY rowid DESC LIMIT 1',
                                             (r['note_id'],)).fetchone()[0]!=source:raise ValueError('参考来源已变化，请重新取材。')
                                validate_field(c,r,field)
                                expected=clean_body(r['body']) if field=='body' else ', '.join(parse_topics(r['topics'])) if field=='topics' else r[field]
                                c.execute('INSERT OR IGNORE INTO draft_sources VALUES (?,?)',(key,source))
                            if expected!=value:raise ValueError('预览内容与来源不匹配，请重新预览。')
                        row=rows(c,'SELECT * FROM copy_drafts WHERE draft_id=?',(key,))[0]
                        Copywriting.update(c,key,row,values,'采用创建前独立取材',sources)
                    keys.append(key)
                return keys
            return self.db.submit(save).result()

    def list_drafts(self, track, *, draft_ids=None):
        return self.db.submit(lambda c: self.draft_records(c, track, draft_ids=draft_ids)).result()

    @staticmethod
    def draft_records(c, track, *, draft_ids=None):
        from .task_status import PROGRESS_COLUMNS, decorate
        keys = tuple(dict.fromkeys(draft_ids)) if draft_ids is not None else None
        if keys == ():
            return []
        restriction = ' AND d.id IN (' + ','.join('?' for _ in keys) + ')' if keys else ''
        records = rows(c, f'''SELECT d.*,p.external_id,p.name,pl.mode,pi.target,pi.quantity,
            {PROGRESS_COLUMNS},
            {STATE_SQL} AS review_state, {STATUS_SQL} AS publication_status,
            (SELECT revision FROM copy_drafts cd WHERE cd.draft_id=d.id) AS copy_revision,
            (SELECT title FROM copy_drafts cd WHERE cd.draft_id=d.id) AS copy_title,
            (SELECT count(*) FROM image_slots s WHERE s.draft_id=d.id AND s.active=1) AS image_count,
            (SELECT count(*) FROM image_slots s WHERE s.draft_id=d.id AND s.active=1 AND s.adopted_version_id IS NOT NULL) AS result_count
            FROM drafts d JOIN products p ON p.id=d.product_id JOIN plan_items pi ON pi.id=d.item_id
            JOIN production_plans pl ON pl.id=pi.plan_id WHERE d.track_id=?{restriction} ORDER BY d.rowid DESC''',
            (track, *(keys or ())))
        if not records:
            return []
        from .content_audits import status
        from .mobile_distribution import dispatched_drafts
        sent = dispatched_drafts(c, track, draft_ids=keys)
        for record in records:
            value=status(c, record['id'])
            record.update(copy_confirmed=value['copy'], images_confirmed=value['images'],
                          mobile_dispatched=record['id'] in sent)
            if record['review_state']=='可用成稿' and not all(value.values()):record['review_state']='待审核'
        return [decorate(record) for record in records]

    def detail(self, track, draft_id):
        found = self.library.query('SELECT * FROM drafts WHERE id=? AND track_id=?', (draft_id, track))
        if not found:
            raise ValueError('制作任务不属于当前赛道。')
        draft = found[0]
        product = self.product(track, draft['product_id'])
        slots = self.library.query('SELECT * FROM image_slots WHERE draft_id=? ORDER BY position,rowid', (draft_id,))
        for slot in slots:
            slot['versions'] = self.library.query('SELECT * FROM image_versions WHERE slot_id=? ORDER BY rowid DESC', (slot['id'],))
            slot['version_paths'] = self.library.paths([v['asset_id'] for v in slot['versions']])
            selected = next((v['asset_id'] for v in slot['versions'] if v['id'] == slot['adopted_version_id']), None)
            asset = selected or slot['source_asset_id']
            slot['path'] = self.library.paths([asset])[0] if asset else None
        source = self.library.query('SELECT * FROM note_versions WHERE id=?', (draft['source_version_id'],))
        references = self.library.paths(product['images'])
        return {'draft': draft, 'product': product, 'product_paths': references,
                'product_preview_paths': self.library.product_preview_paths(product, references),
                'slots': slots, 'source': source[0] if source else None,
                'revisions': self.library.query('SELECT * FROM draft_revisions WHERE draft_id=? ORDER BY revision DESC', (draft_id,))}

    def original_image(self,slot):
        """The immutable source, or earliest user import for a source-less manual slot."""
        asset=slot['source_asset_id'];version=None;kind='reference_original'
        if not asset:
            first=next((v for v in reversed(slot['versions']) if v['origin']=='外部成品导入'),None)
            if not first:raise ValueError('找不到此图片最初的原图，不能用 AI 成品代替重做底图。')
            asset=first['asset_id'];version=first['id'];kind='first_user_import'
        path=self.library.paths([asset])[0]
        record=self.library.query('SELECT sha256 FROM assets WHERE id=?',(asset,))[0]
        from .skill_jobs import verify_image
        verify_image(path,record['sha256'])
        return path,dict(origin_asset_id=asset,origin_kind=kind,source_version=version,sha256=record['sha256'])

    def _edit(self, track, draft_id, expected_revision, reason, change, *, after_save=None):
        from .content_audits import media

        def save(c):
            found = rows(c, 'SELECT * FROM drafts WHERE id=? AND track_id=?', (draft_id, track))
            if not found or found[0]['revision'] != expected_revision:
                raise ValueError('任务已变化，请重新选择任务后再操作。')
            before=media(c,draft_id)
            change(c, found[0])
            after = media(c, draft_id)
            if before != after and reason not in (REORDER_REASON, '审核采用 Codex 全部图片',
                                                  '采用 CtrlRegen 处理结果', '使用本篇已有处理结果'):
                c.execute("UPDATE content_audits SET image_snapshot='' WHERE draft_id=?",(draft_id,))
            c.execute('UPDATE drafts SET revision=revision+1,updated=? WHERE id=?', (now(), draft_id))
            self._snapshot(c, draft_id, reason)
            if after_save is not None:
                after_save(c)
            if reason == REORDER_REASON and before != after:
                return after
        with self.library.lock:
            reordered = self.db.submit(save).result()
            if reordered:
                from .note_android_live import NoteAndroidLive

                def update_cache(c):
                    if media(c, draft_id) == reordered:
                        try:
                            NoteAndroidLive(self.library, draft_id).reorder_cached(reordered)
                        except (OSError, ValueError):
                            # The draft is committed. Local Live can retry using the existing batch.
                            pass

                self.db.submit(update_cache).result()

    @staticmethod
    def _slot(c, draft_id, slot_id, active=True):
        found = rows(c, 'SELECT * FROM image_slots WHERE id=? AND draft_id=?', (slot_id, draft_id))
        if not found or (active and not found[0]['active']):
            raise ValueError('图片位置不属于当前任务或已移除。')
        return found[0]

    def import_images(self, track, draft_id, revision, images, slot_ids=None):
        """None creates new slots; explicit targets map images in the confirmed order."""
        if not images:
            raise ValueError('请选择成品图片。')
        if slot_ids is not None and (len(slot_ids) != len(images) or len(set(slot_ids)) != len(slot_ids)):
            raise ValueError('图片数量与目标位置不一致，请逐张替换或作为新图片追加。')
        with self.library.lock:
            # Validate before touching files; repeat revision check in the transaction.
            detail = self.detail(track, draft_id)
            if detail['draft']['revision'] != revision:
                raise ValueError('任务已变化，请重新选择任务后再操作。')
            assets = [self.library.stage_asset(image) for image in images]
            def change(c, draft):
                self.library.register(c, assets)
                pos = c.execute('SELECT coalesce(max(position),-1)+1 FROM image_slots WHERE draft_id=?', (draft_id,)).fetchone()[0]
                for i, asset in enumerate(assets):
                    slot = slot_ids[i] if slot_ids is not None else uuid4().hex
                    if slot_ids is not None:
                        self._slot(c, draft_id, slot)
                    else:
                        c.execute('INSERT INTO image_slots VALUES (?,?,?,?,?,?)', (slot, draft_id, None, pos+i, 1, None))
                    version = uuid4().hex
                    c.execute('INSERT INTO image_versions VALUES (?,?,?,?,?)', (version, slot, asset['id'], now(), '外部成品导入'))
                    c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?', (version, slot))
            self._edit(track, draft_id, revision, '导入外部成品图片', change)

    def reorder(self, track, draft_id, revision, ordered_ids):
        def change(c, draft):
            current = [r[0] for r in c.execute('SELECT id FROM image_slots WHERE draft_id=? AND active=1', (draft_id,))]
            if len(ordered_ids) != len(current) or set(ordered_ids) != set(current):
                raise ValueError('图片顺序必须完整包含当前任务的有效图片位置。')
            for pos, key in enumerate(ordered_ids):
                c.execute('UPDATE image_slots SET position=? WHERE id=?', (pos, key))
        self._edit(track, draft_id, revision, REORDER_REASON, change)

    def keep_images(self, track, draft_id, revision, selected):
        """Keep an explicit subset in one revision; removed slots and assets survive."""
        def change(c, draft):
            active = [r[0] for r in c.execute('SELECT id FROM image_slots WHERE draft_id=? AND active=1 ORDER BY position,rowid', (draft_id,))]
            if not selected or len(set(selected)) != len(selected) or not set(selected).issubset(active):
                raise ValueError('请至少选择一张当前笔记的图片；图片变化后请重新选择。')
            for key in active:
                if key not in selected: c.execute('UPDATE image_slots SET active=0 WHERE id=?', (key,))
        self._edit(track, draft_id, revision, '仅保留选中图片（其他图片可恢复）', change)

    def set_active(self, track, draft_id, revision, slot_id, active):
        def change(c, draft):
            self._slot(c, draft_id, slot_id, active=False)
            pos = c.execute('SELECT coalesce(max(position),-1)+1 FROM image_slots WHERE draft_id=? AND active=1', (draft_id,)).fetchone()[0]
            c.execute('UPDATE image_slots SET active=?,position=? WHERE id=?', (int(bool(active)), pos, slot_id))
        self._edit(track, draft_id, revision, '恢复图片' if active else '移除图片（保留版本）', change)

    def adopt(self, track, draft_id, revision, slot_id, version_id):
        def change(c, draft):
            self._slot(c, draft_id, slot_id)
            if not c.execute('SELECT 1 FROM image_versions WHERE id=? AND slot_id=?', (version_id, slot_id)).fetchone():
                raise ValueError('此版本不属于所选图片。')
            c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?', (version_id, slot_id))
        self._edit(track, draft_id, revision, '采用图片历史版本', change)

    def change_reference(self, track, draft_id, revision, version_id, images):
        def change(c, draft):
            self._reference(c, track, version_id, images)
            c.execute('UPDATE image_slots SET active=0 WHERE draft_id=?', (draft_id,))
            c.execute('UPDATE drafts SET source_version_id=? WHERE id=?', (version_id, draft_id))
            for pos, asset in enumerate(images):
                c.execute('INSERT INTO image_slots VALUES (?,?,?,?,?,?)', (uuid4().hex, draft_id, asset, pos, 1, None))
        self._edit(track, draft_id, revision, '更换参考组（旧图片保留）', change)
