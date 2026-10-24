from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QComboBox
from test_image_processing import scene
from tests.test_production_ui import APP, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.input_timing_ui import InputTimingWidget
from xhs_assistant import publication_settings


def test_layout_setting_is_only_in_system_settings_and_persists_across_restart(scene):
    window=MainWindow(scene[0]);host=window.library
    try:
        settle(host);window.show();host.navigate('通用设置');APP.processEvents()
        widget=host.input_timing
        assert widget.browser_layout.isVisible()
        assert widget.browser_layout.accessibleName()=='浏览器排列'
        assert [widget.browser_layout.itemData(i) for i in range(2)]==['tile','keep']
        assert not any(combo.accessibleName()=='浏览器排列' for combo in host.plan_workspace.findChildren(QComboBox))
        widget.browser_layout.setCurrentIndex(widget.browser_layout.findData('keep'))
        assert publication_settings.load_config(host.service.root)['browser_layout']=='keep'
        host.navigate('商品库');host.navigate('通用设置');APP.processEvents()
        assert widget.browser_layout.currentData()=='keep'
        again=InputTimingWidget(host);again.show();APP.processEvents()
        assert again.browser_layout.currentData()=='keep'
        again.close()
        widget.bind_product.click()
        widget.window_action.setCurrentIndex(widget.window_action.findData('minimize'))
        config=publication_settings.load_config(host.service.root)
        assert config['browser_layout']=='keep' and config['after_publish_window']=='minimize'
        assert not host.production.browser.running and not host.plan_workspace.runner.running
    finally:window.close();host.close_service()


def test_layout_save_failure_keeps_selection_on_navigation_and_can_retry(scene,monkeypatch):
    window=MainWindow(scene[0]);host=window.library
    try:
        settle(host);window.show();host.navigate('通用设置');APP.processEvents();widget=host.input_timing
        with monkeypatch.context() as patch:
            patch.setattr(publication_settings,'write_json',lambda *a: (_ for _ in ()).throw(OSError('offline write denied')))
            widget.browser_layout.setCurrentIndex(widget.browser_layout.findData('keep'))
            assert widget.pending and '保存失败' in widget.status.text()
            assert publication_settings.load_config(host.service.root)['browser_layout']=='tile'
            host.navigate('商品库');host.navigate('通用设置');APP.processEvents()
            assert widget.browser_layout.currentData()=='keep' and '保存失败' in widget.status.text()
        widget.save.click()
        assert not widget.pending and publication_settings.load_config(host.service.root)['browser_layout']=='keep'
    finally:window.close();host.close_service()


def test_loading_settings_and_stale_directory_events_never_write(tmp_path,monkeypatch):
    first=tmp_path/'first';second=tmp_path/'second';first.mkdir();second.mkdir()
    publication_settings.save_config(first,dict(bind_product=True,browser_layout='keep'))
    publication_settings.save_config(second,dict(bind_product=False,browser_layout='tile'))
    writes=[];monkeypatch.setattr(publication_settings,'write_json',lambda *a:writes.append(a))
    host=SimpleNamespace(service=SimpleNamespace(root=first))
    widget=InputTimingWidget(host)
    try:
        widget.show();APP.processEvents();assert widget.browser_layout.currentData()=='keep' and not writes
        widget.hide();host.service.root=second;widget.browser_layout.setCurrentIndex(0)
        assert not writes and '资料目录已变化' in widget.status.text()
        widget.show();APP.processEvents()
        assert widget.browser_layout.currentData()=='tile' and not writes
    finally:widget.close()
