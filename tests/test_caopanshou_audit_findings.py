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


def test_manual_single_notes_ignore_saved_plan_interval(scene):
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    plans = PublicationPlans(lib)
    plans.save_preferences(track, {1: 1}, 30, 30)
    account = plan_account(1)
    service = Publication(lib, clock=lambda: instant, draw=lambda *a: pytest.fail('single note must not draw a batch gap'))
    attempt = service.prepare(track, keys[0], account)
    service.run(attempt, SimulatedPublisher(account), Event())
    restarted = Publication(lib, clock=lambda: instant)
    assert restarted.prepare(track, keys[1], account)
    assert not lib.query("SELECT * FROM app_meta WHERE key LIKE 'publication_cooldown:%' OR key LIKE 'publication_attempt_gap:%'")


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
    assert lib.db.submit(lambda c: remaining(c, pid, 1, instant)).result() == 1500
    # Simulate process loss before finish_attempt: recovery may not draw again.
    from xhs_assistant.publication_plans import _settle
    lib.db.submit(lambda c: _settle(c, pid)).result()
    assert plans.get(track, pid)['state'] == 'completed'
    assert draws == [(25, 25)]
    assert Publication(lib, clock=lambda: instant).prepare(track, keys[1], account)


def test_submit_intent_retains_interval_when_receipt_write_fails(scene, monkeypatch):
    keys = ready(scene)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    plans = PublicationPlans(lib)
    account = plan_account(1)
    pid = plans.save(plans.preview(track, keys, {1: 1}, 10, 10), simulation=True)
    scheduler = PublicationScheduler(lib, track, pid, {1: account}, clock=lambda: instant)
    scheduler.start(1)
    service = Publication(lib, clock=lambda: instant)
    attempt = scheduler.next_item()['attempt']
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
    assert lib.db.submit(lambda c: remaining(c, pid, 1, instant)).result() == 600


def test_claim_rechecks_interval_before_adapter(scene):
    keys = ready(scene)
    lib, track = scene[1], scene[4]
    instant = datetime(2026, 10, 14, tzinfo=timezone.utc)
    plans = PublicationPlans(lib)
    account = plan_account(1)
    pid = plans.save(plans.preview(track, keys, {1: 1}, 10, 10), simulation=True)
    scheduler = PublicationScheduler(lib, track, pid, {1: account}, clock=lambda: instant)
    scheduler.start(1)
    service = Publication(lib, clock=lambda: instant)
    attempt = scheduler.next_item()['attempt']
    lib.db.submit(lambda c: persist(c, attempt['id'], instant)).result()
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


def test_single_note_does_not_delay_new_plan_after_restart(scene):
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
        # Starting a batch is independent of previous manual single notes.
        pid = plans.save(plans.preview(track, keys[1:], {1: 1}, 0, 0), simulation=True)
        scheduler = PublicationScheduler(lib, track, pid, {1: account},
            lambda attempt: SimulatedPublisher(account), clock=lambda: instant)
        scheduler.start(1)
        assert scheduler.next_item()['kind'] == 'attempt'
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
    assert not lib.query("SELECT * FROM app_meta WHERE key LIKE 'publication_attempt_gap:%'")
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


def test_new_plan_first_note_ignores_completed_plan_and_legacy_global_interval(scene):
    """A manually started batch must not inherit any previous batch's interval."""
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
    # Seed the exact global key used by 0.9.2 to exercise upgrades without clearing user data.
    import hashlib, json
    identity = [account['base_url'], account['profile_id'], bool(account.get('simulation'))]
    legacy_key = 'publication_cooldown:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    legacy_value = json.dumps({'gap': 60, 'due': (instant + timedelta(minutes=60)).isoformat()})
    lib.db.submit(lambda c: c.execute('INSERT INTO app_meta VALUES (?,?)', (legacy_key, legacy_value))).result()
    second = plans.save(plans.preview(track, keys[1:], {1: 1}, 60, 60), simulation=True)
    scheduler2 = PublicationScheduler(lib, track, second, {1: account},
        lambda attempt: SimulatedPublisher(account), clock=lambda: instant)
    scheduler2.start(1)
    claimed = scheduler2.next_item()
    assert claimed['kind'] == 'attempt'
    # The prepare and dispatch gates must both ignore the previous/global delay.
    adapter = SimulatedPublisher(account)
    Publication(lib, clock=lambda: instant).run(claimed['attempt'], adapter, Event())
    assert adapter.calls == 1
    assert lib.query('SELECT value FROM app_meta WHERE key=?', (legacy_key,))[0]['value'] == legacy_value


def test_same_batch_interval_is_per_window_and_starts_at_execution_end(scene):
    keys = ready(scene, 3)
    lib, track = scene[1], scene[4]
    plans = PublicationPlans(lib)
    instant = datetime(2026, 10, 18, tzinfo=timezone.utc)
    current = [instant]
    accounts = {1: plan_account(1), 2: plan_account(2)}
    pid = plans.save(plans.preview(track, keys, {1: 2, 2: 1}, 10, 10), simulation=True)
    scheduler = PublicationScheduler(lib, track, pid, accounts, clock=lambda: current[0])
    scheduler.start(1)
    first = scheduler.next_item()
    class SlowAdapter(SimulatedPublisher):
        def execute(self, *args, **kwargs):
            result = super().execute(*args, **kwargs)
            current[0] += timedelta(minutes=2)
            return result
    Publication(lib, clock=lambda: current[0]).run(first['attempt'], SlowAdapter(accounts[1]), Event())
    scheduler.finish_attempt(first['item'])
    second = scheduler.next_item()
    assert second['kind'] == 'attempt' and second['item']['sequence'] == 2
    Publication(lib, clock=lambda: current[0]).run(second['attempt'], SimulatedPublisher(accounts[2]), Event())
    scheduler.finish_attempt(second['item'])
    assert scheduler.next_item() == {'kind': 'wait', 'seconds': 600}
    current[0] += timedelta(minutes=10)
    assert scheduler.next_item()['item']['sequence'] == 1


def test_same_batch_wait_survives_restart_but_released_items_cannot_be_claimed(scene):
    from xhs_assistant.storage import Runtime
    from xhs_assistant.library import Library
    keys = ready(scene, 2)
    lib, track = scene[1], scene[4]
    plans = PublicationPlans(lib)
    instant = datetime(2026, 10, 18, tzinfo=timezone.utc)
    account = plan_account(1)
    pid = plans.save(plans.preview(track, keys, {1: 2}, 25, 25), simulation=True)
    scheduler = PublicationScheduler(lib, track, pid, {1: account}, clock=lambda: instant)
    scheduler.start(1)
    claimed = scheduler.next_item()
    Publication(lib, clock=lambda: instant).run(claimed['attempt'], SimulatedPublisher(account), Event())
    scheduler.finish_attempt(claimed['item'])
    scheduler.pause()
    scene[0].close()
    reopened = Runtime(lib.root)
    try:
        restored = Library(reopened)
        plan = PublicationPlans(restored).get(track, pid)
        assert not restored.query('SELECT * FROM publication_reservations')
        resumed = PublicationScheduler(restored, track, pid, {1: account}, clock=lambda: instant + timedelta(minutes=5))
        resumed.start(plan['revision'])
        assert resumed.next_item() == {'kind': 'wait', 'seconds': 1200}
        resumed.clock = lambda: instant + timedelta(minutes=25)
        assert resumed.next_item()['kind'] == 'skip'
        assert len(restored.query('SELECT id FROM browser_fill_attempts')) == 1
    finally:
        reopened.close()
