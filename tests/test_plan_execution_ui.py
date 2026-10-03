import time
import pytest
from test_image_processing import scene
from PySide6.QtWidgets import QMessageBox
from tests.test_publication_plans_ui import ui,generate,settle
from tests.test_production_ui import APP


def poll(page):
    end=time.monotonic()+10
    while page.runner.running and time.monotonic()<end:
        APP.processEvents();page.runner.poll();time.sleep(.01)
    assert not page.runner.running
    settle(page.host)


def save_simulation(ui,gap=0):
    _,host,page,_,_=ui
    host.runtime.publication_simulation=True
    generate(ui);page.set_stage(0)
    page.gap_min.setValue(gap);page.gap_max.setValue(gap)
    page.generate_button.click();settle(host)
    page.save_button.click();settle(host)
    return page


def test_explicit_connect_start_complete_without_real_browser(ui,monkeypatch):
    page=save_simulation(ui)
    monkeypatch.setattr('xhs_assistant.integrations.track_browser.TrackBrowserAdapter.bind',lambda *a:pytest.fail('real connection'))
    assert not page.start_button.isEnabled() and not page.runner.accounts
    page.runner.connect_button.click();poll(page)
    assert page.start_button.isEnabled() and len(page.runner.accounts)==2
    page.start_button.click();poll(page)
    assert page.plan['state']=='completed' and all(i['state']=='succeeded' for i in page.items)
    assert not page.runner.accounts and not page.start_button.isEnabled()


def test_waiting_owner_pause_context_guard_and_resume_requires_connection(ui):
    page=save_simulation(ui,1)
    page.runner.connect_button.click();poll(page);page.start_button.click()
    end=time.monotonic()+10
    while time.monotonic()<end:
        APP.processEvents();page.runner.poll()
        count=page.host.service.query("SELECT count(*) AS n FROM publication_records")[0]['n']
        if count==2:break
        time.sleep(.01)
    assert page.runner.running and not page.can_leave()
    assert page.host.service.query('SELECT * FROM publication_execution_owner')
    page.runner.pause();poll(page)
    assert page.plan['state']=='paused' and not page.start_button.isEnabled()
    assert not page.host.service.query('SELECT * FROM publication_execution_owner')
    assert all(w['next_due'] for w in page.plan['windows'])
    assert page.can_leave()


def test_execution_error_remains_visible_after_refresh(ui,monkeypatch):
    page=save_simulation(ui)
    page.runner.connect_button.click();poll(page)
    def fail(*args):raise ValueError('离线测试：窗口身份已变化')
    monkeypatch.setattr('xhs_assistant.publication_scheduler.PublicationScheduler.start',fail)
    page.start_button.click();poll(page)
    assert '窗口身份已变化' in page.status.text()
    assert not page.runner.accounts
