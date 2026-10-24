"""Start is the only explicit action; checks cannot partially dispatch a plan."""
from threading import Event
import time

import pytest
from PySide6.QtWidgets import QMessageBox
from tests.test_plan_execution_ui import poll, save_simulation
from tests.test_publication_plans_ui import ui, generate, settle
from tests.test_production_ui import APP
from test_image_processing import scene


def saved_real(ui):
    _,host,page,_,_=ui
    generate(ui);page.gap_min.setValue(0);page.gap_max.setValue(0)
    page.generate_button.click();settle(host)
    page.save_button.click();settle(host)
    return page


def account(seq):
    return dict(sequence=seq,profile_id=f'offline-{seq}',identity_mode='window',
                base_url='http://127.0.0.1:54345')


def install_core(monkeypatch,jobs):
    def execute(job,stop,notify,identity,**kwargs):
        jobs.append(job);notify('submit_intent');notify('success_page')
        return dict(status='success',attempted=True,success_page=True)
    monkeypatch.setattr('xhs_assistant.caopanshou_core.entry.execute',execute)


def wait_for(predicate):
    end=time.monotonic()+10
    while not predicate() and time.monotonic()<end:
        APP.processEvents();time.sleep(.01)
    assert predicate()


def test_cancel_confirmation_makes_no_window_queries(ui,monkeypatch):
    page=saved_real(ui);calls=[]
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',lambda seq:calls.append(seq))
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
    page.start_button.click();APP.processEvents()
    assert not calls and not page.runner.running and not page.runner.accounts
    assert page.plan['state']=='ready' and not page.host.service.query('SELECT * FROM publication_records')


def test_one_failed_window_blocks_entire_batch_and_retry_rechecks_every_window(ui,monkeypatch):
    page=saved_real(ui);calls=[];jobs=[];failed=[True]
    def bind(seq):
        calls.append(seq)
        if seq==2 and failed[0]:raise ValueError('offline missing window')
        return account(seq)
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',bind)
    install_core(monkeypatch,jobs)
    page.start_button.click();poll(page)
    assert calls==[1,2] and not jobs and not page.runner.accounts
    assert page.plan['state']=='ready' and page.start_button.isEnabled()
    assert '未全部通过' in page.status.text() and '2 号：连接失败' in page.status.text()
    assert not page.host.service.query('SELECT * FROM publication_execution_owner')
    assert not page.host.service.query('SELECT * FROM publication_records')
    failed[0]=False
    page.start_button.click();poll(page)
    assert calls==[1,2,1,2] and len(jobs)==4 and page.plan['state']=='completed'


def test_slow_check_disables_repeated_start_and_dispatches_only_after_all_checks(ui,monkeypatch):
    page=saved_real(ui);entered=Event();release=Event();calls=[];jobs=[];questions=[]
    def bind(seq):
        calls.append(seq)
        if seq==1:
            entered.set()
            if not release.wait(10):raise AssertionError('offline check not released')
        return account(seq)
    def confirm(*args,**kwargs):questions.append(True);return QMessageBox.Yes
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',bind)
    monkeypatch.setattr(QMessageBox,'question',confirm)
    install_core(monkeypatch,jobs)
    try:
        page.start_button.click();wait_for(entered.is_set)
        assert page.runner.running and not page.start_button.isEnabled()
        assert page.start_button.text()=='正在核对窗口…'
        assert not page.can_leave() and not jobs and not page.runner.scheduler
        page.start_button.click();page.runner.start()
        assert len(questions)==1 and calls==[1] and not jobs
    finally:release.set();poll(page)
    assert calls==[1,2] and len(questions)==1 and len(jobs)==4
    assert page.plan['state']=='completed'


def test_changed_plan_during_check_cannot_auto_execute(ui,monkeypatch):
    page=saved_real(ui);entered=Event();release=Event();jobs=[]
    def bind(seq):
        entered.set()
        if not release.wait(10):raise AssertionError('offline check not released')
        return account(seq)
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',bind)
    install_core(monkeypatch,jobs)
    try:
        page.start_button.click();wait_for(entered.is_set)
        page.plan['revision']+=1
    finally:release.set();poll(page)
    assert not jobs and not page.runner.accounts and '计划已变化' in page.status.text()
    assert not page.host.service.query('SELECT * FROM publication_records')


@pytest.mark.parametrize('simulation',[False,True])
def test_simulation_mode_mismatch_blocks_before_any_query(ui,monkeypatch,simulation):
    page=save_simulation(ui) if simulation else saved_real(ui)
    page.host.runtime.publication_simulation=not simulation
    calls=[]
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',lambda seq:calls.append(seq))
    monkeypatch.setattr('xhs_assistant.publication_simulation.plan_account',lambda seq:calls.append(seq))
    page.start_button.click();APP.processEvents()
    assert not calls and not page.runner.running and not page.runner.accounts


def test_duplicate_environment_cannot_dispatch(ui,monkeypatch):
    page=saved_real(ui);jobs=[]
    monkeypatch.setattr('xhs_assistant.caopanshou_publication.bind_window',
                        lambda seq:dict(account(seq),profile_id='duplicate-offline-environment'))
    install_core(monkeypatch,jobs)
    page.start_button.click();poll(page)
    assert not jobs and not page.runner.accounts and '环境重复' in page.status.text()
    assert not page.host.service.query('SELECT * FROM publication_records')


def test_resume_rechecks_windows_without_separate_connection(ui,monkeypatch):
    page=save_simulation(ui,1);calls=[]
    from xhs_assistant.publication_simulation import plan_account
    def bind(seq):calls.append(seq);return plan_account(seq)
    monkeypatch.setattr('xhs_assistant.publication_simulation.plan_account',bind)
    page.start_button.click()
    def two_records():
        page.runner.poll()
        return len(page.host.service.query('SELECT * FROM publication_records'))==2
    wait_for(two_records)
    page.runner.pause();poll(page)
    assert page.plan['state']=='paused' and not page.runner.accounts
    assert page.start_button.isEnabled() and page.start_button.text()=='继续计划'
    calls.clear();page.start_button.click()
    def executing():
        page.runner.poll()
        return page.runner.mode=='execute'
    wait_for(executing)
    page.runner.pause();poll(page)
    assert calls==[1,2] and not page.runner.accounts


def test_only_windows_with_remaining_items_are_checked(ui,monkeypatch):
    _,host,page,_,_=ui
    host.runtime.publication_simulation=True
    generate(ui,{1:1,2:2});page.gap_min.setValue(0);page.gap_max.setValue(0)
    page.generate_button.click();settle(host);page.save_button.click();settle(host)
    first=next(i for i,item in enumerate(page.items) if item['sequence']==1)
    page.detail_table.setCurrentCell(first,0);page.simulate_button.click();settle(host)
    assert page.runner.needed()=={2}
    calls=[]
    from xhs_assistant.publication_simulation import plan_account
    def bind(seq):calls.append(seq);return plan_account(seq)
    monkeypatch.setattr('xhs_assistant.publication_simulation.plan_account',bind)
    page.start_button.click();poll(page)
    assert calls==[2] and page.plan['state']=='completed'
