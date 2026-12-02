from concurrent.futures import Future

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QPushButton

from tests.test_library_ui import APP, settle
from tests.test_operation_log_ui import settle_log
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.navigation_ui import GROUPS


def test_navigation_retains_instances_and_group_selection(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data')); h=window.library
    try:
        settle(h); window.showMaximized(); APP.processEvents()
        identities={name:id(page) for name,page in h.navigation.pages.items()}
        assert tuple(GROUPS) == ('批量采集', '资料管理', '内容制作', '笔记运营', '系统设置')
        assert GROUPS['笔记运营'] == ('商品笔记', '商品精选笔记', '推广计划', '发布记录')
        assert h.navigation.pages['商品精选笔记'] is h.qianfan_featured
        for group, names in GROUPS.items():
            h.navigation.buttons[group].click()
            assert h.navigation.buttons[group].isChecked()
            assert [h.navigation.items.item(i).text() for i in range(h.navigation.items.count())] == list(names)
            for row, name in enumerate(names):
                h.navigation.items.setCurrentRow(row)
                APP.processEvents()
                if name == '操作日志':settle_log(h.operation_log)
                assert h.navigation.title.text()==name
                assert h.tabs.currentWidget() is h.navigation.pages[name]
                assert h.tracks.isVisible()
        assert identities=={name:id(page) for name,page in h.navigation.pages.items()}
        h.navigate('对标笔记'); h.navigate('任务编排')
        assert not h.navigate('制作计划')
        assert h.navigation.items.count()==1
        h.navigation.buttons['资料管理'].click()
        assert h.navigation.current=='对标笔记'
        assert h.production.processing.start is not None
        assert window.isMaximized()
    finally:window.close();h.close_service()


def test_track_manager_persists_identity_and_navigation_guard(tmp_path,monkeypatch):
    window=MainWindow(Runtime(tmp_path/'data'));h=window.library
    try:
        settle(h);h.navigate('管理赛道')
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('耳饰',True))
        h.add_track();settle(h);first=h.current_track()
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('新名称',True))
        h.rename_track();settle(h)
        assert h.current_track()==first and h.track_list.currentItem().text()=='新名称'
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('项链',True))
        h.add_track();settle(h);second=h.current_track();assert second!=first
        h.track_list.setCurrentCell(0,0);h.select_managed_track();settle(h)
        assert h.current_track()==h.track_list.currentItem().data(Qt.UserRole)
        h.navigate('商品库')
        monkeypatch.setattr(h.production,'flush_copy',lambda:False)
        assert not h.navigate('任务编排')
        assert h.navigation.current=='商品库'
        monkeypatch.setattr(h.production,'flush_copy',lambda:True)
        future=Future();monkeypatch.setattr(h.pool,'submit',lambda work:future)
        assert h.busy(lambda:None)
        assert not h.navigation.top_controls.isEnabled()
        assert not h.navigate('管理赛道')
        future.set_result(None);h.poll()
        assert h.navigation.top_controls.isEnabled() and h.navigate('管理赛道')
    finally:window.close();h.close_service()
    again=Runtime(tmp_path/'data')
    try:
        from xhs_assistant.library import Library
        assert {t['id'] for t in Library(again).overview()['tracks']}=={first,second}
    finally:again.close()


def test_library_account_page_reads_current_library_on_entry(tmp_path):
    from xhs_assistant.library import Library
    from xhs_assistant.mobile_distribution import MobileDistribution

    window = MainWindow(Runtime(tmp_path / 'first'))
    host = window.library
    other = Runtime(tmp_path / 'second')
    try:
        settle(host)
        first = MobileDistribution(host.service).save_account('手机一')
        host.navigation.items.setCurrentRow(GROUPS['资料管理'].index('账号管理'))
        assert host.navigation.current == '账号管理'
        assert host.mobile_accounts.selected() == first
        assert host.navigate('对标笔记')
        second = MobileDistribution(Library(other)).save_account('手机二')
        original = host.service
        try:
            host.service = Library(other)
            assert host.navigate('账号管理')
            assert host.mobile_accounts.accounts.count() == 1
            assert host.mobile_accounts.selected() == second
        finally:
            host.service = original
    finally:
        window.close()
        host.close_service()
        other.close()


def test_web_publication_pages_and_settings_are_removed(tmp_path):
    window = MainWindow(Runtime(tmp_path / 'data'))
    host = window.library
    try:
        settle(host)
        removed = ('发布计划', '发布笔记', '窗口连接', '执行日志', '账号连接', '发布前填写', '填写记录')
        for name in removed:
            assert name not in host.navigation.pages and not host.navigate(name)
        assert not (set(removed) & {host.tabs.tabText(i) for i in range(host.tabs.count())})
        assert not any(hasattr(host, name) for name in ('publish_workspace', 'plan_workspace', 'input_timing', 'browser_footer'))
        assert not hasattr(host.production, 'browser')
        assert host.navigate('通用设置')
        assert [b.text() for b in host.tabs.currentWidget().findChildren(QPushButton)] == ['修改店铺名称', '手机分发账号']
        assert host.navigate('操作日志')
        settle_log(host.operation_log)
        assert host.operation_log.source.currentText() == '全部操作'
    finally:
        window.close()
        host.close_service()
