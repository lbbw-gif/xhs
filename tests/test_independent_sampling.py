import copy
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.production import Production
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.production_ui import PlanPreview
from xhs_assistant.importers import Candidate,ImageInput
from xhs_assistant.topics import Topics
from xhs_assistant.topic_ui import TopicEditor

APP=QApplication.instance() or QApplication([])


@pytest.fixture
def scene(tmp_path):
    runtime=Runtime(tmp_path/'data');lib=Library(runtime);track=lib.save_track('耳饰')
    product=lib.save_product(track,'p',name='商品')
    for i in range(4):
        pic=tmp_path/f'{i}.png';Image.new('RGB',(80,100),['red','blue','green','yellow'][i]).save(pic)
        lib.import_items(track,[Candidate('note',str(i),'标题'+str(i),'正文'+str(i)+' #共有[话题]#',topics=f'共有,话题{i}',
             images=[ImageInput(str(pic))],source_key=str(i),fingerprint=str(i))])
    yield lib,track,product
    runtime.close()


def test_mix_preview_save_sources_and_single_field(scene):
    lib,track,product=scene;svc=Production(lib)
    preview=svc.preview(track,product,'spread',10,1);dialog=PlanPreview(None,preview)
    dialog.topic_quantity.setValue(3);dialog.random_fields(['title','body','images','topics'])
    entry=copy.deepcopy(dialog.entry());sources=entry['sources']
    assert len({sources['title'],sources['body'],entry['source_version_id']})==3
    assert len(sources['topics']['items'])==3
    assert '[话题]' not in entry['values']['body']
    dialog.random_fields(['title'])
    assert dialog.entry()['images']==entry['images']
    assert dialog.entry()['values']['body']==entry['values']['body']
    assert dialog.entry()['values']['topics']==entry['values']['topics']
    expected=copy.deepcopy(dialog.entry());key=svc.create_plan(preview)[0]
    result=Copywriting(lib).get(track,key)['current']
    for field,value in expected['values'].items():assert result[field]==value
    assert Topics(lib).quantity(track)==3
    with pytest.raises(ValueError,match='引用'):lib.delete_notes(track,[n['id'] for n in lib.list_notes(track)])
    svc.delete_tasks(track,[key])
    assert lib.delete_notes(track,[n['id'] for n in lib.list_notes(track)])==4


def test_pool_changes_reject_atomic_creation(scene):
    lib,track,product=scene;svc=Production(lib)
    preview=svc.preview(track,product,'spread',10,1);dialog=PlanPreview(None,preview)
    dialog.random_fields(['topics']);entry=dialog.entry()
    Topics(lib).set_enabled(track,entry['sources']['topics']['items'][0]['id'],False)
    with pytest.raises(ValueError,match='已变化'):svc.create_plan(preview)
    assert lib.query('SELECT * FROM drafts')==[]
    assert lib.query('SELECT * FROM production_plans')==[]


def test_independent_adopt_preserves_other_values_and_revision(scene):
    lib,track,product=scene;p=Production(lib);s=Copywriting(lib)
    key=p.create_plan(p.preview(track,product,'spread',1,1))[0]
    before=s.get(track,key)['current']
    candidate=s.independent_preview(track,['topics'],quantity=2)
    s.adopt_reference(track,key,before['revision'],candidate)
    after=s.get(track,key)['current']
    assert after['title']==before['title'] and after['body']==before['body']
    assert after['topics']==candidate['values']['topics']
    with pytest.raises(ValueError,match='变化'):s.adopt_reference(track,key,before['revision'],candidate)
    candidate=s.independent_preview(track,['topics'],quantity=3);candidate['clean_body']=True
    s.adopt_reference(track,key,after['revision'],candidate)
    assert '[话题]' not in s.get(track,key)['current']['body']


def test_backup_restores_topic_pool_and_manual_source(scene, tmp_path):
    lib, track, product = scene
    production = Production(lib)
    copywriting = Copywriting(lib)
    key = production.create_plan(production.preview(track, product, 'spread', 1, 1))[0]
    current = copywriting.get(track, key)['current']
    candidate = copywriting.independent_preview(track, ['topics'], quantity=2)
    copywriting.adopt_reference(track, key, current['revision'], candidate)
    archive = tmp_path / 'topic-pool.zip'
    lib.backup(archive)
    Library.restore(archive, tmp_path / 'restored-pool')

    def mark_manual(connection):
        row = connection.execute('SELECT sources FROM copy_drafts WHERE draft_id=?', (key,)).fetchone()
        sources = json.loads(row[0])
        sources['topics'] = {'manual': True}
        connection.execute('UPDATE copy_drafts SET sources=? WHERE draft_id=?', (json.dumps(sources), key))

    lib.db.submit(mark_manual).result()
    manual_archive = tmp_path / 'manual-topic.zip'
    lib.backup(manual_archive)
    Library.restore(manual_archive, tmp_path / 'restored-manual')


def test_insufficient_mix_leaves_preview_untouched(scene):
    lib,track,product=scene;p=Production(lib)
    preview=p.preview(track,product,'spread',1,1);preview['references']=preview['references'][:1]
    preview['entries'][0]['source_version_id']=preview['references'][0]['id']
    preview['entries'][0]['images']=json.loads(preview['references'][0]['images'])
    dialog=PlanPreview(None,preview);before=copy.deepcopy(dialog.entry())
    dialog.random_fields(['title','body','images','topics'])
    assert dialog.entry()==before and '不同来源' in dialog.error.text()


def test_topic_editor_preserves_legacy_until_edited():
    editor=TopicEditor();editor.resize(280,200);editor.show()
    legacy='#耳饰, 耳饰，珍珠'
    editor.setPlainText(legacy);APP.processEvents()
    assert editor.toPlainText()==legacy and editor.names==['耳饰','珍珠']
    editor.input.setText('穿搭,珍珠');editor.add_input()
    assert editor.toPlainText()=='耳饰, 珍珠, 穿搭'
    editor.remove('耳饰');assert editor.toPlainText()=='珍珠, 穿搭'
    editor.setReadOnly(True);editor.remove('珍珠');assert '珍珠' in editor.toPlainText()


def test_chinese_layout_and_topic_library(scene,tmp_path):
    import time
    from PySide6.QtGui import QFontDatabase,QFont
    from pathlib import Path
    from xhs_assistant.app import MainWindow
    lib,track,product=scene
    font_id=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    names=QFontDatabase.applicationFontFamilies(font_id)
    if names:APP.setFont(QFont(names[0],10))
    window=MainWindow(lib.runtime);host=window.library
    def settle():
        end=time.monotonic()+10
        while host.future is not None and time.monotonic()<end:
            APP.processEvents();time.sleep(.01)
        APP.processEvents();assert host.future is None
    try:
        settle();host.refresh_all(track);settle()
        window.resize(1180,800);window.show();host.navigate('话题库');APP.processEvents()
        assert host.topic_library.table.rowCount()==5
        window.grab().save(str(tmp_path/'话题库.png'))
        preview=Production(lib).preview(track,product,'spread',10,1)
        dialog=PlanPreview(window,preview);dialog.random_fields(['title','body','images','topics'])
        dialog.show();APP.processEvents()
        dialog.grab().save(str(tmp_path/'创建预览.png'));dialog.hide()
        key=Production(lib).create_plan(preview)[0]
        host.navigate('任务编排');host.production.reload(key);settle();APP.processEvents()
        window.resize(1920,1080);APP.processEvents()
        window.grab().save(str(tmp_path/'标签编辑.png'))
        host.production.copy.grab().save(str(tmp_path/'文案标签.png'))
        editor=host.production.copy.editors['topics']
        assert editor.names and editor.isVisible()
        assert all(b.geometry().right()<=editor.width() for b in editor.buttons)
        assert editor.plus_button.isVisible() and editor.plus_button.geometry().right()<=editor.width()
        print('LAYOUT',tmp_path)
    finally:window.close();host.close_service()


def test_preview_topics_add_remove_save_and_task_switch(scene,monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    lib,track,product=scene;svc=Production(lib)
    preview=svc.preview(track,product,'spread',10,2);dialog=PlanPreview(None,preview)
    other=copy.deepcopy(preview['entries'][1])
    first=dialog.topic_tags.names[0]
    dialog.topic_tags.remove(first)
    assert first not in dialog.entry()['values']['topics']
    before=list(dialog.topic_tags.names)
    monkeypatch.setattr(QInputDialog,'getItem',lambda *a:(_ for _ in ()).throw(AssertionError('should not prompt')))
    dialog.topic_tags.add_one()
    expected=dialog.topic_tags.toPlainText()
    assert len(dialog.topic_tags.names)==len(before)+1
    added=[name for name in dialog.topic_tags.names if name not in before]
    assert len(added)==1 and added[0] in dialog.topic_tags.suggestions
    assert f'当前 {len(dialog.topic_tags.names)} 个' in dialog.topic_heading.text()
    dialog.tasks.setCurrentRow(1);assert dialog.entry()==other
    dialog.tasks.setCurrentRow(0);assert dialog.topic_tags.toPlainText()==expected
    keys=svc.create_plan(preview)
    state=Copywriting(lib).get(track,keys[0])
    assert state['current']['topics']==expected
    assert state['sources']['topics']['title']=='手动编辑话题'


def test_topic_filter_and_source_columns(scene):
    from xhs_assistant.topic_ui import TopicLibrary,TopicSourcesDialog
    from types import SimpleNamespace
    lib,track,_=scene
    widget=TopicLibrary(SimpleNamespace(service=lib,current_track=lambda:track));widget.refresh()
    assert widget.table.rowCount()==5
    topic=Topics(lib).list(track)[0]
    Topics(lib).set_enabled(track,topic['id'],False);widget.refresh()
    assert widget.table.rowCount()==4
    widget.status_filter.setCurrentText('停用');assert widget.table.rowCount()==1
    widget.search.setText('不匹配');assert widget.table.rowCount()==0
    records=[dict(title=f'长标题 {i:03} '+'珍珠耳环'*10,external_id=f'ID-{i:03}') for i in range(60)]
    dialog=TopicSourcesDialog(None,'耳饰',records)
    assert dialog.table.rowCount()==60 and dialog.table.columnCount()==2
    assert dialog.table.item(0,1).text()=='ID-000'


def test_preview_separate_title_and_single_source_feedback(scene):
    lib,track,product=scene;svc=Production(lib)
    preview=svc.preview(track,product,'spread',10,2);dialog=PlanPreview(None,preview)
    dialog.show();APP.processEvents()
    assert dialog.reference.isHidden()
    assert dialog.title_preview.text()==dialog.entry()['values']['title']
    assert dialog.text.toPlainText()==dialog.entry()['values']['body']
    body=dialog.text.toPlainText();old=dialog.title_preview.text()
    dialog.random_fields(['title'])
    assert dialog.title_preview.text()!=old and dialog.text.toPlainText()==body
    changed=dialog.title_preview.text()
    dialog.tasks.setCurrentRow(1)
    assert dialog.title_preview.text()==dialog.entry()['values']['title']
    dialog.tasks.setCurrentRow(0);assert dialog.title_preview.text()==changed
    dialog.refs={dialog.entry()['sources']['title']:dialog.refs[dialog.entry()['sources']['title']]}
    before=copy.deepcopy(dialog.entry());dialog.random_fields(['title'])
    assert dialog.entry()==before and '未更换' in dialog.error.text()


def test_full_topic_pool_reports_unchanged_combination(scene):
    lib,track,product=scene;svc=Production(lib)
    dialog=PlanPreview(None,svc.preview(track,product,'spread',10,1))
    dialog.topic_quantity.setValue(100);dialog.random_fields(['topics'])
    dialog.random_fields(['topics'])
    assert '无法再换新组合' in dialog.error.text()


def test_unified_topic_random_plus_and_count_hint(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from test_codex_formal import result
    from test_production_ui import seed, settle
    from xhs_assistant.app import MainWindow
    from xhs_assistant.codex_jobs import CodexJobs
    from xhs_assistant.codex_runtime import settings

    window = MainWindow(Runtime(tmp_path/'ui'))
    host = window.library
    ui = host.production
    panel = ui.content_flow.panel
    try:
        track, _, product, _ = seed(host, tmp_path)
        topics_svc = Topics(host.service)
        topics_svc.save_range(track, (3, 5))
        topics_svc.add(track, '小众耳饰, 日常通勤, 显白搭配, 气质耳环')
        draft, = ui.service.create_plan(ui.service.preview(track, product, 'boost', None, 1))
        ui.reload(draft); settle(host); host.navigate('任务编排'); window.show(); APP.processEvents()

        current_topics = ui.copy.editors['topics']
        current_topics.setPlainText('小众耳饰')
        APP.processEvents()
        assert panel.topic_count_label.text() == '当前 1 个 · 偏少'
        assert panel.candidate_topic_count_label.isHidden()

        monkeypatch.setattr(QInputDialog, 'getItem', lambda *a: (_ for _ in ()).throw(AssertionError('should not prompt')))
        plus = current_topics.plus_button
        QTest.mousePress(plus, Qt.LeftButton)
        assert plus.isDown()
        ui.copy.refresh_editability()
        current_topics.set_diff_topics({'小众耳饰'}, '#ffd7d7')
        APP.processEvents()
        assert plus.isVisible() and plus.isDown()
        QTest.mouseRelease(plus, Qt.LeftButton)
        APP.processEvents()
        assert len(current_topics.names) == 2 and len(set(current_topics.names)) == 2
        assert panel.topic_count_label.text() == '当前 2 个 · 偏少'

        # Exhaust pool and ensure clicking + shows an info notice without duplicating.
        notices = []
        monkeypatch.setattr(QMessageBox, 'information', lambda *a: notices.append(a[2]))
        while len(current_topics.names) < len(current_topics.suggestions):
            current_topics.add_one()
        full_count = len(current_topics.names)
        current_topics.add_one()
        assert len(current_topics.names) == full_count and notices

        # Compare mode shows live count on candidate topics as well.
        current_topics.setPlainText('小众耳饰, 日常通勤, 显白搭配')
        assert ui.copy.flush()
        jobs = CodexJobs(host.service)
        batch = jobs.prepare(track, draft, settings(host.service))['id']
        copy_round = jobs.start_round(batch, 'copy', fields=['topics'])
        jobs.finish_round(copy_round['id'], result(jobs, copy_round, topics='小众耳饰, 气质耳环'))
        panel.refresh()
        panel.bulk_copy_ready(batch)
        APP.processEvents()
        assert panel.copy_mode == 'compare'
        assert panel.topic_count_label.text() == '当前 3 个'
        assert panel.candidate_topic_count_label.isVisible()
        assert panel.candidate_topic_count_label.text() == '候选 2 个 · 偏少'
        cand_plus = panel.candidates['topics'].plus_button
        QTest.mousePress(cand_plus, Qt.LeftButton)
        panel.status()
        assert cand_plus.isDown()
        QTest.mouseRelease(cand_plus, Qt.LeftButton)
        APP.processEvents()
        assert len(panel.candidates['topics'].names) == 3
        assert panel.candidate_topic_count_label.text() == '候选 3 个'
    finally:
        settle(host)
        window.close()
        host.close_service()
