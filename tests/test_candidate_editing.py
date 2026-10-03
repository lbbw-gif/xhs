import json
import pytest
from tests.test_production_ui import APP,seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.library import Library
from xhs_assistant.ai_client import DEFAULT_CONFIG


def test_edit_candidate_persists_and_adopts_only_selected_fields(tmp_path,monkeypatch):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,_=seed(h,tmp_path)
        keys=p.service.create_plan(p.service.preview(track,product,'boost',None,2))
        p.reload(keys[0]);settle(h);c=p.copy;s=c.service
        original=c.values()
        job,payload=s.start_job(track,keys[0],['title','body'],dict(title='rewrite',body='rewrite'),dict(DEFAULT_CONFIG,api_key='fake'))
        class Client:
            def rewrite(self,f,*args):return 'AI '+f
        s.run_job(job,payload,dict(DEFAULT_CONFIG,api_key='fake'),client=Client())
        c.refresh_jobs();assert c.candidate_job_id==job
        assert not c.candidate_editors['title'].isReadOnly()
        assert c.candidate_editors['topics'].isReadOnly()
        c.candidate_editors['title'].setPlainText('手动修正候选标题')
        c.candidate_editors['body'].setPlainText('手动修正候选正文')
        edited=dict(title='手动修正候选标题',body='手动修正候选正文')
        assert s.candidate_values(track,keys[0],job)==edited
        assert c.values()==original and not c.dirty
        assert c.candidate_editors['title'].extraSelections()
        c.hide_candidate();c.show_job_candidate()
        assert c.candidate_editors['title'].toPlainText()==edited['title']
        from PySide6.QtCore import Qt
        for key in (keys[1],keys[0]):
            p.tasks.setCurrentRow(next(i for i in range(p.tasks.count()) if p.tasks.item(i).data(Qt.UserRole)['id']==key));settle(h)
        assert c.key==keys[0] and c.candidate_job_id==job
        assert c.candidate_editors['body'].toPlainText()==edited['body']
        c.lock_for_fill(keys[0]);assert c.candidate_editors['title'].isReadOnly()
        c.lock_for_fill(None);assert not c.candidate_editors['title'].isReadOnly()
        save=s.save_candidate
        monkeypatch.setattr(s,'save_candidate',lambda *a:(_ for _ in ()).throw(OSError('模拟失败')))
        c.candidate_editors['title'].setPlainText('稍后重试')
        assert not c.flush() and c.candidate_pending and not c.save_button.isHidden()
        monkeypatch.setattr(s,'save_candidate',save);c.save_button.click()
        edited['title']='稍后重试'
        assert not c.candidate_pending and c.save_button.isHidden()
        c.adopt_candidate()
        adopted=s.get(track,keys[0])['current']
        assert all(adopted[f]==v for f,v in edited.items())
        assert adopted['topics']==original['topics']
        raw=json.loads(h.service.query('SELECT result FROM copy_jobs WHERE id=?',(job,))[0]['result'])
        assert raw==dict(title='AI title',body='AI body')
        with pytest.raises(ValueError):s.save_candidate(track,keys[1],job,edited)
    finally:w.close();h.close_service()
    r=Runtime(tmp_path/'data')
    try:assert Copywriting(Library(r)).candidate_values(track,keys[0],job)==edited
    finally:r.close()
