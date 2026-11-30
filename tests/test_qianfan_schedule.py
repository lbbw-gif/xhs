from concurrent.futures import Future
from datetime import date, datetime
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox, QPushButton, QWidget

from xhs_assistant.qianfan_edge import due
from xhs_assistant import qianfan_ui


@pytest.mark.parametrize('clock, runs, retry_after, expected', [
    ('11:59:59', [], None, None),
    ('12:00:00', [], None, date(2026, 11, 16)),
    ('18:07:00', [], None, date(2026, 11, 16)),
    ('12:00:00', [('03:59:59', 'complete')], None, date(2026, 11, 16)),
    ('12:08:00', [('04:07:00', 'pending')], None, date(2026, 11, 16)),
    ('12:36:59', [('04:07:00', 'pending')], '12:37:00', None),
    ('12:37:00', [('04:07:00', 'pending')], '12:37:00', date(2026, 11, 16)),
    ('23:59:00', [('04:00:00', 'complete'), ('04:05:00', 'pending')], None, None),
])
def test_auto_collection_schedule(clock, runs, retry_after, expected):
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE qianfan_runs (target TEXT, collected TEXT, state TEXT)')
        db.executemany('INSERT INTO qianfan_runs VALUES (?, ?, ?)', [
            ('2026-11-16', f'2026-11-17T{stamp}+00:00', state) for stamp, state in runs
        ])
        db.execute("INSERT INTO qianfan_runs VALUES ('2026-11-15', '2026-11-17T04:00:00+00:00', 'complete')")
        moment = datetime.fromisoformat(f'2026-11-17T{clock}+08:00')
        retry = datetime.fromisoformat(f'2026-11-17T{retry_after}+08:00') if retry_after else None
        assert due(db, moment, retry) == expected


def test_restart_ignores_failed_run_but_resets_cooldown_on_next_failure(monkeypatch, tmp_path):
    target = date(2026, 11, 16)
    moment = datetime.fromisoformat('2026-11-17T12:08:00+08:00')
    monkeypatch.setattr(qianfan_ui, 'datetime', SimpleNamespace(
        now=lambda zone: moment.astimezone(zone), fromisoformat=datetime.fromisoformat))
    monkeypatch.setattr(qianfan_ui, 'yesterday', lambda: target)
    monkeypatch.setattr(qianfan_ui.edge, 'mailbox', lambda: tmp_path)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE qianfan_runs (target TEXT, collected TEXT, state TEXT)')
        db.execute("INSERT INTO qianfan_runs VALUES ('2026-11-16', '2026-11-17T12:07:00+08:00', 'pending')")
        library = SimpleNamespace(db=SimpleNamespace(submit=lambda fn: SimpleNamespace(result=lambda: fn(db))))
        monkeypatch.setattr(qianfan_ui, 'Qianfan', lambda _: SimpleNamespace(ingest=lambda *_args, **_kwargs: 0))
        starts = []
        widget = SimpleNamespace(
            job=None, auto_retry_after=None, host=SimpleNamespace(service=library),
            settings=lambda: dict(accepted=True, enabled=True, binding='a'*32, extension='b'*32),
            start=starts.append, status=SimpleNamespace(setText=lambda _: None), refresh=lambda: None,
        )
        widget.cancel = lambda: setattr(widget, 'job', None)
        qianfan_ui.QianfanWidget.poll(widget)
        assert starts == [target]
        moment = datetime.fromisoformat('2026-11-17T12:10:00+08:00')
        widget.job = dict(id='offline', target=target.isoformat(), library=library, accepted=True, expires=moment.isoformat())
        qianfan_ui.QianfanWidget.poll(widget)
        assert widget.auto_retry_after == datetime.fromisoformat('2026-11-17T12:40:00+08:00')
        moment = datetime.fromisoformat('2026-11-17T12:39:59+08:00')
        qianfan_ui.QianfanWidget.poll(widget)
        assert starts == [target]
        moment = datetime.fromisoformat('2026-11-17T12:40:00+08:00')
        qianfan_ui.QianfanWidget.poll(widget)
        assert starts == [target, target]


def _make_widget_host(initial_settings=None, missing_days=None):
    store = {}
    if initial_settings is not None:
        store['qianfan_edge'] = json.dumps(initial_settings)

    def submit(_fn):
        fut = Future()
        fut.set_result(list(missing_days or []))
        return fut

    db = SimpleNamespace(
        get=lambda key, default='': store.get(key, default),
        set=lambda key, value: store.__setitem__(key, value),
        submit=submit,
    )
    host = QWidget()
    host.service = SimpleNamespace(db=db, query=lambda _sql: [])
    return host, store


def test_configure_and_toggle_auto_collect_separate_and_show_paused_status(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    fake_edge = tmp_path / 'msedge.exe'
    fake_edge.write_text('', encoding='utf-8')
    registered = []
    monkeypatch.setattr(qianfan_ui.edge, 'register', registered.append)

    # 1) Unconfigured state
    host0, _ = _make_widget_host(initial_settings=None, missing_days=[date(2026, 11, 27)])
    w0 = qianfan_ui.QianfanWidget(host0)
    w0.timer.stop()
    assert w0.auto_toggle_btn.text() == '开启自动采集'
    assert any(btn.text() == '配置 Edge' for btn in w0.findChildren(QPushButton))
    assert not any(btn.text() == '配置 / 暂停采集' for btn in w0.findChildren(QPushButton))
    w0.refresh()
    assert '自动采集已暂停' not in w0.status.text()
    host0.close()
    app.processEvents()

    # 2) Configured & enabled: clicking configure opens dialog instead of silently pausing
    initial = {
        'edge': str(fake_edge),
        'profile': 'Default',
        'store': 'Sylux.寻光的店',
        'extension': 'a' * 32,
        'binding': 'b' * 32,
        'enabled': True,
        'accepted': True,
    }
    host, store = _make_widget_host(initial_settings=initial, missing_days=[date(2026, 11, 27)])
    widget = qianfan_ui.QianfanWidget(host)
    widget.timer.stop()
    assert widget.auto_toggle_btn.text() == '暂停自动采集'

    prompts = []
    monkeypatch.setattr(QInputDialog, 'getText', lambda *_a, **kw: (prompts.append(kw.get('text')), ('', False))[1])
    widget.configure()
    assert len(prompts) == 1
    assert json.loads(store['qianfan_edge'])['enabled'] is True
    assert widget.auto_toggle_btn.text() == '暂停自动采集'

    # 3) Pause requires confirmation; No keeps enabled=True, Yes pauses & updates status/button
    monkeypatch.setattr(QMessageBox, 'question', lambda *_a, **_kw: QMessageBox.No)
    widget.toggle_auto_collect()
    assert json.loads(store['qianfan_edge'])['enabled'] is True
    assert widget.auto_toggle_btn.text() == '暂停自动采集'

    cancelled = []
    monkeypatch.setattr(widget, 'cancel', lambda: cancelled.append(True))
    monkeypatch.setattr(QMessageBox, 'question', lambda *_a, **_kw: QMessageBox.Yes)
    widget.toggle_auto_collect()
    assert cancelled == [True]
    assert json.loads(store['qianfan_edge'])['enabled'] is False
    assert widget.auto_toggle_btn.text() == '恢复自动采集'
    assert '自动采集已暂停' in widget.status.text()

    monkeypatch.setattr(QInputDialog, 'getText', lambda *_a, **kw: (kw['text'], True))
    widget.configure()
    assert json.loads(store['qianfan_edge'])['enabled'] is False
    assert widget.auto_toggle_btn.text() == '恢复自动采集'
    assert '仍处于暂停状态' in widget.status.text()

    widget.refresh()
    assert '欠采 1 天' in widget.status.text()
    assert '最早欠采 2026-11-27' in widget.status.text()
    assert '自动采集已暂停' in widget.status.text()

    # 4) Resume does not reopen QInputDialog and clears paused indicator
    monkeypatch.setattr(QInputDialog, 'getText', lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError('不应弹出配置框')))
    widget.toggle_auto_collect()
    assert registered == ['a' * 32] * 2
    assert json.loads(store['qianfan_edge'])['enabled'] is True
    assert widget.auto_toggle_btn.text() == '暂停自动采集'
    widget.refresh()
    assert '自动采集已暂停' not in widget.status.text()
    store['qianfan_edge'] = json.dumps({**initial, 'extension': ''})
    widget.refresh()
    assert widget.auto_toggle_btn.text() == '开启自动采集'
    assert '待重绑 Edge' in widget.status.text()

    host.close()
    app.processEvents()
