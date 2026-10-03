import pytest
from tests.test_production_ui import APP, seed, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime


@pytest.mark.parametrize('hidden', [False, True])
def test_finish_continues_making_then_opens_ready(tmp_path,monkeypatch,hidden):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production
    try:
        track,_,product,_=seed(h,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'boost',None,2))
        from xhs_assistant.production import Production
        done=set();original=Production.list_drafts
        def records(self,*args,**kwargs):
            result=original(self,*args,**kwargs)
            for r in result:
                if r['id'] in done:r['task_category']='待发布';r['in_queue']=True
            return result
        monkeypatch.setattr(Production,'list_drafts',records)
        monkeypatch.setattr('xhs_assistant.review.Review.finish',lambda self,t,key,*a:done.add(key))
        monkeypatch.setattr('xhs_assistant.publication_plan.PublicationPlan.add',lambda *a:None)
        ui.reload(keys[0]);settle(h)
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('制作中'));settle(h)
        if hidden:h.search.setText(keys[0]);settle(h)
        ui.content_flow.finish(dict(ui.detail['draft']));settle(h)
        assert ui.task_filter.currentData()=='制作中'
        assert ui.tasks.count()==1 and ui.copy.key==keys[1], (ui.content_flow.message.text(),ui.records,done)
        assert ui.detail['draft']['id']==keys[1]
        assert not ui.content_flow.state['review']
        ui.content_flow.finish(dict(ui.detail['draft']));settle(h)
        assert ui.task_filter.currentData()=='待发布' and ui.tasks.count()==2
        assert done==set(keys)
    finally:w.close();h.close_service()
