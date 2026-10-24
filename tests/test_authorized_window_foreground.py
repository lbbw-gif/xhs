"""Offline validation of the narrowly scoped, separately approved live entry."""
from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from scripts.run_authorized_window_foreground import ForegroundOnlyCDP, run_acceptance
from test_authorized_window_layout import Wire


class ForegroundWire(Wire):
    def recv(self):
        if self.request['method'] == 'SystemInfo.getProcessInfo':
            return json.dumps(dict(id=self.request['id'], result=dict(processInfo=[
                dict(type='browser', id=self.sequence + 1000)])))
        return super().recv()


class Desktop:
    def __init__(self, wires): self.wires = wires; self.active = None; self.touched = []
    def windows(self, pid): return [pid - 1000]
    def valid(self, handle, pid): return handle + 1000 == pid and handle in self.wires
    def visible(self, handle): return self.wires[handle].state != 'minimized'
    def foreground(self, handle): return self.active == handle
    def show(self, handle):
        self.touched.append(handle); self.wires[handle].state = 'normal'
    def bring(self, handle): self.active = handle


def setup():
    wires = {3: ForegroundWire(3, 'normal'), 4: ForegroundWire(4, 'minimized')}
    api = Mock(); api.lookup.side_effect = lambda n: f'id-{n}'
    api.open.side_effect = lambda profile, args: dict(success=True, data=dict(http='127.0.0.1:' + profile[-1]))
    saved = {}; desktop = Desktop(wires)
    def save(name, value): saved[name] = deepcopy(value)
    kwargs = dict(api=api, connect=lambda address: ForegroundOnlyCDP(wires[int(address[-1])]),
                  save=save, observe=Mock(), desktop=desktop)
    return wires, api, saved, desktop, kwargs


@pytest.mark.parametrize('approved,sequences', [(False, (3, 4)), (True, (1, 4)),
    (True, (3, 5)), (True, (3, 3)), (True, (3, 4, 5)), (True, (3., 4))])
def test_no_scope_no_effects(approved, sequences):
    dependency = Mock(side_effect=AssertionError)
    with pytest.raises(ValueError):
        run_acceptance(approved=approved, sequences=sequences, api=dependency,
            connect=dependency, save=dependency, observe=dependency)
    assert not dependency.mock_calls


def test_minimize_foreground_readback_restore_and_release():
    wires, api, saved, desktop, kwargs = setup()
    report = run_acceptance(approved=True, sequences=(3, 4), **kwargs)
    assert report['passed'] and desktop.touched == [3, 4]
    assert kwargs['observe'].call_count == 2
    assert [c.args for c in api.open.call_args_list] == [('id-3', []), ('id-4', [])]
    for w in wires.values():
        assert w.closed and w.bounds() == w.original
        assert {c['method'] for c in w.commands} <= {'Target.getTargets',
            'Browser.getWindowForTarget', 'Browser.setWindowBounds', 'SystemInfo.getProcessInfo'}
    assert 'private title' not in json.dumps(saved) and 'private URL' not in json.dumps(saved)
    assert not report['page_content_read'] and not report['filled'] and not report['published']


def test_foreground_failure_still_restores_both_and_releases():
    wires, api, saved, desktop, kwargs = setup()
    desktop.show = Mock(side_effect=RuntimeError('native failure'))
    report = run_acceptance(approved=True, sequences=(3, 4), **kwargs)
    assert not report['passed'] and report['error_type'] == 'WindowForegroundError'
    assert all(w.closed and w.bounds() == w.original for w in wires.values())
    kwargs['observe'].assert_not_called()


@pytest.mark.parametrize('method,params', [
    ('Target.createTarget', dict(url='chrome://version/', background=True, newWindow=False)),
    ('Target.activateTarget', dict(targetId='primary-3')),
    ('Target.closeTarget', dict(targetId='primary-3')),
    ('Runtime.evaluate', dict(expression='document.title')),
    ('Page.captureScreenshot', {}), ('Browser.close', {}),
    ('SystemInfo.getProcessInfo', dict(extra=True)),
])
def test_page_actions_and_extended_process_query_rejected_before_wire(method, params):
    wire = ForegroundWire(3); cdp = ForegroundOnlyCDP(wire)
    with pytest.raises(ValueError): cdp.call(method, params)
    assert wire.commands == []
