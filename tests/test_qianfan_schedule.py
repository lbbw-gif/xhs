from datetime import date, datetime
import sqlite3
from types import SimpleNamespace

import pytest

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
            settings=lambda: dict(accepted=True, enabled=True, binding='a'*32),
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
