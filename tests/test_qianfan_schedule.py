from datetime import date, datetime
import sqlite3

import pytest

from xhs_assistant.qianfan_edge import due


@pytest.mark.parametrize('clock, runs, expected', [
    ('11:59:59', [], None),
    ('12:00:00', [], date(2026, 11, 16)),
    ('18:07:00', [], date(2026, 11, 16)),
    ('12:00:00', [('03:59:59', 'complete')], date(2026, 11, 16)),
    ('12:36:59', [('04:07:00', 'pending')], None),
    ('12:37:00', [('04:07:00', 'pending')], date(2026, 11, 16)),
    ('21:51:00', [('13:21:00', 'pending')], date(2026, 11, 16)),
    ('23:59:00', [('04:00:00', 'complete'), ('04:05:00', 'pending')], None),
])
def test_auto_collection_schedule(clock, runs, expected):
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE qianfan_runs (target TEXT, collected TEXT, state TEXT)')
        db.executemany('INSERT INTO qianfan_runs VALUES (?, ?, ?)', [
            ('2026-11-16', f'2026-11-17T{stamp}+00:00', state) for stamp, state in runs
        ])
        db.execute("INSERT INTO qianfan_runs VALUES ('2026-11-15', '2026-11-17T04:00:00+00:00', 'complete')")
        assert due(db, datetime.fromisoformat(f'2026-11-17T{clock}+08:00')) == expected
