import json
from pathlib import Path
from threading import Event
import pytest
from PIL import Image
from xhs_assistant import manual_notes
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library,sha
from xhs_assistant.production import Production
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.review import Review
from xhs_assistant.publication import Publication
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.vl_publication import task_fields,FillError
from xhs_assistant.vl_simulation import SimulatedPublisher,SIMULATED_ACCOUNT
from xhs_assistant.image_processing import ImageProcessing,default_settings
from test_skill_jobs import result
from test_image_processing import success_runner


@pytest.fixture
def manual(tmp_path,monkeypatch):
    monkeypatch.setattr(manual_notes,'ENABLED',True)
    runtime=Runtime(tmp_path/'manual');lib=Library(runtime)
    track=lib.save_track('手动测试')
    photo=tmp_path/'source.png';Image.new('RGB',(64,80),'red').save(photo)
    before=sha(photo)
    key=manual_notes.create_note(lib,track,'手动标题','手动正文','日常',[photo])
    yield lib,track,key,photo,tmp_path
    assert sha(photo)==before
    runtime.close()


def test_reference_generation_clean_approve_publish_without_product(manual):
    lib,t,d,photo,tmp=manual;s=SkillJobs(lib)
    batch=s.prepare(t,d,{'instructions':'保留主体，背景改浅色','product_paths':[]})
    request=json.loads(batch['request'])
    assert request['workflow']=='reference_image_edit' and not request['references']
    assert '不是默认耳饰替换' in s.instruction(batch['id'])
    result(s,batch);s.receive(batch['id'])
    s.adopt(batch['id'],[(a['slot_id'],a['attempt']) for a in s.attempts(batch['id'])])
    assert Review(lib).preview(t,d)['errors'] # current adopted image must still be processed
    p=Production(lib);detail=p.detail(t,d);processor=ImageProcessing(lib)
    exe=tmp/'fake.exe';exe.write_bytes(b'fixture')
    settings={**default_settings(),'executable':str(exe)}
    jobs=processor.submit_adopted(t,d,detail['draft']['revision'],[s['id'] for s in detail['slots']],settings)
    processor.run(jobs['jobs'],settings,runner=success_runner)
    review=Review(lib);preview=review.preview(t,d)
    assert not preview['errors']
    review.approve(t,d,preview['snapshot']);PublicationPlan(lib).add(t,[d])
    service=Publication(lib);attempt=service.prepare(t,d,SIMULATED_ACCOUNT)
    class Adapter(SimulatedPublisher):
        def execute(self,fields,*a,**kw):
            assert fields['商品']=='' and fields['标题']=='手动标题'
            return super().execute(fields,*a,**kw)
    service.run(attempt,Adapter(),Event())
    assert lib.query('SELECT state FROM publication_records')[0]['state']=='succeeded'
    archive=tmp/'manual.zip';lib.backup(archive);Library.restore(archive,tmp/'restored')
    restored=Runtime(tmp/'restored');restored.close()


def test_mode_cannot_leak_to_regular_publishing(manual,monkeypatch):
    lib,t,d,*_=manual
    snapshot=Review(lib).preview(t,d)['snapshot'];snapshot['account']=SIMULATED_ACCOUNT
    paths=Publication(lib).files(snapshot)
    assert task_fields(snapshot,paths)['商品']==''
    monkeypatch.setattr(manual_notes,'ENABLED',False)
    with pytest.raises(FillError,match='手动笔记版'):task_fields(snapshot,paths)
    with pytest.raises(ValueError,match='手动笔记版'):Runtime(lib.root)


def test_manual_cannot_open_regular_database(tmp_path,monkeypatch):
    root=tmp_path/'regular';runtime=Runtime(root);runtime.close()
    before=sha(root/'xhs.sqlite3')
    monkeypatch.setattr(manual_notes,'ENABLED',True)
    with pytest.raises(ValueError,match='不会打开'):Runtime(root)
    assert sha(root/'xhs.sqlite3')==before


def test_manual_reference_requires_instructions(manual):
    lib,t,d,*_=manual
    with pytest.raises(ValueError,match='要求'):SkillJobs(lib).prepare(t,d,{'instructions':''})


def test_vl_empty_product_performs_no_product_operation():
    from xhs_assistant.vl_core.rpa_platform_xhs import XhsRpa
    core=object.__new__(XhsRpa);core.product_id_text=''
    def forbidden():raise AssertionError('无商品发布不得打开挂商品流程')
    core.handle_product_spec_selection=forbidden
    core._handle_product()


def test_manual_reference_preferences_do_not_invalidate_other_notes(manual):
    lib,t,d,photo,tmp=manual;s=SkillJobs(lib)
    first=s.prepare(t,d,{'instructions':'保留主体','product_paths':[]})
    other=tmp/'other.png';Image.new('RGB',(50,50),'green').save(other)
    second=manual_notes.create_note(lib,t,'第二篇','正文','',[photo])
    s.prepare(t,second,{'instructions':'换背景','product_paths':[str(other)]})
    assert s.instruction(first['id'])
    assert json.loads(s.batch(first['id'])['request'])['references']==[]


def test_manual_ui_create_and_reference_handoff(manual,monkeypatch):
    from tests.test_production_ui import APP,settle
    from xhs_assistant.app import MainWindow
    from xhs_assistant.manual_notes_ui import NewNoteDialog
    from xhs_assistant.skill_jobs_ui import ReferenceDialog
    from PySide6.QtWidgets import QDialog
    lib,t,key,photo,tmp=manual
    window=MainWindow(lib.runtime);h=window.library
    try:
        window.showMaximized();settle(h);h.refresh_all(t);settle(h)
        from PySide6.QtGui import QFont
        window.setFont(QFont('Microsoft YaHei UI',10));window.showNormal();window.resize(1500,950)
        h.navigate('任务编排');settle(h)
        p=h.production
        assert p.products.isHidden()
        def fake_exec(dialog):
            dialog.title.setText('界面新建');dialog.body.setPlainText('手动正文');dialog.paths=[str(photo)]
            dialog.validate();return dialog.result()
        monkeypatch.setattr(NewNoteDialog,'exec',fake_exec)
        p.new_plan();settle(h)
        assert p.detail and p.copy.current['title']=='界面新建'
        assert p.detail['slots'][0]['path'].is_file()
        dialog=ReferenceDialog(p,p.detail,{})
        assert dialog.instructions.toPlainText()==''
        assert '参考图' in dialog.windowTitle()
        assert not p.browser.bound_account
        assert h.navigation.current=='任务编排'
        APP.processEvents();window.grab().save(str(tmp/'manual-ui.png'))
        dialog.close()
    finally:
        settle(h);window.close();h.close_service()
