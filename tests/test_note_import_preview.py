import json
import os
from io import BytesIO
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from xhs_assistant.importers import NOTE_IMAGE_ORDER_WARNING, Candidate, ImageInput
from xhs_assistant.library import Library
from xhs_assistant.library_ui import ImportPreview
from xhs_assistant.note_import_preview_ui import ImageZoomDialog, _ThumbnailCache
from xhs_assistant.storage import Runtime
from xhs_assistant.topics import Topics

APP = QApplication.instance() or QApplication([])


def _png_bytes(color, size=(40, 40)):
    buf = BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


def _make_workbook(path, rows):
    from xml.sax.saxutils import escape

    headers = ['笔记ID', '笔记标题', '笔记正文', '笔记话题', '笔记图片', '笔记链接']
    lines = ['<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
    for row_idx, row in enumerate([headers, *rows], 1):
        cells = []
        for col_idx, val in enumerate(row):
            col = chr(65 + col_idx)
            cells.append(f'<c r="{col}{row_idx}" t="inlineStr"><is><t>{escape(val)}</t></is></c>')
        lines.append(f'<row r="{row_idx}">{"".join(cells)}</row>')
    lines.append('</sheetData></worksheet>')
    with ZipFile(path, 'w') as z:
        z.writestr(
            'xl/workbook.xml',
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="笔记" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            'xl/_rels/workbook.xml.rels',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        z.writestr('xl/worksheets/sheet1.xml', ''.join(lines))
    return path


def _make_zip(path, entries):
    with ZipFile(path, 'w') as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return path


def test_bulk_check_leaves_unverified_image_order_for_manual_review():
    checked = Candidate('note', 'n1', '已核验', body='正文', selected=False)
    unverified = Candidate('note', 'n2', '图序待核对', body='正文',
                           warnings=[NOTE_IMAGE_ORDER_WARNING], selected=False)
    dialog = ImportPreview(None, [checked, unverified], '耳饰')
    try:
        workbench = dialog.workbench
        workbench._set_visible_checked(True)
        assert [draft.selected for draft in workbench.drafts] == [True, False]
        workbench.note_list.item(1).setCheckState(Qt.Checked)
        assert workbench.drafts[1].selected
    finally:
        dialog.close()


def test_note_import_preview_edit_images_copy_sampling_and_commit(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track = lib.save_track('耳饰')
        img1 = _png_bytes('red')
        img2 = _png_bytes('green')
        img3 = _png_bytes('blue')
        img4 = _png_bytes('yellow')

        archive = _make_zip(tmp_path / 'notes.zip', {
            'n1_1.png': img1,
            'n1_2.png': img2,
            'n1_3.png': img3,
            'n2_1.png': img4,
            'n3_1.png': img1,
        })
        workbook = _make_workbook(tmp_path / 'notes.xlsx', [
            ['n1', '原标题一', '第一行\\n第二行', '旧标签, 保留标签', 'n1_1.png, n1_2.png, n1_3.png', 'https://xhs.test/1'],
            ['n2', '待跳过笔记', '跳过正文', '跳过标签', 'n2_1.png', 'https://xhs.test/2'],
            ['n3', '原样保留笔记', '原样正文', '原样标签', 'n3_1.png', 'https://xhs.test/3'],
        ])
        orig_xlsx = workbook.read_bytes()
        orig_zip = archive.read_bytes()

        items = lib.preview(track, 'note', workbook, archive)
        dialog = ImportPreview(None, items, '耳饰')
        wb = dialog.workbench
        assert wb is not None
        assert dialog.table is None
        assert wb.note_list.count() == 3
        assert wb.body_edit.toPlainText() == '第一行\n第二行'
        assert wb.image_gallery.count() == 3

        # Edit note 1 fields & sampling
        wb.title_edit.setText('预编辑后的标题一')
        wb.body_edit.setPlainText('精简后的正文')
        wb.topics_edit.setPlainText('保留标签, 新增标签')
        wb.link_edit.setText('https://xhs.test/1-edited')
        wb.sampling_buttons['title'].click()
        assert wb.sampling_labels['title'].text() == '已移出随机池'

        # Remove 2nd image, verify restore puts it back in original position, then remove again and reorder
        wb.image_gallery.item(1).setSelected(True)
        wb.remove_image_button.click()
        assert wb.image_gallery.count() == 2
        assert [i.name for i in wb.drafts[0].images] == ['n1_1.png', 'n1_3.png']
        assert '1' in wb.restore_images_button.text()

        wb.restore_images_button.click()
        assert [i.name for i in wb.drafts[0].images] == ['n1_1.png', 'n1_2.png', 'n1_3.png']

        wb.image_gallery.clearSelection()
        wb.image_gallery.item(1).setSelected(True)
        wb.remove_image_button.click()
        assert [i.name for i in wb.drafts[0].images] == ['n1_1.png', 'n1_3.png']

        # Reorder remaining images: move index 1 left to index 0
        wb.image_gallery.clearSelection()
        wb.image_gallery.item(1).setSelected(True)
        wb.move_left_button.click()
        assert [i.name for i in wb.drafts[0].images] == ['n1_3.png', 'n1_1.png']

        # Move to note 2 and skip it via "跳过并看下一篇"
        wb.next_button.click()
        assert wb.note_list.currentRow() == 1
        wb.skip_next_button.click()
        assert wb.drafts[1].selected is False
        assert wb.note_list.currentRow() == 2
        assert '确认导入（2 篇）' == dialog.ok_button.text()

        # Commit selected items
        selected = dialog.selected_items()
        report = lib.import_items(track, selected)
        assert report['added'] == 2
        assert report['skipped'] == 1
        assert report['failed'] == []

        notes = {n['external_id']: n for n in lib.list_notes(track)}
        assert set(notes) == {'n1', 'n3'}

        n1 = notes['n1']
        assert n1['title'] == '预编辑后的标题一'
        assert n1['body'] == '精简后的正文'
        assert n1['topics'] == '保留标签, 新增标签'
        n1_versions = lib.note_versions(n1['id'])
        assert len(n1_versions) == 1
        assert n1_versions[0]['link'] == 'https://xhs.test/1-edited'

        # Verify image order and that removed image (n1_2.png / green) & skipped note image (n2_1.png / yellow)
        # were NEVER staged into assets
        n1_paths = lib.paths(n1['images'])
        assert [p.read_bytes() for p in n1_paths] == [img3, img1]
        all_asset_bytes = {lib.paths([a['id']])[0].read_bytes() for a in lib.query('SELECT id FROM assets')}
        assert img2 not in all_asset_bytes
        assert img4 not in all_asset_bytes

        # Verify sampling state persisted
        st = lib.sampling_state(track, n1['id'])
        assert st['title']['enabled'] is False
        assert st['body']['enabled'] is True

        # Verify topic library synced only kept/edited topics
        topic_names = {t['name'] for t in Topics(lib).list(track)}
        assert topic_names == {'保留标签', '新增标签', '原样标签'}

        # Verify original source files untouched
        assert workbook.read_bytes() == orig_xlsx
        assert archive.read_bytes() == orig_zip
    finally:
        runtime.close()


def test_duplicate_note_edited_in_preview_becomes_new_version(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track = lib.save_track('项链')
        archive = _make_zip(tmp_path / 'dup.zip', {'a.png': _png_bytes('red'), 'b.png': _png_bytes('blue')})
        workbook = _make_workbook(tmp_path / 'dup.xlsx', [
            ['n1', '初始标题', '初始正文', '标签A', 'a.png, b.png', 'https://xhs.test/dup'],
        ])

        first = lib.preview(track, 'note', workbook, archive)
        assert lib.import_items(track, first)['added'] == 1

        # Re-preview same Excel+ZIP -> starts as duplicate & unchecked, hidden from default 待筛选 view
        second = lib.preview(track, 'note', workbook, archive)
        dialog = ImportPreview(None, second, '项链')
        wb = dialog.workbench
        assert wb.filter_combo.currentText() == wb.FILTER_PENDING
        assert wb.note_list.count() == 0
        assert '已全部自动跳过' in wb.header_info.text()
        assert wb.drafts[0].effective_status() == '重复，跳过'
        assert wb.drafts[0].selected is False
        assert dialog.ok_button.isEnabled() is False

        wb.filter_combo.setCurrentText(wb.FILTER_DUPLICATES)
        assert wb.note_list.count() == 1
        wb.sampling_buttons['title'].click()
        assert wb.drafts[0].selected and wb.drafts[0].effective_status() == '仅更新随机池'
        assert dialog.ok_button.isEnabled() is True
        assert dialog.ok_button.text() == '确认更新随机池（1 篇）'
        assert '仅更新随机池 1 篇' in dialog.summary_label.text()

        # Toggling back to original unchecks the duplicate and disables confirm button again
        wb.sampling_buttons['title'].click()
        assert wb.drafts[0].effective_status() == '重复，跳过'
        assert wb.drafts[0].selected is False
        assert dialog.ok_button.isEnabled() is False

        # Toggle title off again and commit
        wb.sampling_buttons['title'].click()
        assert dialog.ok_button.isEnabled() is True
        assert lib.import_items(track, dialog.selected_items())['sampling_updated'] == 1
        note_id = lib.list_notes(track)[0]['id']
        assert not lib.sampling_state(track, note_id)['title']['enabled']
        assert lib.sampling_state(track, note_id)['body']['enabled'] is True
        assert len(lib.note_versions(note_id)) == 1

        # Re-submitting unchanged sampling does not falsely count as sampling_updated
        noop_items = lib.preview(track, 'note', workbook, archive)
        noop_items[0].selected = True
        noop_items[0].sampling = {'title': False}
        noop_report = lib.import_items(track, noop_items)
        assert noop_report.get('sampling_updated', 0) == 0
        assert noop_report['skipped'] == 1

        # Third preview: restoring title enables confirm button and persists restored state
        third = lib.preview(track, 'note', workbook, archive)
        dialog3 = ImportPreview(None, third, '项链')
        wb3 = dialog3.workbench
        wb3.filter_combo.setCurrentText(wb3.FILTER_DUPLICATES)
        assert wb3.sampling_buttons['title'].text() == '恢复随机'
        wb3.sampling_buttons['title'].click()
        assert wb3.drafts[0].selected and wb3.drafts[0].effective_status() == '仅更新随机池'
        assert dialog3.ok_button.isEnabled() is True
        assert lib.import_items(track, dialog3.selected_items())['sampling_updated'] == 1
        assert lib.sampling_state(track, note_id)['title']['enabled'] is True
        assert len(lib.note_versions(note_id)) == 1

        # Edit title -> transitions to new version and auto-selects
        wb.title_edit.setText('修改后的版本二标题')
        assert wb.drafts[0].effective_status() == '新增来源版本（已编辑）'
        assert wb.drafts[0].selected is True
        assert dialog.ok_button.isEnabled() is True

        report = lib.import_items(track, dialog.selected_items())
        assert report['versions'] == 1
        note_id = lib.list_notes(track)[0]['id']
        versions = lib.note_versions(note_id)
        assert len(versions) == 2
        assert versions[0]['title'] == '修改后的版本二标题'
        assert versions[1]['title'] == '初始标题'
    finally:
        runtime.close()


def test_filters_empty_images_warning_reset_and_discard_guard(tmp_path, monkeypatch):
    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track = lib.save_track('戒指')
        archive = _make_zip(tmp_path / 'f.zip', {'a.png': _png_bytes('red')})
        workbook = _make_workbook(tmp_path / 'f.xlsx', [
            ['n1', '正常笔记', '正文一', '标签1', 'a.png', ''],
            ['n2', '', '缺标题笔记', '标签2', 'missing.png', ''],
        ])
        items = lib.preview(track, 'note', workbook, archive)
        dialog = ImportPreview(None, items, '戒指')
        wb = dialog.workbench

        # Filter checks
        wb.filter_combo.setCurrentText(wb.FILTER_WARNINGS)
        assert wb.note_list.count() == 1
        assert wb.note_list.item(0).data(Qt.UserRole) == 1

        wb.filter_combo.setCurrentText(wb.FILTER_PENDING)
        wb.search_input.setText('正常')
        assert wb.note_list.count() == 1
        assert wb.note_list.item(0).data(Qt.UserRole) == 0
        wb.search_input.clear()
        assert wb.note_list.count() == 2

        # Bulk buttons
        wb.select_all_button.click()
        assert all(d.selected for d in wb.drafts)
        wb.clear_selection_button.click()
        assert not any(d.selected for d in wb.drafts)
        wb.select_new_only_button.click()
        assert [d.selected for d in wb.drafts] == [True, False]

        # Removing all images adds warning; resetting note clears all edits
        wb.note_list.setCurrentRow(0)
        wb.image_gallery.item(0).setSelected(True)
        wb.remove_image_button.click()
        assert '无图片，可稍后补充' in wb.drafts[0].current_warnings()
        assert not wb.warning_label.isHidden()

        wb.title_edit.setText('临时修改')
        wb.reset_note_button.click()
        assert wb.title_edit.text() == '正常笔记'
        assert len(wb.drafts[0].images) == 1
        assert '无图片，可稍后补充' not in wb.drafts[0].current_warnings()
        assert not wb.has_modifications()

        # Without modifications, reject closes without confirmation prompt
        prompts = []
        monkeypatch.setattr(QMessageBox, 'exec', lambda box: prompts.append(box.text()) or 0)
        dialog.reject()
        assert prompts == []

        # With modifications, reject prompts confirmation
        dialog2 = ImportPreview(None, lib.preview(track, 'note', workbook, archive), '戒指')
        dialog2.workbench.title_edit.setText('改动过')
        choice = {'discard': False}

        def fake_prompt(box):
            prompts.append(box.text())
            target = '放弃修改' if choice['discard'] else '继续编辑'
            next(b for b in box.buttons() if b.text() == target).click()
            return 0

        monkeypatch.setattr(QMessageBox, 'exec', fake_prompt)
        dialog2.show()
        dialog2.reject()
        assert len(prompts) == 1
        assert dialog2.isVisible()

        choice['discard'] = True
        dialog2.reject()
        assert len(prompts) == 2
        assert not dialog2.isVisible()
    finally:
        runtime.close()


def test_product_import_preview_remains_table_and_zoom_dialog_steps(tmp_path):
    p1 = tmp_path / '1.png'
    p2 = tmp_path / '2.png'
    p1.write_bytes(_png_bytes('red'))
    p2.write_bytes(_png_bytes('blue'))

    # Product preview keeps lightweight table UI
    products = [Candidate('product', 'P001', '测试商品', images=[ImageInput(str(p1))])]
    dialog = ImportPreview(None, products, '耳饰')
    assert dialog.workbench is None
    assert dialog.table is not None
    dialog.table.item(0, 1).setText('P002')
    selected = dialog.selected_items()
    assert selected[0].external_id == 'P002'

    # Zoom lightbox steps through images
    zoom = ImageZoomDialog(None, [ImageInput(str(p1)), ImageInput(str(p2))], 0, _ThumbnailCache())
    assert '第 1 / 2 张' in zoom.caption.text()
    assert not zoom.prev_button.isEnabled() and zoom.next_button.isEnabled()
    zoom.next_button.click()
    assert '第 2 / 2 张' in zoom.caption.text()
    assert zoom.prev_button.isEnabled() and not zoom.next_button.isEnabled()
    zoom.close()


def test_import_preview_remembers_skipped_notes_and_supports_recovery(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track = lib.save_track('耳饰')
        archive1 = _make_zip(tmp_path / 'day1.zip', {
            'a.png': _png_bytes('red'),
            'b.png': _png_bytes('green'),
            'c.png': _png_bytes('blue'),
        })
        wb1_path = _make_workbook(tmp_path / 'day1.xlsx', [
            ['noteA', '笔记A', '正文A', '标签A', 'a.png', 'https://xhs.test/a'],
            ['noteB', '笔记B', '正文B', '标签B', 'b.png', 'https://xhs.test/b'],
            ['noteC', '笔记C', '正文C', '标签C', 'c.png', 'https://xhs.test/c'],
        ])

        dialog1 = ImportPreview(None, lib.preview(track, 'note', wb1_path, archive1), '耳饰')
        wb1 = dialog1.workbench
        assert wb1.filter_combo.currentText() == wb1.FILTER_PENDING
        assert wb1.note_list.count() == 3

        # Skip noteB via "跳过并看下一篇" and commit
        wb1.note_list.setCurrentRow(1)
        wb1.skip_next_button.click()
        assert wb1.drafts[1].selected is False
        assert '记住剔除 1 篇' in dialog1.summary_label.text()
        report1 = lib.import_items(track, dialog1.selected_items())
        assert report1['added'] == 2
        assert report1['skipped'] == 1
        assert report1['excluded'] == 1
        assert {n['external_id'] for n in lib.list_notes(track)} == {'noteA', 'noteC'}

        # Day 2: re-import A (duplicate), B (even with modified title/body!), and D (new)
        archive2 = _make_zip(tmp_path / 'day2.zip', {
            'a.png': _png_bytes('red'),
            'b2.png': _png_bytes('yellow'),
            'd.png': _png_bytes('purple'),
        })
        wb2_path = _make_workbook(tmp_path / 'day2.xlsx', [
            ['noteA', '笔记A', '正文A', '标签A', 'a.png', 'https://xhs.test/a'],
            ['noteB', '笔记B改了标题', '正文B也改了', '标签B2', 'b2.png', 'https://xhs.test/b'],
            ['noteD', '新笔记D', '正文D', '标签D', 'd.png', 'https://xhs.test/d'],
        ])
        items2 = lib.preview(track, 'note', wb2_path, archive2)
        assert items2[0].status == '重复，跳过' and not items2[0].selected
        assert items2[1].status == '曾剔除，跳过' and not items2[1].selected
        assert items2[1].previously_excluded is True and items2[1].excluded_reason == 'import_skipped'
        assert items2[2].status == '新增' and items2[2].selected

        dialog2 = ImportPreview(None, items2, '耳饰')
        wb2 = dialog2.workbench
        # Default "待筛选" view ONLY shows noteD!
        assert wb2.filter_combo.currentText() == wb2.FILTER_PENDING
        assert wb2.note_list.count() == 1
        assert wb2.note_list.item(0).data(Qt.UserRole) == 2
        assert '待筛选 1 篇' in wb2.stats_label.text()
        assert '重复跳过 1 篇' in wb2.stats_label.text()
        assert '曾剔除跳过 1 篇' in wb2.stats_label.text()

        # Filter dropdown has no "全部" mixing skipped items back in; 待筛选 hides both duplicates and previously excluded
        filter_options = [wb2.filter_combo.itemText(i) for i in range(wb2.filter_combo.count())]
        assert '全部' not in filter_options
        assert filter_options == ['待筛选', '将导入', '需核对', '重复跳过', '曾剔除']
        wb2.select_new_only_button.click()
        assert [d.selected for d in wb2.drafts] == [False, False, True]

        # Switch to "重复跳过" -> only noteA is shown
        wb2.filter_combo.setCurrentText(wb2.FILTER_DUPLICATES)
        assert wb2.note_list.count() == 1
        assert wb2.note_list.item(0).data(Qt.UserRole) == 0

        # Switch to "曾剔除" view -> only noteB is shown, with exclusion reason
        wb2.filter_combo.setCurrentText(wb2.FILTER_EXCLUDED)
        assert wb2.note_list.count() == 1
        assert wb2.note_list.item(0).data(Qt.UserRole) == 1
        assert '曾在导入筛选中剔除' in wb2.header_info.text()

        # User changes mind: re-checks noteB -> status transitions immediately and removes from exclusion on import
        wb2.note_list.item(0).setCheckState(Qt.Checked)
        assert wb2.drafts[1].effective_status() == '重新导入（曾剔除）'
        assert '重新导入（曾剔除）' in wb2.header_info.text()
        assert dialog2.ok_button.text() == '确认导入（2 篇）'

        report2 = lib.import_items(track, dialog2.selected_items())
        assert report2['added'] == 2
        assert report2['excluded'] == 0
        assert {n['external_id'] for n in lib.list_notes(track)} == {'noteA', 'noteB', 'noteC', 'noteD'}
        assert lib.query('SELECT * FROM excluded_notes WHERE track_id=?', (track,)) == []

        # Re-previewing noteB now recognizes it as active duplicate, not previously excluded
        items3 = lib.preview(track, 'note', wb2_path, archive2)
        assert items3[1].status == '重复，跳过'
        assert items3[1].previously_excluded is False
    finally:
        runtime.close()


def test_deleted_note_remembered_as_excluded_and_track_isolated(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track1 = lib.save_track('耳饰')
        track2 = lib.save_track('项链')
        archive = _make_zip(tmp_path / 'del.zip', {'b.png': _png_bytes('green')})
        wb_path = _make_workbook(tmp_path / 'del.xlsx', [
            ['noteB', '被删笔记', '正文B', '标签', 'b.png', 'https://xhs.test/b'],
        ])

        assert lib.import_items(track1, lib.preview(track1, 'note', wb_path, archive))['added'] == 1
        note_id = lib.list_notes(track1)[0]['id']
        assert lib.delete_notes(track1, [note_id]) == 1

        # Re-preview in track1 -> remembered as excluded ('deleted') and hidden from 待筛选
        re_track1 = lib.preview(track1, 'note', wb_path, archive)
        assert re_track1[0].status == '曾剔除，跳过'
        assert re_track1[0].previously_excluded is True
        assert re_track1[0].excluded_reason == 'deleted'
        assert re_track1[0].selected is False

        dialog = ImportPreview(None, re_track1, '耳饰')
        assert dialog.workbench.note_list.count() == 0
        assert '曾剔除 1 篇' in dialog.workbench.header_info.text()
        assert dialog.ok_button.isEnabled() is False

        # Preview in track2 -> isolated, still treated as brand new
        in_track2 = lib.preview(track2, 'note', wb_path, archive)
        assert in_track2[0].status == '新增'
        assert in_track2[0].previously_excluded is False
        assert in_track2[0].selected is True

        # Backup & restore preserves excluded_notes
        backup_zip = tmp_path / 'backup.zip'
        lib.backup(backup_zip)
        restored_dir = tmp_path / 'restored'
        Library.restore(backup_zip, restored_dir)
        restored_rt = Runtime(restored_dir)
        try:
            restored_lib = Library(restored_rt)
            restored_preview = restored_lib.preview(track1, 'note', wb_path, archive)
            assert restored_preview[0].status == '曾剔除，跳过'
            assert restored_preview[0].excluded_reason == 'deleted'
        finally:
            restored_rt.close()

        # Deleting empty track1 cleans up excluded_notes with no FK issues
        lib.delete_track(track1)
        assert lib.query('SELECT * FROM excluded_notes WHERE track_id=?', (track1,)) == []
        assert lib.query('PRAGMA foreign_key_check') == []
    finally:
        runtime.close()


def test_all_rejected_batch_commits_exclusion_while_warning_uncheck_does_not(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track = lib.save_track('手链')
        archive_partial = _make_zip(tmp_path / 'partial.zip', {'n1.png': _png_bytes('red')})
        wb_path = _make_workbook(tmp_path / 'batch.xlsx', [
            ['n1', '正常但我不想要', '正文1', '标签1', 'n1.png', 'https://xhs.test/1'],
            ['n2', '缺图笔记', '正文2', '标签2', 'missing.png', 'https://xhs.test/2'],
        ])

        items = lib.preview(track, 'note', wb_path, archive_partial)
        assert items[0].selected is True
        assert items[1].selected is False  # auto-unchecked due to missing attachment

        dialog = ImportPreview(None, items, '手链')
        wb = dialog.workbench
        # Uncheck n1 so 0 notes will be imported
        wb.note_list.setCurrentRow(0)
        wb.skip_next_button.click()
        assert dialog.ok_button.isEnabled() is True
        assert dialog.ok_button.text() == '确认并记住剔除（1 篇）'
        assert '不导入新笔记，将记住剔除 1 篇' in dialog.summary_label.text()

        report = lib.import_items(track, dialog.selected_items())
        assert report['added'] == 0
        assert report['excluded'] == 1
        assert lib.list_notes(track) == []

        # Re-preview with complete ZIP (now missing.png exists)
        archive_full = _make_zip(tmp_path / 'full.zip', {
            'n1.png': _png_bytes('red'),
            'missing.png': _png_bytes('blue'),
        })
        items_next = lib.preview(track, 'note', wb_path, archive_full)
        # n1 was manually skipped -> remembered as excluded
        assert items_next[0].status == '曾剔除，跳过' and items_next[0].selected is False
        # n2 was only auto-unchecked due to missing attachment -> NOT blacklisted!
        assert items_next[1].status == '新增' and items_next[1].selected is True
    finally:
        runtime.close()


def test_peer_collection_dismissed_notes_skipped_on_note_import_preview(tmp_path):
    from xhs_assistant.peer_collection import PeerCollection

    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track1 = lib.save_track('耳饰')
        track2 = lib.save_track('项链')
        peer = PeerCollection(lib)
        id_by_ext = '66aabbccddeeff0011223344'
        id_by_link = '66aabbccddeeff0011223355'
        id_kept = '66aabbccddeeff0011223366'
        peer.record_result(track1, 'note_creation', {
            'state': 'complete',
            'items': [
                {'note_id': id_by_ext, 'title': '同行删掉1', 'url': f'https://www.xiaohongshu.com/explore/{id_by_ext}'},
                {'note_id': id_by_link, 'title': '同行删掉2', 'url': f'https://www.xiaohongshu.com/explore/{id_by_link}'},
                {'note_id': id_kept, 'title': '同行保留', 'url': f'https://www.xiaohongshu.com/explore/{id_kept}'},
            ],
        })
        rows = {r['note_id']: r['id'] for r in peer.list_notes(track1)}
        assert peer.delete_notes(track1, [rows[id_by_ext], rows[id_by_link]]) == 2

        archive = _make_zip(tmp_path / 'peer.zip', {
            '1.png': _png_bytes('red'),
            '2.png': _png_bytes('green'),
            '3.png': _png_bytes('blue'),
        })
        wb_path = _make_workbook(tmp_path / 'peer.xlsx', [
            [id_by_ext.upper(), '按ID匹配', '正文1', '标签', '1.png', ''],
            ['', '按链接匹配', '正文2', '标签', '2.png', f'https://www.xiaohongshu.com/explore/{id_by_link}?xsec_token=abc'],
            [id_kept, '保留的笔记', '正文3', '标签', '3.png', f'https://www.xiaohongshu.com/explore/{id_kept}'],
        ])

        items1 = lib.preview(track1, 'note', wb_path, archive)
        assert items1[0].status == '曾剔除，跳过' and items1[0].excluded_reason == 'peer_dismissed' and not items1[0].selected
        assert items1[1].status == '曾剔除，跳过' and items1[1].excluded_reason == 'peer_dismissed' and not items1[1].selected
        assert items1[2].status == '新增' and items1[2].previously_excluded is False and items1[2].selected

        # Default 待筛选 only shows the kept note
        dialog = ImportPreview(None, items1, '耳饰')
        wb = dialog.workbench
        assert wb.note_list.count() == 1
        assert wb.note_list.item(0).data(Qt.UserRole) == 2
        wb.filter_combo.setCurrentText(wb.FILTER_EXCLUDED)
        assert wb.note_list.count() == 2
        assert '曾在批量采集中删除' in wb.header_info.text()

        # Re-checking a peer-dismissed note allows importing it, and next preview treats it as active duplicate
        wb.note_list.item(0).setCheckState(Qt.Checked)
        report = lib.import_items(track1, dialog.selected_items())
        assert report['added'] == 2
        re_items = lib.preview(track1, 'note', wb_path, archive)
        assert re_items[0].status == '重复，跳过' and re_items[0].previously_excluded is False
        assert re_items[1].status == '曾剔除，跳过' and re_items[1].excluded_reason == 'peer_dismissed'

        # Track2 is unaffected by track1 peer dismissals
        items2 = lib.preview(track2, 'note', wb_path, archive)
        assert all(item.status == '新增' and not item.previously_excluded for item in items2)
    finally:
        runtime.close()


def test_reimporting_previously_edited_note_stays_duplicate_skip_and_preserves_manual_edits(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    lib = Library(runtime)
    try:
        track = lib.save_track('耳饰')
        archive1 = _make_zip(tmp_path / 'v1.zip', {'a.png': _png_bytes('red')})
        wb1_path = _make_workbook(tmp_path / 'v1.xlsx', [
            ['noteA', '采集原标题', '采集原正文', '标签A', 'a.png', 'https://xhs.test/a'],
        ])

        # Import and pre-edit noteA to user's carefully reviewed copy
        dialog1 = ImportPreview(None, lib.preview(track, 'note', wb1_path, archive1), '耳饰')
        dialog1.workbench.title_edit.setText('我手动精修过的标题')
        dialog1.workbench.body_edit.setPlainText('我手动精修过的正文')
        assert lib.import_items(track, dialog1.selected_items())['added'] == 1

        # Later re-import Excel containing the original/different scraped text & image for noteA
        archive2 = _make_zip(tmp_path / 'v2.zip', {'a2.png': _png_bytes('blue')})
        wb2_path = _make_workbook(tmp_path / 'v2.xlsx', [
            ['noteA', '再次采集的新标题', '再次采集的新正文', '标签A2', 'a2.png', 'https://xhs.test/a'],
        ])
        items2 = lib.preview(track, 'note', wb2_path, archive2)
        assert items2[0].status == '重复，跳过'
        assert items2[0].selected is False

        dialog2 = ImportPreview(None, items2, '耳饰')
        wb2 = dialog2.workbench
        # Hidden from default 待筛选 view so user does not need to screen it again
        assert wb2.filter_combo.currentText() == wb2.FILTER_PENDING
        assert wb2.note_list.count() == 0
        assert dialog2.ok_button.isEnabled() is False

        # Switching to 重复跳过 and toggling sampling ONLY updates sampling, preserving manual edits
        wb2.filter_combo.setCurrentText(wb2.FILTER_DUPLICATES)
        assert wb2.note_list.count() == 1
        wb2.sampling_buttons['title'].click()
        assert wb2.drafts[0].effective_status() == '仅更新随机池'
        assert dialog2.ok_button.text() == '确认更新随机池（1 篇）'
        report = lib.import_items(track, dialog2.selected_items())
        assert report['versions'] == 0
        assert report['sampling_updated'] == 1

        note = lib.list_notes(track)[0]
        assert note['title'] == '我手动精修过的标题'
        assert note['body'] == '我手动精修过的正文'
        assert len(lib.note_versions(note['id'])) == 1
        assert lib.sampling_state(track, note['id'])['title']['enabled'] is False
    finally:
        runtime.close()
