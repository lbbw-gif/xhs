"""Offline process/state/GUI tests; these tests cannot start a real Codex process."""
import json
import os
from pathlib import Path
import socket
import sys
import time

from PIL import Image
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from controller import Controller, command, read, sha, write
from demo import Demo

SESSION = '11111111-1111-4111-8111-111111111111'


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('XHS_OFFLINE_SERVICES', '1')
    def deny(*args, **kwargs):
        raise RuntimeError('offline test forbids network')
    monkeypatch.setattr(socket.socket, 'connect', deny)
    monkeypatch.setattr(socket, 'getaddrinfo', deny)


@pytest.fixture
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def package(tmp_path):
    root = tmp_path / 'package'
    (root / 'input').mkdir(parents=True)
    images = []
    for index, role in enumerate(('product-1', 'product-2', 'target-1')):
        path = root / 'input' / (role + '.png')
        Image.new('RGB', (30, 40), (index * 60, 50, 100)).save(path)
        images.append(dict(role=role, path=path.relative_to(root).as_posix(), sha256=sha(path), source=str(path)))
    write(root / 'sample.json', dict(batch_id='offline-sample', source_slot_id='slot-1',
          product=dict(name='模拟商品', features='', specs=''),
          original=dict(title='原始标题', body='原始正文', topics='#耳扣'), images=images))
    write(root / 'settings.json', dict(codex='never-launch-real-codex', model='fake', effort='low', copy_timeout=4, image_timeout=4))
    return root


def fake_factory(home, mode='normal', calls=None):
    def create(args, directory, payload, session):
        if calls is not None:
            calls.append(args)
        return [sys.executable, str(Path(__file__).with_name('fake_codex.py')), str(directory), mode, str(home), session or SESSION]
    return create


def wait(application, predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        application.processEvents()
        QTest.qWait(15)
    assert predicate()


def test_button_three_rounds_restore_and_exact_session(application, package, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    calls = []
    factory = fake_factory(tmp_path, calls=calls)
    window = Demo(package, factory)
    window.show()
    QTest.mouseClick(window.generate, Qt.LeftButton)
    wait(application, lambda: window.controller.process is None)
    assert window.controller.state['status'] == 'copy_done'
    assert read(package / 'rounds/01-copy/request.json')['feedback'] == ''
    assert not window.image.isEnabled()
    assert not (tmp_path / '.codex/generated_images').exists()
    window.feedback.setText('正文末尾写日常搭配参考。')
    QTest.mouseClick(window.rewrite, Qt.LeftButton)
    wait(application, lambda: window.controller.process is None)
    assert window.controller.state['status'] == 'rewrite_done'
    assert '--ephemeral' not in calls[0] and 'resume' in calls[1] and SESSION in calls[1]
    assert '--last' not in calls[1]
    window.close()
    restored = Demo(package, factory)
    restored.show()
    assert restored.controller.process is None and len(calls) == 2
    restored.candidate['body'].setPlainText('用户修改后的定稿正文。')
    QTest.mouseClick(restored.image, Qt.LeftButton)
    wait(application, lambda: restored.controller.process is None)
    state = restored.controller.state
    assert state['status'] == 'complete', state.get('error')
    assert state['confirmed_copy']['body'] == '用户修改后的定稿正文。'
    assert len(calls) == 3 and all(r['session_id'] == SESSION for r in state['rounds'])
    assert state['image']['sha256'] == sha(state['image']['path'])
    assert all('--image' in args for args in calls)
    assert calls[0][calls[0].index('image_generation') - 1] == '--disable'
    assert calls[2][calls[2].index('image_generation') - 1] == '--enable'
    assert all(not button.isEnabled() for button in (restored.generate, restored.rewrite, restored.image))
    with pytest.raises(ValueError):
        restored.controller.start('copy')
    restored.close()


@pytest.mark.parametrize('mode,expected', [('exit', 'failed'), ('wrong_identity', 'failed'), ('hang', 'timeout')])
def test_failures_terminal_no_retry(application, package, tmp_path, mode, expected):
    calls = []
    controller = Controller(package, command_override=fake_factory(tmp_path, mode, calls))
    if mode == 'hang':
        controller.settings['copy_timeout'] = 0.1
    controller.start('copy')
    wait(application, lambda: controller.process is None)
    assert controller.state['status'] == expected
    assert len(calls) == 1 and len(controller.state['rounds']) == 1
    with pytest.raises(ValueError):
        controller.start('copy')
    assert len(calls) == 1


def test_stop_kills_only_test_process(application, package, tmp_path):
    window = Demo(package, fake_factory(tmp_path, 'hang'))
    window.show()
    controller = window.controller
    QTest.mouseClick(window.generate, Qt.LeftButton)
    wait(application, lambda: controller.process is not None and controller.process.processId() > 0)
    QTest.mouseClick(window.stop_button, Qt.LeftButton)
    wait(application, lambda: controller.process is None)
    assert controller.state['status'] == 'stopped'
    assert not (package / 'rounds/01-copy/result.json').exists()
    window.close()


def test_missing_executable_terminal(application, package):
    controller = Controller(package, command_override=lambda *args: ['Z:/nonexistent-demo-only/codex.exe'])
    controller.start('copy')
    wait(application, lambda: controller.process is None)
    assert controller.state['status'] == 'failed_to_start'


def test_offline_and_changed_input_block_before_launch(application, package):
    controller = Controller(package)
    with pytest.raises(ValueError, match='离线'):
        controller.start('copy')
    calls = []
    controller.override = fake_factory(package, calls=calls)
    (package / 'input/product-1.png').write_bytes(b'changed')
    with pytest.raises(ValueError, match='素材已变化'):
        controller.start('copy')
    assert not calls and not controller.state['rounds']


def test_existing_running_state_restores_as_interrupted(application, package):
    controller = Controller(package)
    controller.state.update(status='running', session_id=SESSION, rounds=[dict(stage='copy')])
    controller.save()
    restored = Controller(package)
    assert restored.process is None and restored.state['status'] == 'interrupted'
    assert restored.state['session_id'] == SESSION


def test_second_window_rejected_and_no_auto_start(application, package, tmp_path):
    window = Demo(package, fake_factory(tmp_path))
    with pytest.raises(ValueError, match='已有一个'):
        Demo(package, fake_factory(tmp_path))
    assert window.controller.process is None
    assert not (package / 'ui-actions.jsonl').exists()
    window.close()
