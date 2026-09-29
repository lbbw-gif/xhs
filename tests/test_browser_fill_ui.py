import time
import pytest
from threading import Event

from tests.test_production_ui import APP, seed, settle
from test_browser_fill import FakePage, ACCOUNT
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.browser_fill import BrowserSettings, BrowserFill
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.importers import ImageInput


def poll(panel):
    end=time.monotonic()+5
    while panel.running and time.monotonic()<end:
        APP.processEvents();time.sleep(.01)
    APP.processEvents();assert not panel.running


@pytest.mark.parametrize('outcome',['stop','success','failure','preflight'])
def test_fill_locks_only_active_copy_and_restores_on_every_exit(tmp_path,monkeypatch,outcome):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;p=host.production
    entered=Event();release=Event()
    try:
        track,_,product,photos=seed(host,tmp_path)
        key,other=p.service.create_plan(p.service.preview(track,product,'boost',None,2))
        detail=p.service.detail(track,key)
        p.service.import_images(track,key,detail['draft']['revision'],[ImageInput(v) for v in photos[:2]], [s['id'] for s in detail['slots']])
        PublicationPlan(host.service).add(track,[key]);BrowserSettings(host.service.root).save(ACCOUNT)
        p.reload(key);settle(host);window.show();host.tabs.setCurrentWidget(p)
        page=FakePage()
        def upload(files):
            entered.set();assert release.wait(10)
            if outcome=='failure':raise RuntimeError('test failure')
            page.calls.append(('images',files))
        page.upload=upload;monkeypatch.setattr(p.browser,'adapter',lambda:page)
        # Unsaved local text must be flushed before preparing the snapshot.
        p.copy.editors['title'].setPlainText('本次最新标题')
        if outcome=='preflight':
            monkeypatch.setattr(BrowserFill,'prepare',lambda *args: (_ for _ in ()).throw(ValueError('测试前置检查失败')))
        p.browser.local_scenario = 'normal'
        p.browser.fill()
        assert all(e.isReadOnly() for e in p.copy.editors.values())
        assert not p.copy.random_button.isEnabled() and not p.copy.save_button.isEnabled()
        if outcome=='preflight':
            poll(p.browser)
            assert all(not e.isReadOnly() for e in p.copy.editors.values())
            assert '测试前置检查失败' in p.browser.status.text()
            return
        assert entered.wait(3)
        assert p.browser.running and host.tabs.isEnabled() and p.tasks.isEnabled()
        assert not p.browser.start.isEnabled() and p.browser.cancel.isEnabled()
        p.browser.fill()
        assert len(BrowserFill(host.service).history(track,key))==1
        p.copy.show_candidate({'title':'候选'},'AI 候选',True)
        assert not p.copy.adopt_button.isEnabled()
        p.copy.adopt_candidate()
        assert p.copy.editors['title'].toPlainText()=='本次最新标题'
        p.tasks.setCurrentRow(next(i for i in range(p.tasks.count()) if p.tasks.item(i).data(256)['id']==other));settle(host)
        assert all(not e.isReadOnly() for e in p.copy.editors.values())
        p.copy.editors['title'].setPlainText('其他任务仍可编辑');assert p.copy.flush()
        p.tasks.setCurrentRow(next(i for i in range(p.tasks.count()) if p.tasks.item(i).data(256)['id']==key));settle(host)
        assert all(e.isReadOnly() for e in p.copy.editors.values())
        if outcome=='stop':
            p.browser.request_stop()
            assert all(e.isReadOnly() for e in p.copy.editors.values())
        release.set();poll(p.browser)
        assert all(not e.isReadOnly() for e in p.copy.editors.values())
        assert p.copy.random_button.isEnabled() and p.copy.save_button.isEnabled()
        record=BrowserFill(host.service).history(track,key)[0]
        assert record['state']=={'stop':'interrupted','success':'filled','failure':'failed'}[outcome]
        assert '本次最新标题' in record['snapshot']
        assert not host.service.query('SELECT * FROM publication_records')
    finally:
        release.set();poll(p.browser);settle(host);window.close();host.close_service()
