"""Window identity and visibility gates; owned Chrome never uses real profiles."""
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from xhs_assistant.caopanshou_core.foreground import (
    ForegroundController, NativeWindows, WindowForegroundError,
)
from test_caopanshou_pipeline import job, setup_core


class Desktop:
    def __init__(self):
        self.handles = [11]
        self.shown = False
        self.active = False
        self.alive = True
        self.allow_focus = True
        self.events = []

    def windows(self, pid):
        assert pid == 123
        return self.handles

    def valid(self, hwnd, pid):
        assert pid == 123
        return self.alive

    def visible(self, hwnd): return self.shown
    def foreground(self, hwnd): return self.active
    def rect(self, hwnd): return (0, 0, 800, 600) if hwnd == 11 else (900, 0, 1700, 600)

    def show(self, hwnd):
        self.events.append(('show', hwnd))
        self.shown = True

    def bring(self, hwnd):
        self.events.append(('bring', hwnd))
        self.active = self.allow_focus


def page():
    return NS(browser=NS(process_id=123), _run_cdp=Mock(return_value={
        'bounds': dict(left=0, top=0, width=800, height=600)}))


def test_minimized_restored_and_foreground_verified():
    desktop = Desktop()
    ForegroundController(desktop, sleep=Mock())(page())
    assert desktop.events == [('show', 11), ('bring', 11)]
    assert desktop.visible(11) and desktop.foreground(11)


def test_already_foreground_does_not_move_resize_or_toggle_state():
    desktop = Desktop(); desktop.shown = desktop.active = True
    ForegroundController(desktop)(page())
    assert desktop.events == []


@pytest.mark.parametrize('handles', [[], [11, 12, 13]])
def test_missing_or_ambiguous_window_stops_before_show(handles):
    desktop = Desktop(); desktop.handles = handles
    desktop.rect = lambda _: (0, 0, 800, 600)
    with pytest.raises(WindowForegroundError): ForegroundController(desktop)(page())
    assert desktop.events == []


def test_multiple_native_windows_use_target_bounds_without_reading_title():
    desktop = Desktop(); desktop.handles = [12, 11]
    target = page()
    ForegroundController(desktop)(target)
    target._run_cdp.assert_called_once_with('Browser.getWindowForTarget')
    assert desktop.events == [('show', 11), ('bring', 11)]


@pytest.mark.parametrize('pid', [None, 0, -1, True, '123'])
def test_invalid_process_cannot_activate_an_arbitrary_window(pid):
    desktop = Desktop(); target = page(); target.browser.process_id = pid
    with pytest.raises(WindowForegroundError): ForegroundController(desktop)(target)
    assert desktop.events == []


def test_stale_window_stops_before_mutation():
    desktop = Desktop(); desktop.alive = False
    with pytest.raises(WindowForegroundError): ForegroundController(desktop)(page())
    assert desktop.events == []


def test_foreground_refusal_is_failure_not_background_fallback():
    desktop = Desktop(); desktop.allow_focus = False; sleep = Mock()
    with pytest.raises(WindowForegroundError): ForegroundController(desktop, sleep=sleep)(page())
    assert sleep.call_count == 10


def test_native_thread_attachment_always_detached():
    native = NativeWindows.__new__(NativeWindows)
    native.api = NS(GetCurrentThreadId=lambda: 1)
    native.gui = NS(BringWindowToTop=Mock(side_effect=RuntimeError),
        SetForegroundWindow=Mock(side_effect=RuntimeError), GetForegroundWindow=lambda: 99)
    native.foreground = lambda _: False
    attach = Mock()
    native.process = NS(GetWindowThreadProcessId=lambda hwnd: (2 if hwnd == 11 else 3, 123),
                        AttachThreadInput=attach)
    native.bring(11)
    assert [c.args for c in attach.call_args_list] == [(1, 2, True), (1, 3, True),
                                                     (1, 3, False), (1, 2, False)]


def test_native_partial_attachment_failure_releases_prior_thread():
    native = NativeWindows.__new__(NativeWindows)
    native.api = NS(GetCurrentThreadId=lambda: 1)
    native.gui = NS(BringWindowToTop=Mock(), SetForegroundWindow=Mock(), GetForegroundWindow=lambda: 99)
    native.foreground = lambda _: False
    attach = Mock(side_effect=[None, RuntimeError('attach refused'), None])
    native.process = NS(GetWindowThreadProcessId=lambda hwnd: (2 if hwnd == 11 else 3, 123),
                        AttachThreadInput=attach)
    with pytest.raises(RuntimeError): native.bring(11)
    assert attach.call_args_list[-1].args == (1, 2, False)


@pytest.mark.parametrize('minimized,visible,expected', [(True, True, [9]), (False, True, []),
                                                      (False, False, [5])])
def test_show_preserves_geometry_and_maximized_state(minimized, visible, expected):
    native = NativeWindows.__new__(NativeWindows)
    show = Mock()
    native.gui = NS(IsIconic=lambda _: minimized, IsWindowVisible=lambda _: visible, ShowWindow=show)
    native.con = NS(SW_RESTORE=9, SW_SHOW=5)
    native.show(11)
    assert [c.args[1] for c in show.call_args_list] == expected


def test_acquire_failure_prevents_all_page_actions():
    core, target, _ = setup_core()
    core.lifecycle.foreground = Mock(side_effect=WindowForegroundError('synthetic'))
    result = core.run(job(), Event(), lambda _: None, 'foreground-failed', fill_only=True)
    assert result['error_type'] == 'window_error' and not result['attempted']
    assert '前台' in result['error']
    assert [c[0] for c in target.calls] == ['connect', 'activate']


def test_keep_geometry_still_checks_foreground_before_navigation():
    core, target, _ = setup_core(); core.lifecycle.arrange_window = False
    target.url = 'about:blank'
    core.lifecycle.foreground = lambda _: target.calls.append(('foreground',))
    result = core.run(job(), Event(), lambda _: None, 'foreground-keep', fill_only=True)
    assert result['filled']
    kinds = [c[0] for c in target.calls]
    assert kinds.index('foreground') < kinds.index('navigate')
    assert kinds.count('foreground') >= 7
    assert not {'size', 'location', 'new_tab'} & set(kinds)


def test_foreground_lost_after_prepare_stops_before_upload():
    core, target, _ = setup_core(); counter = []
    def ensure(_):
        counter.append(1)
        if len(counter) == 4: raise WindowForegroundError('blocked')
    core.lifecycle.foreground = ensure
    result = core.run(job(), Event(), lambda _: None, 'foreground-lost', fill_only=True)
    assert result['error_type'] == 'window_error'
    assert not any(c[0] == 'upload_files' for c in target.calls)


def test_reused_core_never_focuses_previous_page_before_new_identity_lookup():
    core, target, _ = setup_core()
    core.lifecycle.foreground = Mock()
    assert core.run(job(), Event(), lambda _: None, 'first', fill_only=True)['filled']
    core.lifecycle.foreground.reset_mock()
    core.lifecycle.lookup = lambda _: 'changed'
    result = core.run(job(), Event(), lambda _: None, 'second', fill_only=True)
    assert result['status'] == 'failed'
    core.lifecycle.foreground.assert_not_called()


def test_owned_headed_chrome_restores_and_switches_between_native_windows(offline_test_boundary, tmp_path):
    """Only this test's fresh offline Chrome and local HTML are touched."""
    from urllib.parse import quote
    with offline_test_boundary.owned_drission(tmp_path, headed=True) as first:
        first.get('data:text/html,' + quote('<title>Owned foreground test</title><input>'))
        first.set.window.size(850, 650); first.set.window.location(20, 20)
        second = first.new_tab('about:blank', new_window=True)
        second.set.window.size(850, 650); second.set.window.location(950, 20)
        controller = ForegroundController()
        controller(first)
        desktop = controller.backend
        hwnd = [h for h in desktop.windows(first.browser.process_id) if desktop.foreground(h)]
        assert len(hwnd) == 1
        first_handle = hwnd[0]
        before = desktop.rect(first_handle)
        first.set.window.mini()
        controller(second)
        assert not desktop.visible(first_handle)
        controller(first)
        assert desktop.visible(first_handle) and desktop.foreground(first_handle)
        assert desktop.rect(first_handle) == before
        first.ele('tag:input').input('local only')
        assert first.ele('tag:input').value == 'local only'
        second.close()
