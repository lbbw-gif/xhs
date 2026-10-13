import time
import json
from PySide6.QtWidgets import QPushButton
from tests.test_production_ui import APP, settle
from test_image_processing import scene
from test_vl_publication import ready
from xhs_assistant.app import MainWindow
from xhs_assistant.publication_history import PublicationHistory
from xhs_assistant.vl_publication import load_config


def test_single_publish_settings_history_and_no_implicit_connection(scene,tmp_path,monkeypatch):
    ready(scene);_,lib,_,_,track,key,_=scene
    monkeypatch.setattr('xhs_assistant.vl_publication.bind_window',lambda *a:(_ for _ in ()).throw(AssertionError('implicit bind')))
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
        host.input_timing.speed.setCurrentText('280-320');host.input_timing.persist()
        assert load_config(lib.root)['typing_speed']=='280-320'
        settle(host)
    finally:
        settle(host);window.close();host.close_service()
