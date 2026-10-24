import time
import json
from PySide6.QtWidgets import QPushButton
from tests.test_production_ui import APP, settle
from test_image_processing import scene
from test_caopanshou_publication import ready
from xhs_assistant.app import MainWindow
from xhs_assistant.publication_history import PublicationHistory
from xhs_assistant.caopanshou_publication import load_config


def test_release_requires_explicit_connection_then_dispatches_real_adapter(scene,monkeypatch):
    ready(scene);_,lib,_,_,track,key,_=scene
    lib.bind_track_browsers(track,[1,2])
    connected=[];dispatched=[]
    def bind(seq):
        connected.append(seq)
        return {'sequence':seq,'profile_id':f'fake-{seq}','identity_mode':'window','base_url':'http://127.0.0.1:54345'}
    def execute(job,stop,notify,identity,**kwargs):
        dispatched.append((job,kwargs))
        notify('submit_intent');notify('success_page')
        return {'status':'success','attempted':True,'success_page':True}
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',bind)
    monkeypatch.setattr('xhs_assistant.caopanshou_core.entry.execute',execute)
    window=MainWindow(scene[0]);host=window.library;p=host.production
    def wait():
        end=time.monotonic()+10
        while p.browser.running and time.monotonic()<end:
            APP.processEvents();p.browser.poll();time.sleep(.01)
        assert not p.browser.running
    try:
        settle(host);host.refresh_all(track);settle(host)
        p.task_filter.setCurrentIndex(p.task_filter.findData('待发布'));settle(host);p.reload(key);settle(host)
        host.navigate('发布笔记');host.publish_workspace.refresh()
        assert not connected and not p.browser.start.isEnabled()
        host.browser_choice.setCurrentIndex(host.browser_choice.findData(1))
        assert not connected and not p.browser.start.isEnabled()
        p.browser.connect_selected();wait()
        assert connected==[1] and p.browser.start.isEnabled()
        host.browser_choice.setCurrentIndex(host.browser_choice.findData(2))
        assert p.browser.bound_account is None and not p.browser.start.isEnabled()
        p.browser.connect_selected();wait()
        config_path = lib.root / 'caopanshou-publish-settings.json'
        config_path.write_text('{', encoding='utf-8')
        p.browser.start.click()
        assert not dispatched and '发布设置无法读取' in p.browser.status.text()
        config_path.write_text('{"bind_product": true}', encoding='utf-8')
        p.browser.start.click();wait()
        assert len(dispatched)==1 and dispatched[0][0].sequence==2
        assert dispatched[0][1]['fill_only'] is False
        assert lib.query('SELECT state FROM publication_records')[0]['state']=='succeeded'
    finally:
        settle(host);window.close();host.close_service()


def test_single_publish_settings_history_and_no_implicit_connection(scene,tmp_path,monkeypatch):
    ready(scene);_,lib,_,_,track,key,_=scene
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',lambda *a:(_ for _ in ()).throw(AssertionError('implicit bind')))
    window=MainWindow(scene[0]);host=window.library;p=host.production
    try:
        settle(host);host.refresh_all(track);settle(host)
        p.task_filter.setCurrentIndex(p.task_filter.findData('待发布'));settle(host);p.reload(key);settle(host)
        window.show();host.navigate('发布笔记')
        p.browser.local_scenario='normal';host.publish_workspace.refresh()
        assert not hasattr(p.browser,'resume') and p.browser.fill_test.text()=='仅填写验证（不发布）'
        p.browser.start.click()
        end=time.monotonic()+10
        while p.browser.running and time.monotonic()<end:
            APP.processEvents();p.browser.poll();time.sleep(.01)
        assert not p.browser.running and '发布成功' in p.browser.status.text()
        record=PublicationHistory(lib).list(track,state='',include_simulated=True)[0]
        assert record['state']=='succeeded'
        exported=tmp_path/'history.json';PublicationHistory.export(exported,[record])
        payload=json.loads(exported.read_text('utf-8'))
        assert payload['format']=='xhs-publication-records' and 'note_id' not in payload['records'][0]
        assert not hasattr(host.publication_history,'copy_note')
        host.input_timing.bind_product.setChecked(False);host.input_timing.persist()
        assert load_config(lib.root)['bind_product'] is False
        settle(host)
    finally:
        settle(host);window.close();host.close_service()


def test_binding_settings_reload_and_save_error(scene,tmp_path,monkeypatch):
    from xhs_assistant import publication_settings
    from PySide6.QtGui import QFont, QFontDatabase
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    APP.setFont(QFont('Microsoft YaHei',10))
    window=MainWindow(scene[0]);host=window.library
    try:
        settle(host);window.show();window.resize(1440,900);host.navigate('通用设置');APP.processEvents()
        widget=host.input_timing
        assert not hasattr(widget,'speed') and not hasattr(widget,'after')
        assert [widget.window_action.itemData(i) for i in range(widget.window_action.count())] == ['minimize', 'keep']
        widget.window_action.setCurrentIndex(widget.window_action.findData('minimize'))
        widget.bind_product.setChecked(False);widget.save.click()
        assert '已保存' in widget.status.text()
        host.navigate('商品库');host.navigate('通用设置');APP.processEvents()
        assert not widget.bind_product.isChecked()
        assert widget.window_action.currentData() == 'minimize'
        assert load_config(host.service.root)['after_publish_window'] == 'minimize'
        def denied(*a,**kw):raise OSError('read-only fixture')
        monkeypatch.setattr(publication_settings,'write_json',denied)
        widget.bind_product.setChecked(True);widget.save.click()
        assert '保存失败' in widget.status.text()
        assert load_config(host.service.root)['bind_product'] is False
        assert not host.production.browser.running
        assert window.grab().save(str(tmp_path/'binding-settings.png'))
    finally:
        settle(host);window.close();host.close_service()


def test_binding_toggle_autosaves_before_navigation_and_reloads_after_restart(scene):
    from xhs_assistant.input_timing_ui import InputTimingWidget
    from xhs_assistant.caopanshou_publication import task_fields
    from xhs_assistant.publication import Publication
    from xhs_assistant.publication_simulation import SIMULATED_ACCOUNT
    ready(scene)
    window=MainWindow(scene[0]);host=window.library
    try:
        settle(host);window.show();host.navigate('通用设置');APP.processEvents()
        widget=host.input_timing
        widget.bind_product.click()  # No separate save click.
        host.navigate('商品库');host.navigate('通用设置');APP.processEvents()
        assert not widget.bind_product.isChecked()
        assert load_config(host.service.root)['bind_product'] is False
        reloaded=InputTimingWidget(host)
        reloaded.show();APP.processEvents()
        assert not reloaded.bind_product.isChecked()
        service=Publication(scene[1])
        attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
        job=task_fields(attempt['snapshot'],service.files(attempt['snapshot']))
        assert job.bind_product is False and job.product_id is None
        widget.bind_product.click()
        assert load_config(host.service.root)['bind_product'] is True
        widget.window_action.setCurrentIndex(widget.window_action.findData('minimize'))
        assert load_config(host.service.root)['after_publish_window']=='minimize'
        reloaded.close()
    finally:
        settle(host);window.close();host.close_service()


def test_autosave_failure_keeps_selection_on_navigation_until_retry(scene,monkeypatch):
    from xhs_assistant import publication_settings
    window=MainWindow(scene[0]);host=window.library
    try:
        settle(host);window.show();host.navigate('通用设置');APP.processEvents()
        widget=host.input_timing
        def denied(*a,**kw):raise OSError('read-only fixture')
        with monkeypatch.context() as patch:
            patch.setattr(publication_settings,'write_json',denied)
            widget.bind_product.click()
            assert '保存失败' in widget.status.text()
            assert load_config(host.service.root)['bind_product'] is True
            host.navigate('商品库');host.navigate('通用设置');APP.processEvents()
            assert not widget.bind_product.isChecked()
            assert '保存失败' in widget.status.text()
        widget.save.click()
        assert load_config(host.service.root)['bind_product'] is False
        host.navigate('商品库');host.navigate('通用设置');APP.processEvents()
        assert not widget.bind_product.isChecked()
    finally:
        settle(host);window.close();host.close_service()


def test_settings_loading_never_autosaves_defaults_or_another_directory(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from xhs_assistant import publication_settings
    from xhs_assistant.input_timing_ui import InputTimingWidget
    first=tmp_path/'first';second=tmp_path/'second'
    first.mkdir();second.mkdir()
    publication_settings.save_config(first,{'bind_product':False,'after_publish_window':'minimize'})
    publication_settings.save_config(second,{'bind_product':True,'after_publish_window':'keep'})
    writes=[]
    monkeypatch.setattr(publication_settings,'write_json',lambda *a: writes.append(a))
    host=SimpleNamespace(service=SimpleNamespace(root=first))
    widget=InputTimingWidget(host)
    try:
        widget.show();APP.processEvents()
        assert not widget.bind_product.isChecked() and widget.window_action.currentData()=='minimize'
        widget.hide();host.service.root=second
        widget.bind_product.setChecked(True)  # A stale UI event must not save into the new root.
        assert not writes and '资料目录已变化' in widget.status.text()
        widget.show();APP.processEvents()
        assert widget.bind_product.isChecked() and widget.window_action.currentData()=='keep'
        assert not writes
        assert publication_settings.load_config(first)=={'bind_product':False,'after_publish_window':'minimize','browser_layout':'tile'}
        assert publication_settings.load_config(second)=={'bind_product':True,'after_publish_window':'keep','browser_layout':'tile'}
    finally:
        widget.close()
