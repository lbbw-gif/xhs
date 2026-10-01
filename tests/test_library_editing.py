import pytest
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit, QMessageBox
from xhs_assistant.library_ui import NoteEditor
from xhs_assistant.topics import Topics
from xhs_assistant.importers import Candidate
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from test_library_ui import APP, settle


def seed(lib):
    track=lib.save_track('耳饰')
    lib.import_items(track,[Candidate('note','n','原标题','正文\n第二行',topics='珍珠',link='https://example.test/n',source_key='n',fingerprint='n')])
    note=lib.list_notes(track)[0]
    return track,note['id'],lib.note_versions(note['id'])[0]


def test_note_versions_atomic_stale_and_restore(tmp_path):
    r=Runtime(tmp_path/'data');lib=Library(r)
    try:
        track,key,old=seed(lib)
        new=lib.save_note(track,key,old['id'],'新标题','新正文','耳环','新来源')
        versions=lib.note_versions(key)
        assert versions[1]==old and versions[0]['images']==old['images']
        assert versions[0]['id']==new
        assert lib.save_note(track,key,new,'新标题','新正文','耳环','新来源')==new
        with pytest.raises(ValueError,match='新版本'):lib.save_note(track,key,old['id'],'失效','','','')
        other=lib.save_track('其他')
        with pytest.raises(ValueError,match='赛道'):lib.save_note(other,key,new,'跨赛道','','','')
        assert len(lib.note_versions(key))==2
        lib.save_note(track,key,new,*(old[k] for k in ('title','body','topics','link')))
        assert lib.note_versions(key)[0]['title']=='原标题'
        assert lib.note_versions(key)[-1]==old
        assert next(t for t in Topics(lib).list(track) if t['name']=='珍珠')['source_count']==1
    finally:r.close()


def test_topic_rename_survives_sync_and_invalidates_candidate(tmp_path):
    r=Runtime(tmp_path/'data');lib=Library(r)
    try:
        track,key,old=seed(lib);svc=Topics(lib);topic=svc.list(track)[0];sample=svc.sample(track)
        svc.rename(track,topic['id'],'新珍珠')
        assert lib.note_versions(key)[-1]==old
        assert lib.note_versions(key)[0]['topics']=='新珍珠'
        with pytest.raises(ValueError):lib.db.submit(lambda c:svc.validate(c,track,sample)).result()
        lib.save_note(track,key,lib.note_versions(key)[0]['id'],'改标题',old['body'],old['topics'],old['link'])
        pool=svc.list(track)
        renamed=next(t for t in pool if t['name']=='新珍珠')
        assert renamed['id']==topic['id'] and not renamed['manual'] and renamed['source_count']==1
        assert not any(t['name']=='珍珠' for t in pool)
        assert [t['name'] for t in svc.sample(track)['items']]==['新珍珠']
        svc.add(track,'已有')
        before=svc.list(track)
        for value in ('','一,二'):
            with pytest.raises(ValueError):svc.rename(track,topic['id'],value)
        assert svc.list(track)==before
        other=lib.save_track('其他')
        with pytest.raises(ValueError):svc.rename(other,topic['id'],'跨赛道')
        svc.set_enabled(track,topic['id'],False);svc.rename(track,topic['id'],'再次编辑')
        assert not next(t for t in svc.list(track) if t['id']==topic['id'])['enabled']
    finally:r.close()


def test_note_editor_and_library_actions(tmp_path,monkeypatch):
    r=Runtime(tmp_path/'data');window=MainWindow(r);w=window.library
    try:
        settle(w);track,key,old=seed(w.service);w.refresh_all(track);settle(w)
        w.note_list.setCurrentRow(0);settle(w)
        assert w.note_title.text()=='原标题' and w.note_text.toPlainText()=='正文\n第二行'
        assert w.note_topics.toPlainText()=='珍珠' and w.note_link.text()==old['link']
        def edit(dialog):
            dialog.title.setText('新标题');dialog.body.setPlainText('新正文')
            dialog.topics.setPlainText('新标签');dialog.link.setText('新来源');dialog.submit()
            return dialog.result()
        monkeypatch.setattr(NoteEditor,'exec',edit)
        w.edit_note_button.click();settle(w)
        assert w.note_title.text()=='新标题' and w.version.count()==2
        w.version.setCurrentIndex(1)
        assert w.note_title.text()=='原标题' and w.restore_note_button.isEnabled()
        monkeypatch.setattr(QMessageBox,'question',lambda *a:QMessageBox.Yes)
        w.restore_note_button.click();settle(w)
        assert w.version.count()==3 and w.note_title.text()=='原标题'
        dialog=NoteEditor(w,old,lambda *a:(_ for _ in ()).throw(OSError('磁盘写入失败')))
        dialog.title.setText('保留输入');dialog.submit()
        assert dialog.title.text()=='保留输入' and '磁盘' in dialog.error.text()
        dialog.reject();assert len(w.service.note_versions(key))==3
        page=w.topic_library;page.refresh();page.table.setCurrentCell(0,0)
        def topic_edit(dialog):
            dialog.findChild(QLineEdit).setText('编辑后的标签')
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
            return dialog.result()
        monkeypatch.setattr(QDialog,'exec',topic_edit);page.edit()
        settle(w)
        assert any(t['name']=='编辑后的标签' for t in Topics(w.service).list(track))
        w.navigate('对标笔记');window.resize(1180,800);window.show();APP.processEvents()
        window.grab().save(str(tmp_path/'note-fields.png'))
    finally:window.close();w.close_service()
