import json
import pytest
from unittest.mock import Mock
from tests.test_production_ui import APP, seed, settle
from test_browser_fill_ui import poll
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.browser_fill import BrowserFill, BrowserSettings
from xhs_assistant.importers import ImageInput
from xhs_assistant.publication_plan import PublicationPlan


@pytest.mark.parametrize('scenario,state', [('normal','filled'), ('existing','failed'), ('upload_failed','failed'), ('stop','interrupted')])
def test_local_workspace_real_snapshot_history_and_cross_page_stop(tmp_path, monkeypatch, scenario, state):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,photos=seed(h,tmp_path)
        key=p.service.create_plan(p.service.preview(track,product,'boost',None,1))[0]
        detail=p.service.detail(track,key)
        p.service.import_images(track,key,detail['draft']['revision'],[ImageInput(v) for v in photos[:2]], [s['id'] for s in detail['slots']])
        PublicationPlan(h.service).add(track,[key]);p.reload(key);settle(h)
        forbidden=Mock(side_effect=AssertionError('real account settings must not be read'))
        monkeypatch.setattr(BrowserSettings,'load',forbidden)
        p.copy.editors['title'].setPlainText('模拟验收标题')
        w.show();h.navigate('发布前填写');panel=p.browser
        panel.local_scenario = scenario if scenario != 'stop' else 'normal'
        h.publish_workspace.refresh()
        panel.fill()  # Explicit legacy fill-only path; publishing is tested separately.
        assert panel.running and h.browser_footer.isVisible()
        assert all(e.isReadOnly() for e in p.copy.editors.values())
        h.navigate('商品库');APP.processEvents()
        assert h.browser_footer.isVisible()
        if scenario=='stop': h.browser_footer_stop.click()
        poll(panel)
        assert not h.browser_footer.isVisible()
        assert all(not e.isReadOnly() for e in p.copy.editors.values())
        result=BrowserFill(h.service).history(track,key)[0]
        assert result['state']==state and '本地模拟' in result['message']
        assert json.loads(result['snapshot'])['account']['simulation'] is True
        assert json.loads(result['evidence'])['simulation'] is True
        assert '模拟验收标题' in result['snapshot']
        assert h.service.query('SELECT * FROM publication_records')==[]
        forbidden.assert_not_called()
        h.navigate('发布前填写')
        assert '本地模拟结果' in h.publish_workspace.preview.toPlainText()
        if state=='filled':assert '模拟验收标题' in h.publish_workspace.preview.toPlainText()
        elif scenario in ('existing','upload_failed'):assert panel.current_adapter.copy=={}
        panel.history();assert h.operation_log.task.text()==key
    finally:
        p.browser.request_stop();poll(p.browser);settle(h);w.close();h.close_service()
    again=MainWindow(Runtime(tmp_path/'data'))
    try:
        stored=BrowserFill(again.library.service).history(track,key)[0]
        assert stored['state']==state and '本地模拟' in stored['message']
    finally:settle(again.library);again.close();again.library.close_service()


def test_switching_data_directory_clears_simulated_result(tmp_path):
    w=MainWindow(Runtime(tmp_path/'old'));h=w.library
    try:
        settle(h);panel=h.production.browser
        panel.last_key='old-task';panel.last_preview='old simulated content'
        panel.bound_account={'account_name':'old account','account_id':'old'}
        h.refresh_account_panel()
        new=tmp_path/'new';new.mkdir()
        h.use_directory(str(new));settle(h);h.navigate('发布前填写')
        assert panel.last_key is None and panel.last_preview==''
        assert panel.bound_account is None and 'old account' not in h.account_summary.text()
        assert h.publish_workspace.preview.toPlainText()==''
    finally:settle(h);w.close();h.close_service()
