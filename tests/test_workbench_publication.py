import json
from contextlib import contextmanager
from threading import Event
from unittest.mock import Mock
import pytest
from test_image_processing import scene,submit,success_runner
from tests.test_production_ui import APP,settle
from test_browser_fill_ui import poll
from xhs_assistant.review import Review
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.workbench_publication import WorkbenchPublication
from xhs_assistant.browser_fill import FillError
from xhs_assistant.local_fill import LocalPublicationAdapter,SIMULATED_ACCOUNT
from xhs_assistant.app import MainWindow


def approve(scene):
    _,lib,_,processor,track,key,settings=scene
    processor.run(submit(scene),settings,runner=success_runner)
    review=Review(lib);review.approve(track,key,review.preview(track,key)['snapshot'])
    PublicationPlan(lib).add(track,[key])


def test_explicit_resume_preserves_upload_and_publishes_once(scene):
    approve(scene); _,lib,_,_,track,key,_=scene
    service=WorkbenchPublication(lib)
    prior=service.prepare(track,key,SIMULATED_ACCOUNT)
    service.update(prior['id'],'failed','查找同名话题：测试','用户手动完成话题')
    attempt=service.prepare_resume(track,key,SIMULATED_ACCOUNT)
    class ResumeAdapter(LocalPublicationAdapter):
        def inspect(self): return dict(account_id=SIMULATED_ACCOUNT['account_id'],empty=False)
        def upload(self,files): raise AssertionError('must not upload again')
        def fill_copy(self,copy): raise AssertionError('must not rewrite copy')
        def resume_topics(self,snapshot,files):
            self.copy=dict(snapshot['copy'])
            self.images=[dict(sha256=i['sha256']) for i in snapshot['images']]
    adapter=ResumeAdapter(Event(),delay=0)
    assert '发布成功' in service.run(attempt,adapter,Event())
    assert adapter.clicks==1
    service.run(attempt,adapter,Event())
    assert adapter.clicks==1
    assert lib.query('SELECT state FROM browser_fill_attempts WHERE id=?',(prior['id'],))[0]['state']=='failed'
    with pytest.raises(FillError):service.prepare_resume(track,key,SIMULATED_ACCOUNT)


@pytest.mark.parametrize('change',['account','stage','submitted','snapshot'])
def test_resume_rejects_unrelated_or_submitted_attempt(scene,change):
    approve(scene); _,lib,_,_,track,key,_=scene
    service=WorkbenchPublication(lib); prior=service.prepare(track,key,SIMULATED_ACCOUNT)
    service.update(prior['id'],'failed','上传图片' if change=='stage' else '填写话题')
    account=dict(SIMULATED_ACCOUNT)
    if change=='account':account['account_id']='other'
    if change=='submitted':
        lib.db.submit(lambda c:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',(prior['id'],key,'failed','{}','test'))).result()
    if change=='snapshot':
        altered=dict(prior['snapshot']);altered['copy']={**altered['copy'],'title':'changed'}
        lib.db.submit(lambda c:c.execute('UPDATE browser_fill_attempts SET snapshot=? WHERE id=?',(json.dumps(altered),prior['id']))).result()
    with pytest.raises(FillError):service.prepare_resume(track,key,account)
    assert len(service.history(track,key))==1


def test_workbench_requires_current_approval_and_binding_before_browser(scene):
    _,lib,_,processor,track,key,settings=scene
    processor.run(submit(scene),settings,runner=success_runner);PublicationPlan(lib).add(track,[key])
    service=WorkbenchPublication(lib)
    with pytest.raises(FillError,match='成稿确认'):service.prepare(track,key,SIMULATED_ACCOUNT)
    account={**SIMULATED_ACCOUNT,'simulation':False,'sequence':4}
    with pytest.raises(FillError,match='不属于'):service.prepare(track,key,account)
    assert not lib.query('SELECT * FROM browser_fill_attempts')


@pytest.mark.parametrize('scenario,state',[('normal','succeeded'),('publish_failed','failed'),('uncertain','uncertain'),('stop',None)])
def test_gui_one_click_publishes_current_note_and_refreshes(scene,scenario,state):
    approve(scene);_,lib,_,_,track,key,_=scene
    w=MainWindow(scene[0]);h=w.library;p=h.production
    try:
        settle(h);h.refresh_all(track);settle(h);p.task_filter.setCurrentIndex(p.task_filter.findData("待发布"));settle(h);p.reload(key);settle(h)
        w.show();h.navigate('发布笔记');p.browser.local_scenario='normal' if scenario=='stop' else scenario
        h.publish_workspace.refresh();p.browser.start.click()
        assert p.browser.running and p.browser.active_publishing
        assert p.copy.fill_locked
        if scenario=='stop':h.browser_footer_stop.click()
        poll(p.browser);settle(h)
        records=lib.query('SELECT * FROM publication_records')
        if state:
            assert len(records)==1 and records[0]['state']==state
            assert p.browser.current_adapter.clicks==1
            assert ('simulated-note-id' in p.browser.last_preview)==(state=='succeeded')
        else:assert not records and p.browser.current_adapter.clicks==0
        assert not p.copy.fill_locked
        assert bool(lib.query('SELECT * FROM publication_queue'))==(state!='succeeded')
        h.navigate('发布记录');assert h.publication_history.table.rowCount()==0 # simulations excluded
        if state in ('succeeded','uncertain'):
            with pytest.raises(FillError):WorkbenchPublication(lib).prepare(track,key,SIMULATED_ACCOUNT)
    finally:poll(p.browser);settle(h);w.close();h.close_service()


def test_gui_explicit_account_production_path_uses_publisher_and_history(scene,monkeypatch,tmp_path):
    approve(scene);_,lib,_,_,track,key,_=scene
    account={'base_url':'http://127.0.0.1:54345','profile_id':'offline-four','sequence':4,
             'account_id':'offline-account','account_name':'离线账号'}
    lib.bind_track_browsers(track,[4])
    from xhs_assistant.integrations.track_browser import TrackBrowserAdapter
    bind=Mock(return_value=account);monkeypatch.setattr(TrackBrowserAdapter,'bind',bind)
    class OfflinePublisher(LocalPublicationAdapter):
        expected_account=account
        @contextmanager
        def connect(self,value):
            assert value==account;yield self
        def inspect(self):return {'account_id':account['account_id'],'empty':True,'ready':True}
    from xhs_assistant.integrations import workbench_publisher
    w=MainWindow(scene[0]);h=w.library;p=h.production
    factory=Mock(side_effect=lambda value:OfflinePublisher(p.browser.stop))
    monkeypatch.setattr(workbench_publisher,'WorkbenchPublisher',factory)
    try:
        settle(h);h.refresh_all(track);settle(h);p.task_filter.setCurrentIndex(p.task_filter.findData("待发布"));settle(h);p.reload(key);settle(h);w.show();h.navigate('发布笔记')
        bind.assert_not_called();p.browser.publish();factory.assert_not_called()
        h.navigate('账号连接');h.account_connect.click();poll(p.browser);bind.assert_called_once()
        h.navigate('发布笔记');p.browser.start.click();poll(p.browser);settle(h)
        factory.assert_called_once_with(account)
        assert lib.query('SELECT state FROM publication_records')[0]['state']=='succeeded'
        h.navigate('发布记录');table=h.publication_history
        assert table.table.rowCount()==1 and table.records[0]['product_id']=='1'
        table.copy_note.click();assert APP.clipboard().text()=='simulated-note-id'
        table.copy_product.click();assert APP.clipboard().text()=='1'
        table.search.setText('找不到');table.refresh();assert table.table.rowCount()==0
        table.search.clear();table.refresh();assert table.table.rowCount()==1
        from PySide6.QtWidgets import QFileDialog
        target=tmp_path/'mapping.json';monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *a: (str(target),''))
        table.export_button.click();export=json.loads(target.read_text('utf-8'))
        assert export['records'][0]['product_id']=='1' and export['count']==1
    finally:poll(p.browser);settle(h);w.close();h.close_service()
