from pathlib import Path

import pytest

from content_fixtures import live_ready
from test_image_processing import scene, submit, success_runner
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.mobile_distribution import MobileDistribution
from xhs_assistant.note_android_live import NoteAndroidLive
from xhs_assistant.review import Review


@pytest.mark.parametrize('dispatched', [False, True])
def test_source_material_removal_preserves_ready_and_dispatched_notes(scene, dispatched):
    _, library, production, processing, track, draft, settings = scene
    motion = '缓慢放大'
    processing.run(submit(scene), settings, runner=success_runner)
    live_ready(library, track, draft, motion)
    review = Review(library)
    snapshot = review.preview(track, draft)['snapshot']
    review.finish(track, draft, snapshot['image_revision'], snapshot['copy_revision'], live_motion=motion)
    if dispatched:
        mobile = MobileDistribution(library)
        mobile.distribute(track, draft, motion, [mobile.save_account('测试手机')])
    source = Copywriting(library).get(track, draft)['sources']['title']
    args = track, source['note_id'], source['id'], {'title': source['title']}
    category = '已分发' if dispatched else '待发布'
    plan = library.preview_source_material_removal(*args)
    assert [(task['id'], task['category']) for task in plan['tasks']] == [(draft, category)]
    assert library.remove_source_materials(*args, None, confirmed=plan) == (0, False)
    record, = production.list_drafts(track)
    assert record['id'] == draft and record['task_category'] == category
    assert library.note_versions(source['note_id'])[0]['title'] == ''


def test_legacy_web_occupancy_does_not_block_restarted_mobile_and_qianfan_workflow(scene):
    from xhs_assistant.library import Library, encode, now
    from xhs_assistant.publication_history import PublicationHistory
    from xhs_assistant.qianfan import Qianfan
    from xhs_assistant.storage import Runtime

    runtime, library, _, processing, track, draft, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    motion = '缓慢放大'
    live_ready(library, track, draft, motion)
    review = Review(library)
    snapshot = review.preview(track, draft)['snapshot']
    review.finish(track, draft, snapshot['image_revision'], snapshot['copy_revision'], live_motion=motion)
    phone = MobileDistribution(library).save_account('隔离手机')
    note_id = 'a' * 24
    published = '2026-11-19T12:00:00+08:00'
    stamp = now()

    def seed(c):
        c.execute('INSERT INTO track_browser_bindings VALUES (?,7)', (track,))
        c.execute("INSERT INTO browser_fill_attempts VALUES ('old-attempt',?,?,'running','','','{}',?,?)",
                  (draft, encode(snapshot), stamp, stamp))
        c.execute("INSERT INTO publication_plans VALUES ('old-plan',?,'running',1,1,0,0,0,0,?,?)",
                  (track, stamp, stamp))
        c.execute("INSERT INTO publication_plan_windows(plan_id,sequence,position,quantity) VALUES ('old-plan',7,0,1)")
        c.execute("""INSERT INTO publication_plan_items VALUES
            ('old-item','old-plan',?,7,0,?,'running','old-attempt','')""", (draft, encode(snapshot)))
        c.execute("INSERT INTO publication_execution_owner VALUES (1,'old-plan')")
        c.execute("INSERT INTO publication_reservations VALUES (?,'old-item')", (draft,))
        c.execute('INSERT INTO publication_queue VALUES (?,?)', (draft, stamp))
        c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)', (note_id, '123', '测试账号', '标题', published))
        c.execute('INSERT INTO qianfan_products VALUES (?,?)', (note_id, '1'))

    library.db.submit(seed).result()
    root = runtime.root
    runtime.close()
    for first_open in (True, False):
        reopened = Runtime(root)
        try:
            library = Library(reopened)
            assert library.query('SELECT * FROM publication_reservations') == []
            assert library.query('SELECT * FROM publication_execution_owner') == []
            assert library.query('SELECT id,state FROM browser_fill_attempts') == [
                {'id': 'old-attempt', 'state': 'interrupted'}]
            assert library.query('SELECT track_id,sequence FROM track_browser_bindings') == [
                {'track_id': track, 'sequence': 7}]
            mobile = MobileDistribution(library)
            assert mobile.ready(track, draft, motion)
            if first_open:
                delivered, = mobile.distribute(track, draft, motion, [phone])
                assert delivered['state'] == 'written', delivered.get('error')
                assert (Path(delivered['path']) / '01_MP.jpg').is_file()
                Qianfan(library).manual(note_id, draft)
            records = PublicationHistory(library).list(track)
            assert [(row['note_id'], row['draft_id'], row['status']) for row in records] == [
                (note_id, draft, '已发布')]
            assert library.query('SELECT draft_id FROM publication_queue') == [{'draft_id': draft}]
            assert not library.query('PRAGMA foreign_key_check')
        finally:
            reopened.close()


def test_backup_restores_confirmed_live_files_and_phone_readiness(scene, tmp_path, monkeypatch):
    from xhs_assistant import importers
    from xhs_assistant.library import Library, sha
    from xhs_assistant.storage import Runtime

    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key)
    motion = '缓慢放大'
    review = Review(library)
    review.approve(track, key, review.preview(track, key)['snapshot'], live_motion=motion)
    old_accounts = MobileDistribution(library)
    old_accounts.save_account('默认手机')
    external = tmp_path/'external-phone'
    external.mkdir()
    old_accounts.save_account('外部同步', str(external))
    expected = {path.name: sha(path) for path in output.iterdir()}
    monkeypatch.setattr(importers, 'MAX_BYTES', 128)
    archive = tmp_path / 'full.zip'
    library.backup(archive)
    restored = tmp_path / 'restored'
    Library.restore(archive, restored)
    runtime = Runtime(restored)
    try:
        lib = Library(runtime)
        assert MobileDistribution(lib).ready(track, key, motion)
        phone, custom = MobileDistribution(lib).accounts()
        assert Path(phone['folder']) == restored/'手机分发'/'默认手机'
        assert Path(phone['folder']).is_dir()
        assert Path(custom['folder']) == external
        assert {p.name: sha(p) for p in NoteAndroidLive(lib, key).output.iterdir()} == expected
    finally:
        runtime.close()

    # Incomplete Live cache (missing _MP.jpg) does not crash full library backup
    for item in output.iterdir():
        item.unlink()
    partial_archive = tmp_path / 'missing-live-cache.zip'
    library.backup(partial_archive)
    assert partial_archive.is_file()


def test_add_account_creates_and_selects_local_folder(scene, monkeypatch):
    from test_production_ui import APP
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QPushButton
    from xhs_assistant.mobile_distribution_ui import MobileAccountsWidget

    _, library, *_ = scene
    distribution = MobileDistribution(library)
    names = iter(['Sylux', '耳饰:/店?', '耳饰店', 'NUL.txt', '...'])
    monkeypatch.setattr(QInputDialog, 'getText', lambda *a, **kw: (next(names), True))

    def unexpected_picker(*args):
        pytest.fail('Adding an account should not require a folder picker')

    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', unexpected_picker)
    dialog = MobileAccountsWidget(None, distribution)
    add = next(b for b in dialog.findChildren(QPushButton) if b.text() == '添加手机')
    root = library.root.resolve() / '手机分发'
    for display, folder in [('Sylux', 'Sylux'), ('耳饰:/店?', '耳饰店'),
                            ('耳饰店', '耳饰店 (2)'), ('NUL.txt', '_NUL.txt'), ('...', '账号')]:
        add.click()
        selected = dialog.selected()
        assert selected['name'] == display and Path(selected['folder']) == root / folder
        assert (root / folder).is_dir()
    original = dialog.selected()
    renamed = distribution.save_account('新账号名', identity=original['id'])
    assert renamed['folder'] == original['folder']
    distribution.remove_account(renamed['id'])
    assert Path(renamed['folder']).is_dir()
    dialog.close()


def test_selected_accounts_versioning_retry_and_integrity(scene, tmp_path, monkeypatch):
    from datetime import datetime
    _, library, production, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key)
    distribution = MobileDistribution(library)
    roots = [tmp_path / name for name in ('手机 A', '手机 B', '手机 C')]
    for root in roots:
        root.mkdir()
    a, b, c = [distribution.save_account(root.name, str(root)) for root in roots]
    nested = roots[0] / 'nested'
    nested.mkdir()
    with pytest.raises(ValueError, match='重叠'):
        distribution.save_account('另一个账号', str(nested))
    nested.rmdir()
    motion = '缓慢放大'
    context = (track, key, motion)
    with pytest.raises(ValueError, match='重新确认'):
        distribution.distribute(*context, [a])

    def confirm(selected_motion):
        snapshot = Review(library).preview(track, key)['snapshot']
        Review(library).finish(track, key, snapshot['image_revision'], snapshot['copy_revision'],
                               live_motion=selected_motion)

    confirm(motion)
    assert distribution.ready(*context)
    assert all(not list(root.iterdir()) for root in roots)
    assert not library.query('SELECT * FROM publication_queue')
    assert production.list_drafts(track)[0]['task_category'] == '待发布'

    writer = MobileDistribution._write_note
    from hashlib import sha256
    from xhs_assistant.library import encode
    review_id = library.query('SELECT id FROM reviews WHERE draft_id=? AND valid=1', (key,))[0]['id']
    batch = NoteAndroidLive(library, key).saved_batch()
    old_version = sha256(encode([review_id, batch]).encode('utf-8')).hexdigest()
    copy = Review(library).preview(track, key)['snapshot']['copy']
    old_path, _ = writer(roots[0], key, copy, sorted(output.glob('*.jpg')), batch['files'], old_version, '')
    from xhs_assistant.mobile_distribution import set_meta
    legacy_time = '2026-11-13T11:22:33.000000+08:00'
    library.db.submit(lambda conn: set_meta(conn, 'mobile_dispatch:' + old_version, {
        a['id']: dict(folder=a['folder'], state='written', time=legacy_time),
    })).result()
    assert distribution.last_dispatch(*context)[a['id']][a['folder']] == legacy_time
    assert production.list_drafts(track)[0]['task_category'] == '已分发'
    assert distribution.latest_account_dispatches() == {a['id']: datetime.fromisoformat(legacy_time)}
    with pytest.raises(ValueError, match='一个账号目录'):
        distribution.distribute(*context, [a, b])

    with monkeypatch.context() as patch:
        def fail_one(folder, *args):
            if folder == roots[1]:
                raise OSError('fixture failure')
            return writer(folder, *args)
        patch.setattr(MobileDistribution, '_write_note', staticmethod(fail_one))
        first, = distribution.distribute(*context, [a])
        second, = distribution.distribute(*context, [b])
    assert [first['state'], second['state']] == ['written', 'failed']
    from test_production_ui import APP
    from PySide6.QtCore import Qt
    from xhs_assistant.mobile_distribution_ui import MobileDistributionDialog
    dialog = MobileDistributionDialog(None, distribution, '另一商品的笔记')
    assert '账号上次分发：20' in dialog.accounts.item(0).text()
    assert '今日分发：1 篇' in dialog.accounts.item(0).text()
    assert '账号上次分发：暂无记录 · 今日分发：0 篇' in dialog.accounts.item(1).text()
    assert '账号上次发布' not in dialog.accounts.item(0).text()
    assert a['folder'] not in dialog.accounts.item(0).text()
    assert not list(roots[1].iterdir()) and not list(roots[2].iterdir())
    existing, = distribution.distribute(*context, [a])
    retry, = distribution.distribute(*context, [b])
    assert [existing['state'], retry['state']] == ['existing', 'written']
    assert distribution.account_status(*context)[a['id']]['state'] == 'existing'
    assert distribution.last_dispatch(*context)[a['id']][a['folder']] == first['time']
    assert distribution.latest_account_dispatches() == {
        a['id']: datetime.fromisoformat(first['time']),
        b['id']: datetime.fromisoformat(retry['time']),
    }
    dialog.refresh()
    assert [dialog.accounts.item(i).data(Qt.UserRole)['id'] for i in range(3)] == [
        b['id'], a['id'], c['id'],
    ]
    assert '账号上次分发：暂无记录 · 今日分发：0 篇' in dialog.accounts.item(2).text()
    dialog.close()
    sent = Path(first['path'])
    assert sent != old_path and old_path.is_dir()
    assert not (old_path/'商品ID.txt').exists()
    assert (sent/'01_MP.jpg').read_bytes() == (output/'01_MP.jpg').read_bytes()
    text = (sent/'发布文案.txt').read_text(encoding='utf-8-sig')
    assert '标题' in text and text.endswith('\n\n1\n')
    assert {p.name for p in sent.iterdir()} == {*batch['files'], '发布文案.txt'}
    assert not list(tmp_path.glob('.xhs-dispatch-*'))

    live_ready(library, track, key, '缓慢缩小')
    new_context = (track, key, '缓慢缩小')
    assert not distribution.ready(*new_context)
    with pytest.raises(ValueError, match='重新确认'):
        distribution.distribute(*new_context, [c])
    confirm('缓慢缩小')
    assert distribution.last_dispatch(*new_context)[a['id']][a['folder']] == first['time']
    assert production.list_drafts(track)[0]['task_category'] == '待发布'
    assert distribution.distribute(*new_context, [a])[0]['path'] != first['path']
    assert production.list_drafts(track)[0]['task_category'] == '已分发'
    assert sent.is_dir()
    with monkeypatch.context() as patch:
        def fail_repeat(*args, **kwargs):
            raise OSError('同步盘暂不可用')
        patch.setattr(MobileDistribution, '_write_note', staticmethod(fail_repeat))
        assert distribution.distribute(*new_context, [a])[0]['state'] == 'failed'
    assert production.list_drafts(track)[0]['task_category'] == '已分发'
    (output/'01_MP.jpg').write_bytes(b'damaged')
    with pytest.raises(ValueError, match='重新确认'):
        distribution.distribute(*new_context, [c])
    Copywriting(library).save(track, key, 1, {'title': '修改后的标题'})
    assert not distribution.ready(*new_context)
    assert not list(roots[2].iterdir())


@pytest.mark.parametrize(('has_remaining', 'scan'), [(False, False), (True, False), (True, True)])
def test_task_list_updates_after_mobile_dispatch_and_recovers_after_restart(scene, monkeypatch, has_remaining, scan):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog
    from uuid import uuid4
    from test_production_ui import settle
    from xhs_assistant.app import MainWindow
    from xhs_assistant.library import now
    from xhs_assistant.mobile_distribution_ui import MobileDistributionDialog
    from xhs_assistant.product_widgets import PENDING_STATUSES_ROLE
    from xhs_assistant.storage import Runtime

    runtime, library, production, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    live_ready(library, track, key)
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'], live_motion='缓慢放大')
    if has_remaining:
        product = snapshot['product']['id']
        pending, = production.create_plan(production.preview(track, product, 'boost', None, 1))
        processing.run(submit((runtime, library, production, processing, track, pending, settings)),
                       settings, runner=success_runner)
        live_ready(library, track, pending)
        draft = review.preview(track, pending)['snapshot']
        review.finish(track, pending, draft['image_revision'], draft['copy_revision'], live_motion='缓慢放大')
    phone = MobileDistribution(library).save_account('测试手机')
    def select_phone(dialog):
        dialog.pickup_requested = scan
        return QDialog.Accepted
    monkeypatch.setattr(MobileDistributionDialog, 'exec', select_phone)
    monkeypatch.setattr(MobileDistributionDialog, 'selected', lambda self: [phone])
    if scan:
        from xhs_assistant.mobile_pickup_ui import MobilePickupDialog

        def confirm_scan(dialog):
            dialog.confirm.setEnabled(True)
            dialog.confirm.click()
            return dialog.result()
        monkeypatch.setattr(MobilePickupDialog, 'start', lambda self: None)
        monkeypatch.setattr(MobilePickupDialog, 'exec', confirm_scan)

    window = MainWindow(runtime)
    host = window.library
    ui = host.production
    try:
        settle(host)
        assert host.navigate('任务编排')
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('待发布'))
        settle(host)
        count = 2 if has_remaining else 1
        assert ui.tasks.count() == count
        assert ui.products.currentData(PENDING_STATUSES_ROLE) == '待处理笔记：待分发'
        ui.tasks.setCurrentRow(next(i for i in range(count) if ui.tasks.item(i).data(Qt.UserRole)['id'] == key))
        settle(host)
        assert ui.copy.key == key
        ui.content_flow.switch(3)
        assert ui.content_flow.state['mobile_confirmed']
        if not scan:
            with monkeypatch.context() as patch:
                def fail_write(*args):
                    raise OSError('模拟写入失败')
                patch.setattr(MobileDistribution, '_write_note', staticmethod(fail_write))
                ui.content_flow.distribute_mobile()
                settle(host)
                assert ui.task_filter.currentText() == '待分发' and ui.tasks.count() == count
        ui.content_flow.distribute_mobile()
        settle(host)
        assert ui.tasks.count() == 1
        if has_remaining:
            assert ui.task_filter.currentText() == '待分发' and ui.copy.key == pending
            assert ui.products.currentData(PENDING_STATUSES_ROLE) == '待处理笔记：待分发'
        else:
            assert ui.task_filter.currentText() == '已分发' and ui.copy.key == key
            assert not ui.products.currentData(PENDING_STATUSES_ROLE)
        assert '已分发 1' in ui.summary.text()
        assert bool(list(Path(phone['folder']).iterdir())) == (not scan)
    finally:
        window.close()
        host.close_service()

    restarted = MainWindow(Runtime(runtime.root))
    host = restarted.library
    ui = host.production
    try:
        settle(host)
        assert host.navigate('任务编排')
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('已分发'))
        settle(host)
        assert ui.tasks.count() == 1 and ui.copy.key == key
        host.runtime.db.submit(lambda c: c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
            (uuid4().hex, key, 'succeeded', '模拟确认', now()))).result()
        ui.refresh_review_states()
        assert ui.task_filter.currentText() == '已发布' and ui.copy.key == key
        assert '已分发 0' in ui.summary.text()
    finally:
        restarted.close()
        host.close_service()


def test_reuses_legacy_live_files_without_writing_to_legacy_directory(scene):
    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    live = NoteAndroidLive(library, key)
    files = live_ready(library, track, key)
    live.legacy_output.parent.mkdir()
    files.rename(live.legacy_output)
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'])
    assert not live.output.exists()
    assert MobileDistribution(library).ready(track, key, '缓慢放大')


def test_huawei_distribution_repacks_once_and_preserves_motion(scene, monkeypatch):
    from test_production_ui import APP
    from PySide6.QtWidgets import QInputDialog, QPushButton
    from xhs_assistant.android_motion import split_motion_photo
    from xhs_assistant.android_photo_metadata import PRESET_TAGS, _read, load_camera_presets
    from xhs_assistant.note_android_live import HUAWEI_PRESETS, tool_paths
    from xhs_assistant.mobile_distribution_ui import MobileAccountsWidget

    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key)
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'])
    context = (track, key, '缓慢放大')
    distribution = MobileDistribution(library)
    phone = distribution.save_account('华为')
    universal, = distribution.distribute(*context, [phone])
    original = (output / '01_MP.jpg').read_bytes()
    assert (Path(universal['path']) / '01_MP.jpg').read_bytes() == original

    panel = MobileAccountsWidget(None, distribution)
    monkeypatch.setattr(QInputDialog, 'getItem', lambda *a, **kw: ('华为（鸿蒙）／荣耀', True))
    next(button for button in panel.findChildren(QPushButton) if button.text() == '设置 Live 格式').click()
    huawei = panel.selected()
    panel.close()
    assert huawei['live_format'] == 'huawei'
    assert not distribution.account_status(*context)
    with pytest.raises(ValueError, match='设置|已变化'):
        distribution.distribute(*context, [phone])

    result, = distribution.distribute(*context, [huawei])
    assert result['state'] == 'written' and result['path'] != universal['path']
    path = Path(result['path'])
    sent = (path / '01_MP.jpg').read_bytes()
    _, video = split_motion_photo(original)
    assert split_motion_photo(sent)[1] == video
    _, exiftool, presets_path = tool_paths()
    actual = _read(exiftool, path.parent, str(path / '01_MP.jpg'), [f'-EXIF:{tag}' for tag in PRESET_TAGS])
    presets = load_camera_presets(presets_path.with_name(HUAWEI_PRESETS))
    assert len(presets) == 20
    assert any(actual == {**preset, **{tag: pytest.approx(preset[tag], rel=1e-4) for tag in PRESET_TAGS[2:]}}
               for preset in presets)
    assert b'GCamera:MotionPhoto=' not in sent
    assert sent[-20:].strip() == f'LIVE_{len(video) + 20}'.encode()
    assert (output / '01_MP.jpg').read_bytes() == original
    assert (path / '发布文案.txt').read_bytes() == (Path(universal['path']) / '发布文案.txt').read_bytes()

    def unexpected_repack(*args, **kwargs):
        pytest.fail('An intact package should be reused without repacking')

    monkeypatch.setattr('xhs_assistant.mobile_distribution.write_motion_photo', unexpected_repack)
    repeated, = distribution.distribute(*context, [huawei])
    assert repeated['state'] == 'existing' and repeated['path'] == result['path']
    assert distribution.last_dispatch(*context)[huawei['id']][huawei['folder']] == result['time']

    # An old Huawei package may be the only surviving local dispatch record.
    current = library.db.submit(lambda c: distribution._confirmed(c, *context, verify=False)).result()
    from xhs_assistant.mobile_distribution import dispatched_drafts
    def clear_earlier_records(c):
        c.execute('DELETE FROM app_meta WHERE key IN (?, ?)',
                  ('mobile_last_dispatch:' + key, 'mobile_dispatch:' + current[3]))
        return dispatched_drafts(c, track)
    assert library.db.submit(clear_earlier_records).result() == {key}
    assert distribution.last_dispatch(*context)[huawei['id']][huawei['folder']] == result['time']

    (path / '01_MP.jpg').write_bytes(b'changed')
    failed, = distribution.distribute(*context, [huawei])
    assert failed['state'] == 'failed'
    assert (path / '01_MP.jpg').read_bytes() == b'changed'


def test_huawei_base_can_be_distributed_to_any_phone_after_account_selection(scene):
    from test_production_ui import APP
    from xhs_assistant.android_motion import split_motion_photo
    from xhs_assistant.mobile_distribution_ui import MobileDistributionDialog

    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key, profile='huawei')
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'])
    service = MobileDistribution(library)
    huawei, xiaomi, redmi = [service.save_account(name) for name in ('华为', '小米', '红米')]
    service.set_live_format(huawei['id'], 'huawei')
    library.db.submit(lambda c: c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
        ('f'*24, '', '账号昵称', '上一篇', '2026-11-17T15:02:33'))).result()
    service.bind_qianfan(xiaomi['id'], nickname='账号昵称')
    huawei, xiaomi, redmi = service.accounts()
    dialog = MobileDistributionDialog(None, service, '准备分发')
    try:
        assert dialog.accounts.count() == 3
        text = dialog.accounts.item(1).text()
        assert '账号上次分发：暂无记录 · 今日分发：0 篇' in text
        assert '账号上次发布' not in text
        assert xiaomi['folder'] not in text
    finally:
        dialog.close()
    original = (output/'01_MP.jpg').read_bytes()
    context = (track, key, '缓慢放大')
    direct, = service.distribute(*context, [huawei])
    converted, = service.distribute(*context, [xiaomi])
    assert direct['state'] == converted['state'] == 'written'
    universal = (Path(converted['path'])/'01_MP.jpg').read_bytes()
    assert split_motion_photo(universal)[1] == split_motion_photo(original)[1]
    assert b'GCamera:MotionPhoto=' in universal
    from io import BytesIO
    from PIL import Image
    from xhs_assistant.android_photo_metadata import PRESET_TAGS, _read, load_camera_presets
    from xhs_assistant.note_android_live import normalize_camera_presets, tool_paths
    huawei_cover, huawei_video = split_motion_photo((Path(direct['path'])/'01_MP.jpg').read_bytes())
    assert huawei_video == split_motion_photo(original)[1]
    with Image.open(BytesIO(huawei_cover)) as picture:
        assert picture.getexif()[272] == 'REA-AN00'
    _, exiftool, presets_path = tool_paths()
    actual = _read(exiftool, Path(converted['path']).parent, str(Path(converted['path'])/'01_MP.jpg'),
                   [f'-EXIF:{tag}' for tag in PRESET_TAGS])
    assert (actual['Make'], actual['Model']) == ('Xiaomi', 'Xiaomi 17 Pro')
    xiaomi_presets = normalize_camera_presets(load_camera_presets(presets_path))
    assert any(actual == {**preset, **{tag: pytest.approx(preset[tag], rel=1e-4) for tag in PRESET_TAGS[2:]}}
               for preset in xiaomi_presets)
    assert original == (output/'01_MP.jpg').read_bytes()
    assert service.distribute(*context, [xiaomi])[0]['state'] == 'existing'


def test_latest_publication_uses_unambiguous_aliases_of_bound_id(scene):
    from datetime import datetime

    _, library, *_ = scene
    service = MobileDistribution(library)
    phone = service.save_account('测试手机')

    def seed(c):
        c.executemany('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)', [
            ('a'*24, '123', '原昵称', '旧笔记', '2026-11-15T12:00:00'),
            ('b'*24, '123', '新昵称', '已确认账号的笔记', '2026-11-15T13:00:00'),
            ('c'*24, '', '新昵称', '刚采集的笔记', '2026-11-16T12:30:00'),
            ('d'*24, '123', '冲突昵称', '另一条历史笔记', '2026-11-15T14:00:00'),
            ('e'*24, '456', '冲突昵称', '同名账号', '2026-11-17T12:00:00'),
            ('f'*24, '', '冲突昵称', '身份未确认', '2026-11-17T13:00:00'),
        ])
    library.db.submit(seed).result()
    service.bind_qianfan(phone['id'], '123')
    assert service.latest_account_publications()[phone['id']] == datetime.fromisoformat('2026-11-16T12:30:00+08:00')


@pytest.mark.parametrize('receipts', ['legacy', 'legacy_two_formats', 'legacy_reused_format', 'new'])
def test_nickname_binding_keeps_stable_identity_and_recovers_version_receipt(scene, receipts, monkeypatch):
    from xhs_assistant.qianfan import reconcile

    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    live_ready(library, track, key)
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'])
    service = MobileDistribution(library)
    phone = service.save_account('测试手机')
    context = (track, key, '缓慢放大')
    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: '2026-11-17T12:00:00+08:00')
    library.db.submit(lambda c: c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
        ('a'*24, '123', '原昵称', '历史标题', '2026-11-16T15:00:00'))).result()
    if receipts == 'new':
        service.bind_qianfan(phone['id'], nickname='原昵称')
        phone, = service.accounts()
    if receipts in ('legacy_two_formats', 'legacy_reused_format'):
        service.set_live_format(phone['id'], 'huawei')
        phone, = service.accounts()
        assert service.distribute(*context, [phone])[0]['state'] == 'written'
        service.set_live_format(phone['id'], 'universal')
        phone, = service.accounts()
        monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: '2026-11-17T07:00:00+00:00')
    delivered, = service.distribute(*context, [phone])
    assert delivered['state'] == 'written'
    if receipts == 'legacy_reused_format':
        service.set_live_format(phone['id'], 'huawei')
        phone, = service.accounts()
        monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: '2026-11-17T16:00:00+08:00')
        reused, = service.distribute(*context, [phone])
        assert reused['state'] == 'existing'
        assert reused['time'] == '2026-11-17T12:00:00+08:00'
        assert service.last_dispatch(*context)[phone['id']][phone['folder']] == delivered['time']
    if receipts != 'new':
        library.db.submit(lambda c: c.execute('DELETE FROM app_meta WHERE key=?',
            ('mobile_last_dispatch:' + key,))).result()
        service.bind_qianfan(phone['id'], nickname='原昵称')
    assert library.query('SELECT account_id,sent_at FROM qianfan_dispatch WHERE draft_id=?', (key,)) == [
        {'account_id': '123', 'sent_at': '2026-11-17T12:00:00+08:00'}]
    note = 'b'*24
    def renamed(c):
        c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                  (note, '123', '改后的昵称', snapshot['copy']['title'], '2026-11-17T12:01:00'))
        c.execute('INSERT INTO qianfan_products VALUES (?,?)', (note, snapshot['product']['external_id']))
        reconcile(c)
    library.db.submit(renamed).result()
    assert library.query('SELECT draft_id FROM qianfan_notes WHERE id=?', (note,)) == [{'draft_id': key}]


def test_today_account_dispatch_counts_and_dialog_display(scene, monkeypatch):
    from datetime import date
    from test_production_ui import APP
    from xhs_assistant.mobile_distribution import set_meta
    from xhs_assistant.mobile_distribution_ui import MobileDistributionDialog

    _, library, *_ = scene
    service = MobileDistribution(library)
    phone_a = service.save_account('小米k50')
    phone_b = service.save_account('华为90')
    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: '2026-11-27T13:15:00+08:00')

    def seed(c):
        # 2026-11-27 Beijing time (UTC+8):
        # - draft1 -> phone_a (UTC 2026-11-26T16:30:00+00:00 == 2026-11-27 00:30:00+08:00)
        # - draft2 -> phone_a across two folders/timestamps (same draft must count once)
        # - draft3 -> phone_a yesterday (UTC 2026-11-26T15:59:59+00:00 == 2026-11-26 23:59:59+08:00)
        # - legacy1 -> phone_a today, plus duplicate timestamp matching draft1 (must not double count)
        # - draft2 -> phone_b today
        set_meta(c, 'mobile_last_dispatch:draft1', {
            phone_a['id']: {phone_a['folder']: '2026-11-26T16:30:00+00:00'},
        })
        set_meta(c, 'mobile_last_dispatch:draft2', {
            phone_a['id']: {
                phone_a['folder']: '2026-11-27T10:00:00+08:00',
                phone_a['folder'] + '-alt': '2026-11-27T11:00:00+08:00',
            },
            phone_b['id']: {phone_b['folder']: '2026-11-27T09:00:00+08:00'},
        })
        set_meta(c, 'mobile_last_dispatch:draft3', {
            phone_a['id']: {phone_a['folder']: '2026-11-26T15:59:59+00:00'},
        })
        set_meta(c, 'mobile_dispatch:legacy-same-ts', {
            phone_a['id']: {'state': 'written', 'time': '2026-11-26T16:30:00+00:00'},
        })
        set_meta(c, 'mobile_dispatch:legacy-extra', {
            phone_a['id']: {'state': 'written', 'time': '2026-11-27T12:00:00+08:00'},
            phone_b['id']: {'state': 'failed', 'time': '2026-11-27T12:30:00+08:00'},
        })

    library.db.submit(seed).result()
    assert service.today_account_dispatch_counts() == {phone_a['id']: 3, phone_b['id']: 1}
    assert service.today_account_dispatch_counts(date(2026, 11, 26)) == {phone_a['id']: 1}

    dialog = MobileDistributionDialog(None, service, '测试统计')
    try:
        items = [dialog.accounts.item(i).text() for i in range(dialog.accounts.count())]
        assert items == [
            '小米k50 · 安卓通用\n账号上次分发：2026-11-27 12:00:00 · 今日分发：3 篇',
            '华为90 · 安卓通用\n账号上次分发：2026-11-27 09:00:00 · 今日分发：1 篇',
        ]
        assert phone_a['folder'] not in items[0]
        assert '账号上次发布' not in items[0]
    finally:
        dialog.close()


def test_huawei_to_universal_version_bump_ignores_pre_upgrade_directory(scene):
    from io import BytesIO
    from PIL import Image
    from xhs_assistant.android_motion import split_motion_photo
    from xhs_assistant.library import sha
    from xhs_assistant.mobile_distribution import set_meta

    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key, profile='huawei')
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'])
    service = MobileDistribution(library)
    xiaomi = service.save_account('小米手机')
    context = (track, key, '缓慢放大')

    current = library.db.submit(lambda c: service._confirmed(c, *context, verify=False)).result()
    _, files, hashes, legacy_version, product_id, _, assigned = current
    assert assigned == 'huawei'

    legacy_path, _ = MobileDistribution._write_note(
        Path(xiaomi['folder']),
        key,
        snapshot['copy'],
        files,
        hashes,
        legacy_version,
        product_id,
    )
    legacy_hashes = {name: sha(legacy_path / name) for name in hashes}
    library.db.submit(lambda c: set_meta(c, 'mobile_dispatch:' + legacy_version, {
        xiaomi['id']: {
            'folder': xiaomi['folder'],
            'state': 'written',
            'time': '2026-11-26T12:00:00+08:00',
            'media_hashes': legacy_hashes,
        },
    })).result()

    written, = service.distribute(*context, [xiaomi])
    assert written['state'] == 'written'
    assert Path(written['path']) != legacy_path
    assert legacy_path.is_dir()
    cover, _ = split_motion_photo((Path(written['path']) / '01_MP.jpg').read_bytes())
    with Image.open(BytesIO(cover)) as img:
        assert (img.getexif()[271], img.getexif()[272]) == ('Xiaomi', 'Xiaomi 17 Pro')

    repeated, = service.distribute(*context, [xiaomi])
    assert repeated['state'] == 'existing'
    assert repeated['path'] == written['path']
    assert service.account_status(*context)[xiaomi['id']]['state'] == 'existing'


def test_today_account_dispatch_counts_deduplicates_same_day_re_dispatch_and_pickup(scene, monkeypatch):
    from xhs_assistant.mobile_distribution import get_meta, set_meta, sync_package_version

    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    live_ready(library, track, key)
    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'])
    service = MobileDistribution(library)
    phone_a = service.save_account('小米k50')
    context = (track, key, '缓慢放大')

    timestamps = iter([
        '2026-11-27T10:00:00+08:00',  # first directory dispatch
        '2026-11-27T10:05:00+08:00',  # same-day QR pickup
        '2026-11-27T11:00:00+08:00',  # same-day edit + re-confirm + re-distribute
    ])
    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: next(timestamps))

    first, = service.distribute(*context, [phone_a])
    assert first['state'] == 'written'

    # Strip draft_id from the first mobile_dispatch:* record to verify legacy reverse-lookup as well.
    current_v1 = library.db.submit(lambda c: service._confirmed(c, *context, verify=False)).result()
    first_dispatch_key = 'mobile_dispatch:' + sync_package_version(current_v1[3], 'universal', current_v1[6])

    def strip_draft_id(c):
        records = get_meta(c, first_dispatch_key, {})
        records[phone_a['id']].pop('draft_id', None)
        set_meta(c, first_dispatch_key, records)

    library.db.submit(strip_draft_id).result()

    pickup = service.prepare_pickup(*context, phone_a)
    try:
        service.confirm_pickup(pickup)
    finally:
        pickup.close()

    from xhs_assistant.content_progress import ContentProgress
    Copywriting(library).save(track, key, snapshot['copy_revision'], {'title': '当天微调后的标题'})
    updated_snapshot = review.preview(track, key)['snapshot']
    ContentProgress(library).confirm(track, key, 'copy', updated_snapshot['copy_revision'])
    review.finish(track, key, updated_snapshot['image_revision'], updated_snapshot['copy_revision'])
    second, = service.distribute(*context, [phone_a])
    assert second['state'] == 'written'

    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: '2026-11-27T12:00:00+08:00')
    assert service.today_account_dispatch_counts() == {phone_a['id']: 1}
