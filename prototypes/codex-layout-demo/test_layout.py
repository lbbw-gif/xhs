"""Synthetic assets only. GUI interaction checks cannot access AI or launch subprocesses."""
import json
import os
from pathlib import Path
import socket
import subprocess
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image
import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from layout import Layout
from copy import deepcopy


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv('XHS_OFFLINE_SERVICES', '1')
    def denied(*args, **kwargs):
        raise AssertionError('Layout prototype must not connect or launch a process')
    monkeypatch.setattr(socket.socket, 'connect', denied)
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    monkeypatch.setattr(subprocess, 'Popen', denied)


@pytest.fixture
def app():
    instance = QApplication.instance() or QApplication([])
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    instance.setFont(QFont('Microsoft YaHei', 10))
    return instance


@pytest.fixture
def data(tmp_path):
    assets = tmp_path / 'assets'
    assets.mkdir()
    images = {}
    for i, role in enumerate(('target-1', 'product-1', 'product-2', 'candidate')):
        image = assets / (role + '.png')
        Image.new('RGB', (80, 100), (i*60, 120, 160)).save(image)
        images[role] = image.relative_to(tmp_path).as_posix()
    catalog = dict(product=dict(name='离线商品', features='', specs=''),
                   original=dict(title='原标题', body='原正文', topics='#原话题'),
                   candidate=dict(title='候选标题', body='候选正文', topics='#新话题'), images=images)
    (tmp_path / 'catalog.json').write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
    return tmp_path


def done(app, window):
    deadline = time.monotonic() + 3
    while window.active and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(10)
    assert window.active is None


def make(app, data):
    window = Layout(data, duration=80)
    window.show()
    app.processEvents()
    return window


def test_complete_flow_and_edit_candidate_before_image(app, data):
    w = make(app, data)
    assert w.note['candidate'] is None
    QTest.mouseClick(w.primary, Qt.LeftButton)
    done(app, w)
    assert w.note['phase'] == 'copy_review'
    assert w.current_editors['body'].extraSelections()
    assert w.candidate_editors['body'].extraSelections()
    w.candidate_editors['body'].setPlainText('用户手改正文')
    w.copy_feedback.setPlainText('口语化一点')
    assert w.rewrite.isEnabled()
    QTest.mouseClick(w.rewrite, Qt.LeftButton)
    done(app, w)
    QTest.mouseClick(w.primary, Qt.LeftButton)
    done(app, w)
    assert w.note['copy_confirmed']
    assert all(i['versions'] for i in w.note['images'])
    w.rework.setChecked(True)
    w.image_feedback.setPlainText('耳饰小一点')
    assert not w.primary.isEnabled() and w.redo.isEnabled()
    QTest.mouseClick(w.redo, Qt.LeftButton)
    done(app, w)
    assert len(w.note['images'][0]['versions']) == 2
    assert not w.note['images'][0]['rework']
    QTest.mouseClick(w.primary, Qt.LeftButton)
    assert w.note['page'] == 1
    QTest.mouseClick(w.primary, Qt.LeftButton)
    done(app, w)
    assert all(i['clean'] for i in w.note['images'])
    QTest.mouseClick(w.primary, Qt.LeftButton)
    assert w.note['page'] == 2
    QTest.mouseClick(w.primary, Qt.LeftButton)
    assert w.note['queued'] and not w.primary.isEnabled()
    w.close()


@pytest.mark.parametrize('outcome,status', [('失败', 'failed'), ('超时', 'timeout')])
def test_error_no_auto_retry_and_explicit_continue(app, data, outcome, status):
    w = make(app, data)
    w.outcome.setCurrentText(outcome)
    QTest.mouseClick(w.primary, Qt.LeftButton)
    done(app, w)
    assert w.note['phase'] == status and w.note['candidate'] is None
    count = len(w.note['history'])
    QTest.qWait(250)
    assert len(w.note['history']) == count
    w.outcome.setCurrentText('正常')
    QTest.mouseClick(w.primary, Qt.LeftButton)
    done(app, w)
    assert w.note['candidate'] is not None
    w.close()


def test_stop_reopen_task_switch_and_keep_edits(app, data):
    w = make(app, data)
    w.duration = 3000
    w.current_editors['title'].setPlainText('本篇修改')
    QTest.mouseClick(w.primary, Qt.LeftButton)
    QTest.mouseClick(w.stop_button, Qt.LeftButton)
    assert w.note['phase'] == 'paused'
    w.tasks.setCurrentRow(1)
    w.current_editors['title'].setPlainText('另一篇修改')
    w.tasks.setCurrentRow(0)
    assert w.current_editors['title'].toPlainText() == '本篇修改'
    w.close()
    restored = make(app, data)
    assert restored.active is None
    assert restored.note['phase'] == 'paused'
    assert restored.note['current']['title'] == '本篇修改'
    restored.close()


def test_version_gates_order_restore_and_scope(app, data):
    w = make(app, data)
    w.switch_page(2)
    assert w.note['page'] == 0
    w.fields['topics'].setChecked(False)
    QTest.mouseClick(w.primary, Qt.LeftButton)
    done(app, w)
    assert w.note['candidate']['topics'] == '#原话题'
    first = w.note['images'][0]['id']
    w.move_image(2, 'cover')
    assert w.note['images'][0]['id'] != first
    w.move_image(0, 'remove')
    assert len(w.note['images']) == 2
    w.add_image()
    assert len(w.note['images']) == 3
    w.reset_note()
    assert w.note['phase'] == 'idle'
    w.close()


def test_compact_layout_and_selected_clean_scope(app, data):
    w = make(app, data)
    w.resize(1180, 800)
    app.processEvents()
    assert not w.sidebar.isVisible()
    assert w.copy_card.isVisible() and w.image_card.isVisible()
    position = w.primary.mapTo(w, QPoint(0, 0))
    assert w.rect().contains(position + QPoint(w.primary.width()-1, w.primary.height()-1))
    image_body = w.image_scroll.widget()
    image_bottom = w.comparison_photo.mapTo(image_body, QPoint(0, w.comparison_photo.height())).y()
    film_top = w.film_scroll.mapTo(image_body, QPoint(0, 0)).y()
    assert image_bottom <= film_top
    w.use_current_copy()
    done(app, w)
    QTest.mouseClick(w.primary, Qt.LeftButton)
    assert w.note['page'] == 1
    for index in (1, 2):
        w.clean_list.item(index).setCheckState(Qt.Unchecked)
    QTest.mouseClick(w.primary, Qt.LeftButton)
    assert len(w.active['targets']) == 1
    assert w.clean_list.item(1).checkState() == Qt.Unchecked
    done(app, w)
    assert [image['clean'] for image in w.note['images']] == [True, False, False]
    w.switch_page(2)
    assert w.note['page'] == 1
    w.close()


def test_mouse_space_and_focus_loss_restore_candidate(app, data):
    w = make(app, data)
    photo = w.comparison_photo
    assert photo.after is None
    QTest.mousePress(photo, Qt.LeftButton)
    assert not photo.comparing
    QTest.mouseRelease(photo, Qt.LeftButton)
    w.use_current_copy()
    done(app, w)
    after = str(photo.after)
    before = str(photo.before)
    assert after != before and str(photo.displayed_path) == after
    QTest.mousePress(photo, Qt.LeftButton)
    assert photo.comparing and str(photo.displayed_path) == before
    assert '原目标图' in w.photo_caption.text()
    QTest.mouseRelease(photo, Qt.LeftButton)
    assert not photo.comparing and str(photo.displayed_path) == after
    QTest.keyPress(photo, Qt.Key_Space)
    assert photo.comparing
    QTest.keyRelease(photo, Qt.Key_Space)
    assert not photo.comparing and str(photo.displayed_path) == after
    QTest.mousePress(photo, Qt.LeftButton)
    app.sendEvent(photo, QEvent(QEvent.FocusOut))
    assert not photo.comparing and str(photo.displayed_path) == after
    QTest.mouseRelease(photo, Qt.LeftButton)
    w.close()


def test_two_columns_large_body_sync_and_live_diff(app, data):
    w = make(app, data)
    w.use_current_copy()
    done(app, w)
    w.current_editors['body'].setPlainText('\n'.join(f'原稿第 {i} 行，测试同步滚动。' for i in range(90)))
    w.candidate_editors['body'].setPlainText('\n'.join(f'候选第 {i} 行，测试同步滚动。' for i in range(120)))
    app.processEvents()
    left, right = w.current_editors['body'], w.candidate_editors['body']
    assert left.height() > 130
    assert abs(left.mapTo(w, QPoint()).y()-right.mapTo(w, QPoint()).y()) <= 1
    assert w.copy_card.width() > w.image_card.width() * 1.5
    assert left.verticalScrollBar().maximum() > 0 and right.verticalScrollBar().maximum() > 0
    right.verticalScrollBar().setValue(right.verticalScrollBar().maximum() // 2)
    app.processEvents()
    assert abs(left.verticalScrollBar().value()/left.verticalScrollBar().maximum()-0.5) < 0.04
    left.verticalScrollBar().setValue(left.verticalScrollBar().maximum())
    app.processEvents()
    assert right.verticalScrollBar().value() == right.verticalScrollBar().maximum()
    assert any(selection.format.fontStrikeOut() for selection in left.extraSelections())
    assert right.extraSelections()
    assert not w.note['copy_confirmed']
    w.close()


@pytest.mark.parametrize('copy_reviewed,images_reviewed', [(False, False), (True, False), (False, True), (True, True)])
def test_both_reviews_required_at_every_entry(app, data, copy_reviewed, images_reviewed):
    w = make(app, data)
    w.use_current_copy()
    done(app, w)
    note = w.note
    note['copy_confirmed'] = copy_reviewed
    note['copy_review'] = deepcopy(note['current']) if copy_reviewed else None
    for image in note['images']:
        image['adopted'] = images_reviewed
        image['clean'] = True
        image['clean_review'] = w.version_signature(image)
    note['image_review'] = w.image_signature(note) if images_reviewed else None
    expected = copy_reviewed and images_reviewed
    note['page'] = 0
    w.switch_page(1)
    assert (note['page'] == 1) == expected
    note['page'] = 0
    w.switch_page(2)
    assert (note['page'] == 2) == expected
    note.update(page=2, phase='image_review', queued=False)
    w.primary_action()  # Direct call also checks; disabled buttons are not the only gate.
    assert note['queued'] == expected
    note.update(page=1, queued=False)
    w.run('clean')  # Direct processing entry must use the same guard.
    assert (w.active is not None) == expected
    if w.active:
        done(app, w)
    w.close()


def reviewed_window(app, data):
    w = make(app, data)
    w.use_current_copy()
    done(app, w)
    QTest.mouseClick(w.primary, Qt.LeftButton)
    assert w.review_status(w.note)[:2] == (True, True)
    return w


def test_candidate_creation_or_old_booleans_do_not_count_as_review(app, data):
    w = make(app, data)
    w.use_current_copy()
    done(app, w)
    assert w.review_status(w.note)[:2] == (True, False)
    for image in w.note['images']:
        image['adopted'] = True
    assert not w.review_status(w.note)[1]  # No explicit audit of this image set.
    w.switch_page(1)
    assert w.note['page'] == 0
    w.note.update(copy_review=None, copy_confirmed=True, image_review=w.image_signature(w.note))
    assert not w.review_status(w.note)[0]  # Historic flag cannot certify current copy.
    w.close()


def test_copy_changed_without_callback_cannot_reuse_confirmation(app, data):
    w = reviewed_window(app, data)
    w.note['current']['body'] += '发生变化'
    assert w.note['copy_confirmed'] and not w.review_status(w.note)[0]
    w.run('clean')
    assert w.active is None
    w.note['page'] = 2
    w.primary_action()
    assert not w.note['queued']
    w.refresh()
    assert w.note['page'] == 0
    w.close()


@pytest.mark.parametrize('change', ['version', 'order', 'remove', 'redo'])
def test_image_changes_cannot_reuse_review(app, data, change):
    w = reviewed_window(app, data)
    images = w.note['images']
    if change == 'version':
        images[0]['versions'].append(deepcopy(images[0]['versions'][0]))
        images[0]['selected'] = 1
    elif change == 'order':
        images.reverse()
    elif change == 'remove':
        images.pop()
    else:
        images[0]['rework'] = True
    assert w.review_status(w.note)[:2] == (True, False)
    w.run('clean')
    assert w.active is None
    w.note['page'] = 2
    w.primary_action()
    assert not w.note['queued']
    w.refresh()
    assert w.note['page'] == 0
    w.close()


def test_review_snapshots_survive_restart_and_cleanup_binds_current_version(app, data):
    w = reviewed_window(app, data)
    w.run('clean')
    done(app, w)
    assert w.review_status(w.note) == (True, True, True)
    w.close()
    restored = make(app, data)
    assert restored.active is None and restored.review_status(restored.note) == (True, True, True)
    restored.switch_page(2)
    assert restored.note['page'] == 2
    image = restored.note['images'][0]
    image['versions'].append(deepcopy(image['versions'][0]))
    image['selected'] = 1
    restored.note['image_review'] = restored.image_signature(restored.note)
    assert restored.review_status(restored.note) == (True, True, False)
    restored.primary_action()
    assert not restored.note['queued']
    restored.close()
