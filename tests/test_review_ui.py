"""The task workspace replaces the separate finished-note page."""
from threading import Event
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from tests.test_production_ui import APP, seed, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.production import Production
from xhs_assistant.qianfan import Qianfan
from xhs_assistant.library import now


def test_switch_keeps_page_enabled_and_discards_outgoing_detail(tmp_path, monkeypatch):
    window=MainWindow(Runtime(tmp_path/'data')); host=window.library; ui=host.production
    entered=Event(); release=Event()
    try:
        track,_,product,_=seed(host,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'boost',None,3)); ui.reload(keys[0]);settle(host)
        window.show();host.tabs.setCurrentWidget(ui); APP.processEvents()
        old=ui.copy.editors['body'].toPlainText(); original=Production.detail
        def delayed(service,t,k):
            if k==keys[1]: entered.set();assert release.wait(5)
            return original(service,t,k)
        monkeypatch.setattr(Production,'detail',delayed)
        row=lambda key: next(i for i in range(ui.tasks.count()) if ui.tasks.item(i).data(Qt.UserRole)['id']==key)
        ui.tasks.setCurrentRow(row(keys[1]));assert entered.wait(2)
        assert host.tabs.isEnabled() and ui.tasks.isEnabled() and ui.copy.isEnabled()
        assert ui.upper.count()==2  # The input cover must not become another splitter pane.
        assert ui.loading_cover.geometry().contains(ui.workspaces.mapTo(ui,ui.workspaces.rect().center()))
        assert not ui.loading_cover.geometry().intersects(ui.task_pane.geometry())
        assert ui.copy.editors['body'].toPlainText()==old and ui.loading_cover.isVisible()
        ui.tasks.setCurrentRow(row(keys[2])); release.set();settle(host)
        assert ui.detail['draft']['id']==keys[2] and ui.copy.key==keys[2]
        assert not ui.loading_cover.isVisible()
    finally:release.set();settle(host);window.close();host.close_service()


def test_category_filters_follow_publication_receipts(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production
    try:
        external_id = 'a' * 24
        track,_,product,_=seed(host,tmp_path,external_id=external_id)
        keys=ui.service.create_plan(ui.service.preview(track,product,'boost',None,3));ui.reload();settle(host)
        target = '2026-11-13'
        historical_note = dict(id='b' * 24, account_id='123', account_name='测试账号',
                               title='历史笔记', published_at=f'{target}T12:00:00+08:00',
                               products=[external_id])
        assert Qianfan(host.service).ingest(target,target,[historical_note],verified=True)==1
        assert ui.service.statistics(track,product)['collected']==1
        assert all(r['publication_status']=='未发布' for r in ui.service.list_drafts(track))
        host.service.db.submit(lambda c:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',(uuid4().hex,keys[0],'succeeded','synthetic receipt',now()))).result()
        ui.reload();settle(host);assert ui.tasks.count()==2
        ui.check_tasks(True)
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('已发布'));settle(host)
        assert ui.tasks.count()==1 and not ui.checked_tasks()
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('all'));settle(host)
        assert ui.tasks.count()==3
        assert not hasattr(ui, 'queue_only')
        assert not host.service.query('SELECT * FROM publication_queue')
        assert len(ui.service.list_drafts(track))==3
        assert all(host.tabs.tabText(i)!='待发布成稿库' for i in range(host.tabs.count()))
        host.tabs.setCurrentWidget(ui);window.show();APP.processEvents()
        assert not any(b.isVisible() and b.text() in ('图片版本','将此结果设为当前图片','完成制作并入库','加入本次清单','移出清单') for b in ui.findChildren(QPushButton))
    finally:window.close();host.close_service()
