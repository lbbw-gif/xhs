"""Legacy input pacing must neither change data nor block the new input mode."""
import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QPushButton, QSpinBox

from test_production_ui import APP, settle
from test_browser_fill_ui import poll
from test_image_processing import scene
from test_publication_plans import ready
from test_publication_plans_ui import ui, generate, settle as settle_plan
from xhs_assistant.app import MainWindow
from xhs_assistant.input_timing_ui import InputTimingWidget
from xhs_assistant.library import Library
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.storage import Runtime


LEGACY_SETTINGS = {
    'publication_input_cpm_range': 'invalid historical range',
    'publication_input_delay_ms': '80',
}


def keep_legacy(library):
    for key, value in LEGACY_SETTINGS.items():
        library.db.set(key, value)


def assert_legacy(library):
    assert {key: library.db.get(key) for key in LEGACY_SETTINGS} == LEGACY_SETTINGS


def test_input_notice_has_no_pacing_controls_and_preserves_old_settings(tmp_path):
    root = tmp_path / 'settings'
    runtime = Runtime(root)
    library = Library(runtime)
    keep_legacy(library)
    widget = InputTimingWidget(SimpleNamespace(service=library))
    try:
        widget.show()
        APP.processEvents()
        assert widget.status.text() == '标题与正文粘贴，话题按键输入。\n填写时会覆盖系统剪贴板中的内容。'
        assert widget.findChildren(QSpinBox) == []
        assert widget.findChildren(QPushButton) == []
        widget.hide()
        widget.show()
        APP.processEvents()
        assert_legacy(library)
    finally:
        widget.close()
        runtime.close()
    again = Runtime(root)
    try:
        assert_legacy(Library(again))
    finally:
        again.close()


@pytest.mark.parametrize('entry', ['fill', 'publish'])
def test_single_note_entry_ignores_invalid_legacy_input_range(scene, entry):
    _, keys = ready(scene)
    runtime, library, _, _, track, _, _ = scene
    PublicationPlan(library).add(track, keys)
    keep_legacy(library)
    window = MainWindow(runtime)
    host = window.library
    panel = host.production.browser
    try:
        settle(host)
        host.refresh_all(track)
        settle(host)
        host.production.task_filter.setCurrentIndex(host.production.task_filter.findData('待发布'))
        settle(host)
        host.production.reload(keys[0])
        settle(host)
        panel.local_scenario = 'normal'
        getattr(panel, entry)()
        assert panel.running, panel.status.text()
        poll(panel)
        attempts = library.query('SELECT state,snapshot FROM browser_fill_attempts')
        assert len(attempts) == 1 and attempts[0]['state'] == 'filled'
        assert not hasattr(panel.current_adapter, 'input_cpm')
        if entry == 'publish':
            assert library.query('SELECT state FROM publication_records')[0]['state'] == 'succeeded'
        else:
            assert library.query('SELECT * FROM publication_records') == []
        assert_legacy(library)
    finally:
        panel.request_stop()
        poll(panel)
        settle(host)
        window.close()
        host.close_service()


def test_plan_entry_ignores_invalid_legacy_input_range(ui):
    _, host, page, _, _ = ui
    keep_legacy(host.service)
    host.runtime.publication_simulation = True
    generate(ui)
    page.gap_max.setValue(0)
    page.generate_button.click()
    settle_plan(host)
    page.save_button.click()
    settle_plan(host)
    assert page.plan['simulation']

    def wait_runner():
        deadline = time.monotonic() + 10
        while page.runner.running and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(.01)
        APP.processEvents()
        assert not page.runner.running

    page.runner.connect_windows()
    wait_runner()
    page.runner.start()
    assert page.runner.running
    wait_runner()
    settle_plan(host)
    assert page.plan['state'] == 'completed'
    assert all(item['state'] == 'succeeded' for item in page.items)
    assert_legacy(host.service)
