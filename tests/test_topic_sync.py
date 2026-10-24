import pytest
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.topics import Topics
from xhs_assistant.importers import Candidate
from xhs_assistant.production import Production
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.production_ui import PlanPreview
from test_library_ui import APP


@pytest.fixture
def scene(tmp_path):
    runtime=Runtime(tmp_path/'data');lib=Library(runtime);track=lib.save_track('耳饰');other=lib.save_track('其他')
    for t in (track,other):
        lib.import_items(t,[Candidate('note',str(i),'标题'+str(i),'原文 #正文错误[话题]#',
            topics=tags,link='原链接',source_key=str(i),fingerprint='v1') for i,tags in enumerate(('旧,保留,新','旧','其他'))])
    yield lib,track,other
    runtime.close()


def topic(svc,track,name):return next(t for t in svc.list(track) if t['name']==name)


def test_merge_atomic_history_task_preservation_and_preview(scene):
    lib,track,other=scene;svc=Topics(lib)
    before=lib.query('SELECT * FROM note_versions ORDER BY rowid')
    product=lib.save_product(track,'p');production=Production(lib)
    preview=production.preview(track,product,'spread',1,1);dialog=PlanPreview(None,preview)
    assert '正文错误' not in dialog.entry()['values']['topics']
    task=production.create_plan(preview)[0];copy=Copywriting(lib).get(track,task)
    svc.set_enabled(track,topic(svc,track,'新')['id'],False)
    old=topic(svc,track,'旧')['id'];plan=svc.rename_preview(track,old,'新')
    assert len(plan['versions'])==2 and plan['target']['enabled']==0
    assert svc.rename(track,old,'新',expected=plan)==2
    assert lib.query('SELECT * FROM note_versions ORDER BY rowid')[:len(before)]==before
    latest={n['external_id']:n for n in lib.list_notes(track)}
    assert latest['0']['topics']=='新, 保留' and latest['1']['topics']=='新'
    assert all(n['body']=='原文 #正文错误[话题]#' for n in latest.values())
    assert Copywriting(lib).get(track,task)==copy
    assert topic(svc,other,'旧')['source_count']==2
    assert not topic(svc,track,'新')['enabled']
    assert not any(t['name'] in ('旧','正文错误') for t in svc.list(track))
    # Opening an editor before the bulk rename must not overwrite it afterwards.
    stale=plan['versions'][0]
    with pytest.raises(ValueError,match='新版本'):
        lib.save_note(track,stale['note_id'],stale['id'],'意外覆盖','','','')


def test_alias_chain_reverse_rename_import_and_backup(scene,tmp_path):
    lib,track,other=scene;svc=Topics(lib);key=topic(svc,track,'旧')['id']
    svc.rename(track,key,'改名');svc.rename(track,key,'再改名');svc.rename(track,key,'旧')
    assert not lib.query('SELECT * FROM topic_aliases WHERE track_id=? AND name=?',(track,'旧'))
    svc.rename(track,key,'最终')
    # Changed source files and entirely new notes may still contain any old name.
    report=lib.import_items(track,[Candidate('note','0','重采集','正文 #旧[话题]#',topics='旧,改名,再改名,最终',source_key='0',fingerprint='v2'),
                                  Candidate('note','new','新笔记','原文',topics='旧',source_key='new',fingerprint='new')])
    assert report['versions']==1 and report['added']==1
    assert all(n['topics']=='最终' for n in lib.list_notes(track) if n['external_id'] in ('0','new','1'))
    assert lib.import_items(track,[Candidate('note','0','原标题','原文',topics='旧',source_key='0',fingerprint='v1')])['skipped']==1
    svc.add(track,'旧');assert topic(svc,track,'最终')['manual']
    assert not any(t['name'] in ('旧','改名','再改名') for t in svc.list(track))
    archive=lib.backup(tmp_path/'backup.zip');lib.restore(archive,tmp_path/'restored')
    restored=Runtime(tmp_path/'restored')
    try:
        saved=Library(restored);assert saved.query('SELECT * FROM topic_aliases')==lib.query('SELECT * FROM topic_aliases')
        assert saved.list_notes(track)==lib.list_notes(track)
        assert topic(Topics(saved),other,'旧')['source_count']==2
    finally:restored.close()


def test_single_note_and_restore_use_canonical_name(scene):
    lib,track,_=scene;svc=Topics(lib);key=topic(svc,track,'旧')['id']
    original=next(n for n in lib.list_notes(track) if n['external_id']=='1')
    historical=lib.note_versions(original['id'])[0]
    svc.rename(track,key,'统一')
    current=lib.note_versions(original['id'])[0]
    lib.save_note(track,original['id'],current['id'],current['title'],current['body'],'局部',current['link'])
    assert topic(svc,track,'统一')['source_count']==1
    assert topic(svc,track,'局部')['source_count']==1
    current=lib.note_versions(original['id'])[0]
    lib.save_note(track,original['id'],current['id'],*(historical[k] for k in ('title','body','topics','link')))
    assert lib.note_versions(original['id'])[0]['topics']=='统一'
    assert topic(svc,track,'统一')['source_count']==2
    assert topic(svc,track,'局部')['source_count']==0


def test_failure_rolls_back_every_note_and_alias(scene):
    lib,track,_=scene;svc=Topics(lib);key=topic(svc,track,'旧')['id']
    plan=svc.rename_preview(track,key,'合并')
    failing_note=plan['versions'][1]['note_id']
    # Fail on the second insert after the first note and alias have been written.
    lib.db.submit(lambda c:c.execute(f'''CREATE TRIGGER simulated_failure BEFORE INSERT ON note_versions
        WHEN NEW.note_id='{failing_note}' AND NEW.fingerprint LIKE 'topic-rename:%'
        BEGIN SELECT RAISE(ABORT,'模拟磁盘错误'); END''')).result()
    tables=('note_versions','topics','topic_sources','topic_aliases')
    before={t:lib.query('SELECT * FROM '+t) for t in tables}
    with pytest.raises(Exception,match='模拟磁盘错误'):svc.rename(track,key,'合并',expected=plan)
    assert {t:lib.query('SELECT * FROM '+t) for t in tables}==before


def test_stale_preview_and_cross_track_rejected(scene):
    lib,track,other=scene;svc=Topics(lib);key=topic(svc,track,'旧')['id']
    plan=svc.rename_preview(track,key,'新名字');v=plan['versions'][0]
    lib.save_note(track,v['note_id'],v['id'],'变更标题',v['body'],v['topics'],v['link'])
    before=lib.query('SELECT * FROM note_versions')
    with pytest.raises(ValueError,match='已变化'):svc.rename(track,key,'新名字',expected=plan)
    with pytest.raises(ValueError,match='赛道'):svc.rename(other,key,'新名字')
    assert lib.query('SELECT * FROM note_versions')==before


def test_schema12_migration_removes_body_sources_and_preserves_manual(tmp_path):
    runtime=Runtime(tmp_path/'old');lib=Library(runtime);track=lib.save_track('旧库')
    lib.import_items(track,[Candidate('note','n','标题','正文 #错误标签[话题]#',topics='正确标签',source_key='n',fingerprint='n')])
    v=lib.query('SELECT * FROM note_versions')[0]
    lib.db.submit(lambda c:c.execute("INSERT INTO topics VALUES ('bad',?,'错误标签',1,0)",(track,))).result()
    lib.db.submit(lambda c:c.execute("INSERT INTO topic_sources VALUES ('bad',?)",(v['id'],))).result()
    Topics(lib).add(track,'手动');lib.db.submit(lambda c:c.execute('DROP TABLE topic_aliases')).result()
    for table in ('skill_attempts','skill_batches','skill_preferences'):
        lib.db.submit(lambda c,t=table:c.execute('DROP TABLE '+t)).result()
    lib.db.submit(lambda c:(c.execute('DROP TABLE note_field_sampling'),c.execute('PRAGMA user_version=12'))).result();runtime.close()
    runtime=Runtime(tmp_path/'old');lib=Library(runtime)
    try:
        assert {t['name'] for t in Topics(lib).sample(track,100)['items']}=={'正确标签','手动'}
        assert topic(Topics(lib),track,'错误标签')['source_count']==0
        assert lib.query('SELECT * FROM note_versions')==[v]
        from xhs_assistant.storage import SCHEMA_VERSION
        assert list((tmp_path/'old/backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'))
    finally:runtime.close()


def test_merge_redirects_all_aliases_and_manual_flag(scene):
    lib,track,_=scene;svc=Topics(lib);old=topic(svc,track,'旧')['id'];target=topic(svc,track,'新')['id']
    svc.rename(track,old,'中间');svc.rename(track,target,'目标');svc.add(track,'中间')
    svc.rename(track,old,'新')  # An old alias of another topic resolves to that topic's current name.
    assert topic(svc,track,'目标')['manual']
    aliases=lib.query('SELECT * FROM topic_aliases WHERE track_id=?',(track,))
    assert {a['name'] for a in aliases}=={'旧','中间','新'}
    assert {a['topic_id'] for a in aliases}=={target}
    assert not any(t['id']==old for t in svc.list(track))


def test_editor_impact_cancel_stale_retry_and_note_refresh(tmp_path,monkeypatch):
    from PySide6.QtWidgets import QDialog,QDialogButtonBox,QLabel,QLineEdit
    from xhs_assistant.app import MainWindow
    from test_library_ui import settle
    runtime=Runtime(tmp_path/'ui');window=MainWindow(runtime);w=window.library
    try:
        settle(w);track=w.service.save_track('测试赛道')
        w.service.import_items(track,[Candidate('note',str(i),'标题'+str(i),'原文',topics='旧',source_key=str(i),fingerprint='1') for i in range(2)])
        w.refresh_all(track);settle(w);w.note_list.setCurrentRow(0);settle(w)
        page=w.topic_library;page.refresh();page.table.setCurrentCell(0,0)
        before=w.service.query('SELECT * FROM note_versions')
        def cancel(dialog):
            dialog.findChild(QLineEdit).setText('新')
            assert any('将同步修改 2 篇' in label.text() for label in dialog.findChildren(QLabel))
            dialog.reject();return dialog.result()
        monkeypatch.setattr(QDialog,'exec',cancel);page.edit()
        assert w.service.query('SELECT * FROM note_versions')==before
        def save(dialog):
            dialog.findChild(QLineEdit).setText('新');button=dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save)
            v=w.service.note_versions(w.service.list_notes(track)[0]['id'])[0]
            w.service.save_note(track,v['note_id'],v['id'],'并发改标题',v['body'],v['topics'],v['link'])
            button.click()
            assert any('已变化' in label.text() for label in dialog.findChildren(QLabel))
            assert dialog.result()!=QDialog.Accepted
            button.click();return dialog.result()
        monkeypatch.setattr(QDialog,'exec',save);page.edit();settle(w)
        assert w.note_topics.toPlainText()=='新' and w.version.count()>=2
        assert all(n['topics']=='新' for n in w.service.list_notes(track))
    finally:window.close();w.close_service()
