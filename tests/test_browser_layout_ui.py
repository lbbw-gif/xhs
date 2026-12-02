from types import SimpleNamespace
import pytest
from test_image_processing import scene
from tests.test_production_ui import APP, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.input_timing_ui import InputTimingWidget
from xhs_assistant import publication_settings


def test_legacy_layout_setting_persists_across_widget_reload(scene):
    window=MainWindow(scene[0]);host=window.library
    try:
        settle(host)
        widget=InputTimingWidget(host);widget.show();APP.processEvents()
        assert widget.browser_layout.isVisible()
        assert widget.browser_layout.accessibleName()=='浏览器排列'
        assert [widget.browser_layout.itemData(i) for i in range(2)]==['tile','keep']
        widget.browser_layout.setCurrentIndex(widget.browser_layout.findData('keep'))
        assert publication_settings.load_config(host.service.root)['browser_layout']=='keep'
        assert widget.browser_layout.currentData()=='keep'
        again=InputTimingWidget(host);again.show();APP.processEvents()
        assert again.browser_layout.currentData()=='keep'
        again.close()
        widget.bind_product.click()
        widget.window_action.setCurrentIndex(widget.window_action.findData('minimize'))
        config=publication_settings.load_config(host.service.root)
        assert config['browser_layout']=='keep' and config['after_publish_window']=='minimize'
        widget.close()
    finally:window.close();host.close_service()


def test_legacy_layout_save_failure_keeps_selection_and_can_retry(scene,monkeypatch):
    window=MainWindow(scene[0]);host=window.library
    try:
        settle(host)
        widget=InputTimingWidget(host);widget.show();APP.processEvents()
        with monkeypatch.context() as patch:
            patch.setattr(publication_settings,'write_json',lambda *a: (_ for _ in ()).throw(OSError('offline write denied')))
            widget.browser_layout.setCurrentIndex(widget.browser_layout.findData('keep'))
            assert widget.pending and '保存失败' in widget.status.text()
            assert publication_settings.load_config(host.service.root)['browser_layout']=='tile'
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
