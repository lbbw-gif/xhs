"""Offline audit probes documenting host behavior, not platform acceptance."""
from datetime import datetime, timezone, timedelta

from test_image_processing import scene
from test_caopanshou_publication import ready
from xhs_assistant.publication_plans import PublicationPlans
from xhs_assistant.publication_scheduler import PublicationScheduler
from xhs_assistant.publication_simulation import SimulatedPublisher, plan_account
from xhs_assistant.publication import Publication
from xhs_assistant.publication_state import FillError
from xhs_assistant.publication_cooldown import remaining, persist
from threading import Event
import pytest


def test_single_note_persists_interval_and_separates_modes(scene):
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    plans = PublicationPlans(lib)
    plans.save_preferences(track, {1: 1}, 30, 30)
    account = plan_account(1)
    service = Publication(lib, clock=lambda: instant)
    attempt = service.prepare(track, keys[0], account)
    service.run(attempt, SimulatedPublisher(account), Event())
    restarted = Publication(lib, clock=lambda: instant)
    with pytest.raises(FillError, match='同窗发布间隔'):
        restarted.prepare(track, keys[1], account)
    assert lib.db.submit(lambda c: remaining(c, {**account, 'simulation': False}, instant)).result() == 0
    assert lib.db.submit(lambda c: remaining(c, {**account, 'profile_id': 'another'}, instant)).result() == 0
    assert lib.db.submit(lambda c: remaining(c, {**account, 'base_url': 'http://other'}, instant)).result() == 0
    restarted.clock = lambda: instant + timedelta(minutes=30)
    assert restarted.prepare(track, keys[1], account)


def test_receipt_before_settlement_is_durable_and_drawn_once(scene):
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    plans = PublicationPlans(lib)
    account = plan_account(1)
    pid = plans.save(plans.preview(track, keys[:1], {1: 1}, 25, 25), simulation=True)
    draws = []
    def draw(low, high):
        draws.append((low, high))
        return low
    scheduler = PublicationScheduler(lib, track, pid, {1: account},
        lambda attempt: SimulatedPublisher(account), clock=lambda: instant, draw=draw)
    scheduler.start(1)
    claimed = scheduler.next_item()
    Publication(lib, clock=lambda: instant).run(claimed['attempt'], SimulatedPublisher(account), Event())
    assert lib.db.submit(lambda c: remaining(c, account, instant)).result() == 1500
    # Simulate process loss before finish_attempt: recovery may not draw again.
    from xhs_assistant.publication_plans import _settle
    lib.db.submit(lambda c: _settle(c, pid)).result()
    assert plans.get(track, pid)['state'] == 'completed'
    assert draws == [(25, 25)]
    with pytest.raises(FillError, match='同窗发布间隔'):
        Publication(lib, clock=lambda: instant).prepare(track, keys[1], account)


def test_submit_intent_retains_interval_when_receipt_write_fails(scene, monkeypatch):
    keys = ready(scene)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    PublicationPlans(lib).save_preferences(track, {1: 1}, 10, 10)
    account = plan_account(1)
    service = Publication(lib, clock=lambda: instant)
    attempt = service.prepare(track, keys[0], account)
    original = lib.db.submit
    from concurrent.futures import Future
    def fail(fn, *args, **kwargs):
        if fn.__name__ == 'finish':
            result = Future()
            result.set_exception(OSError('receipt failure'))
            return result
        return original(fn, *args, **kwargs)
    monkeypatch.setattr(lib.db, 'submit', fail)
    with pytest.raises(OSError):
        service.run(attempt, SimulatedPublisher(account), Event())
    assert lib.db.submit(lambda c: remaining(c, account, instant)).result() == 600


def test_claim_rechecks_interval_before_adapter(scene):
    keys = ready(scene)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    PublicationPlans(lib).save_preferences(track, {1: 1}, 10, 10)
    account = plan_account(1)
    service = Publication(lib, clock=lambda: instant)
    attempt = service.prepare(track, keys[0], account)
    lib.db.submit(lambda c: persist(c, attempt['id'], account, instant)).result()
    adapter = SimulatedPublisher(account)
    with pytest.raises(FillError, match='同窗发布间隔'):
        service.run(attempt, adapter, Event())
    assert adapter.calls == 0
    assert lib.query('SELECT state FROM browser_fill_attempts WHERE id=?', (attempt['id'],))[0]['state'] == 'failed'


def test_bad_snapshot_cannot_end_already_claimed_attempt(scene):
    from copy import deepcopy
    keys = ready(scene)
    lib, track = scene[1], scene[4]
    account = plan_account(1)
    service = Publication(lib)
    attempt = service.prepare(track, keys[0], account)
    lib.db.submit(lambda c: c.execute("UPDATE browser_fill_attempts SET stage='连接窗口' WHERE id=?", (attempt['id'],))).result()
    wrong = deepcopy(attempt)
    wrong['snapshot']['copy']['title'] = 'stale caller snapshot'
    adapter = SimulatedPublisher(account)
    with pytest.raises(FillError, match='快照不一致'):
        service.run(wrong, adapter, Event())
    row = lib.query('SELECT state,stage FROM browser_fill_attempts WHERE id=?', (attempt['id'],))[0]
    assert row == {'state': 'running', 'stage': '连接窗口'}
    assert adapter.calls == 0


def test_fill_only_cleanup_warning_is_visible(scene):
    keys = ready(scene)
    lib, track = scene[1], scene[4]
    account = plan_account(1)
    class Adapter(SimulatedPublisher):
        def execute(self, *args, **kwargs):
            result = super().execute(*args, **kwargs)
            result.raw['cleanup_warnings'] = ['disconnect_failed']
            result.post_warning = True
            return result
    service = Publication(lib)
    attempt = service.prepare(track, keys[0], account)
    message = service.run(attempt, Adapter(account), Event(), fill_only=True)
    assert '仅填写验证完成，未发布' in message
    assert '浏览器连接或窗口收尾未完整完成，请查看日志。' in message
    assert not lib.query('SELECT * FROM publication_records')


def test_no_saved_single_note_interval_defaults_to_zero(scene):
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    service = Publication(lib)
    account = plan_account(1)
    attempt = service.prepare(track, keys[0], account)
    service.run(attempt, SimulatedPublisher(account), Event())
    assert service.prepare(track, keys[1], account)


def test_single_to_plan_wait_survives_runtime_restart(scene):
    from xhs_assistant.storage import Runtime
    from xhs_assistant.library import Library
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    account = plan_account(1)
    PublicationPlans(lib).save_preferences(track, {1: 1}, 15, 15)
    service = Publication(lib, clock=lambda: instant)
    service.run(service.prepare(track, keys[0], account), SimulatedPublisher(account), Event())
    root = lib.root
    scene[0].close()
    reopened = Runtime(root)
    try:
        lib = Library(reopened)
        plans = PublicationPlans(lib)
        # A new plan with zero gap cannot override an outstanding prior interval.
        pid = plans.save(plans.preview(track, keys[1:], {1: 1}, 0, 0), simulation=True)
        scheduler = PublicationScheduler(lib, track, pid, {1: account},
            lambda attempt: SimulatedPublisher(account), clock=lambda: instant)
        scheduler.start(1)
        assert scheduler.next_item() == {'kind': 'wait', 'seconds': 900}
        assert plans.get(track, pid)['items'][0]['state'] == 'queued'
    finally:
        reopened.close()


def test_fill_only_does_not_start_new_interval(scene):
    keys = ready(scene)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    PublicationPlans(lib).save_preferences(track, {1: 1}, 30, 30)
    account = plan_account(1)
    service = Publication(lib, clock=lambda: instant)
    service.run(service.prepare(track, keys[0], account), SimulatedPublisher(account), Event(), fill_only=True)
    assert lib.db.submit(lambda c: remaining(c, account, instant)).result() == 0
    assert service.prepare(track, keys[0], account)


@pytest.mark.parametrize('first_scenario,expected', [('normal', [False, True]), ('upload_failed', [False, False])])
def test_window_completion_only_for_last_item_after_prior_success(scene, first_scenario, expected):
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    plans = PublicationPlans(lib)
    account = plan_account(1)
    settings = []
    class Adapter(SimulatedPublisher):
        def set_window_completion(self, enabled):
            settings.append(enabled)
        def execute(self, *args, **kwargs):
            self.scenario = first_scenario if self.calls == 0 else 'normal'
            return super().execute(*args, **kwargs)
    pid = plans.save(plans.preview(track, keys, {1: 2}, 0, 0), simulation=True)
    scheduler = PublicationScheduler(lib, track, pid, {1: account}, lambda attempt: Adapter(account))
    scheduler.start(1)
    scheduler.run()
    assert settings == expected


def test_new_plan_inherits_previous_window_interval(scene):
    """A fresh plan waits for the durable interval from the completed plan."""
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    plans = PublicationPlans(lib)
    account = plan_account(1)
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    first = plans.save(plans.preview(track, keys[:1], {1: 1}, 60, 60), simulation=True)
    scheduler = PublicationScheduler(lib, track, first, {1: account},
        lambda attempt: SimulatedPublisher(account), clock=lambda: instant)
    scheduler.start(1)
    scheduler.run()
    completed = plans.get(track, first)
    assert completed['state'] == 'completed'
    assert datetime.fromisoformat(completed['windows'][0]['next_due']) == instant + timedelta(minutes=60)
    second = plans.save(plans.preview(track, keys[1:], {1: 1}, 60, 60), simulation=True)
    scheduler2 = PublicationScheduler(lib, track, second, {1: account},
        lambda attempt: SimulatedPublisher(account), clock=lambda: instant)
    scheduler2.start(1)
    assert scheduler2.next_item() == {'kind': 'wait', 'seconds': 3600}
    scheduler2.clock = lambda: instant + timedelta(minutes=60)
    assert scheduler2.next_item()['kind'] == 'attempt'
