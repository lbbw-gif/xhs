from contextlib import contextmanager
from unittest.mock import Mock
import pytest
from xhs_assistant.integrations.window4 import Window4Client, Window4Adapter, BASE
from xhs_assistant.integrations.track_browser import TrackBrowserAdapter
from xhs_assistant.browser_fill import FillError, BrowserFill
from tests.test_production_ui import APP,seed,settle
from test_browser_fill_ui import poll
from test_browser_fill import FakePage
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.importers import ImageInput
from xhs_assistant.publication_plan import PublicationPlan


def test_window4_transport_rejects_other_profiles_and_endpoints(monkeypatch):
    calls=[]
    rows=[dict(id='one',seq=1),dict(id='four',seq=4)]
    def transport(self,path,payload):
        calls.append((path,payload))
        if path=='/browser/list':return {'list':rows}
        return {'http':'127.0.0.1:9222'}
    monkeypatch.setattr(Window4Client,'_request',transport)
    client=Window4Client()
    with pytest.raises(FillError):client.open_profile('one')
    assert all(path!='/browser/open' for path,_ in calls)
    assert client.open_profile('four')=='http://127.0.0.1:9222'
    assert [payload for path,payload in calls if path=='/browser/open']==[{'id':'four'}]
    rows[1]['seq']=3
    with pytest.raises(FillError):client.open_profile('four')
    with pytest.raises(FillError):client._post('/browser/close',{'id':'four'})
    with pytest.raises(FillError):Window4Client('http://127.0.0.1:12345')


def test_gui_real_mode_binds_only_on_click_and_logs_actual_fill(tmp_path,monkeypatch):
    account=dict(base_url=BASE,profile_id='four',sequence=4,account_id='account-1',account_name='test four')
    bind=Mock(return_value=account);monkeypatch.setattr(TrackBrowserAdapter,'bind',bind)
    @contextmanager
    def connect(self,selected):
        assert selected==account
        yield FakePage()
    monkeypatch.setattr(TrackBrowserAdapter,'connect',connect)
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,photos=seed(h,tmp_path)
        h.service.bind_track_browsers(track,[4])
        key=p.service.create_plan(p.service.preview(track,product,'boost',None,1))[0]
        d=p.service.detail(track,key)
        p.service.import_images(track,key,d['draft']['revision'],[ImageInput(v) for v in photos[:2]],[s['id'] for s in d['slots']])
        PublicationPlan(h.service).add(track,[key]);p.reload(key);settle(h)
        w.show();h.navigate('发布前填写')
        bind.assert_not_called();assert not p.browser.start.isEnabled()
        p.browser.fill();bind.assert_not_called()
        assert p.browser.current_adapter is None and not p.browser.running
        h.navigate('账号连接');h.account_connect.click();poll(p.browser)
        bind.assert_called_once();assert h.account_summary.text()=='已连接 4 号窗口'
        h.navigate('发布前填写');assert p.browser.start.isEnabled()
        p.browser.fill();poll(p.browser)  # Explicit fill-only test entry.
        result=BrowserFill(h.service).history(track,key)[0]
        assert result['state']=='filled' and '本地模拟' not in result['message']
        assert '4 号窗口' in h.publish_workspace.preview.toPlainText()
        assert h.service.query('select * from publication_records')==[]
    finally:p.browser.request_stop();poll(p.browser);settle(h);w.close();h.close_service()


def test_account_connection_failure_clears_previous_binding(tmp_path,monkeypatch):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        settle(h);track=h.service.save_track('连接测试');h.service.bind_track_browsers(track,[4])
        h.refresh_all(track);settle(h);p.browser.bound_account={'account_id':'old','sequence':4}
        def fail(self):raise FillError('连接失败')
        monkeypatch.setattr(TrackBrowserAdapter,'bind',fail)
        p.browser.connect_selected();poll(p.browser)
        assert p.browser.bound_account is None
        assert '连接失败' in h.account_summary.text()
    finally:settle(h);w.close();h.close_service()
