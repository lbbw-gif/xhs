from datetime import datetime
from pathlib import Path
import shutil
import subprocess

import pytest

from xhs_assistant import qianfan_edge as edge


def test_same_extension_in_two_profiles_cannot_receive_or_return_other_profile_job(tmp_path, monkeypatch):
    extension = 'a' * 32
    binding, other = '1' * 32, '2' * 32
    settings = dict(extension=extension, binding=binding, edge='offline-edge.exe', profile='Profile 3', store='模拟店铺')
    launches = []
    monkeypatch.setattr(edge, 'mailbox', lambda: tmp_path)
    monkeypatch.setattr(edge.subprocess, 'Popen', lambda args, **_: launches.append(args))
    (tmp_path / f'{extension}.{other}.mock.listener').touch()
    (tmp_path / f'{extension}.listener').touch()
    target = datetime.now(edge.BEIJING).date()
    job = edge.enqueue(target, settings)
    assert launches == [['offline-edge.exe', '--profile-directory=Profile 3']]
    assert not (tmp_path / 'job.json').exists()
    result = dict(method='result', id=job['id'], result={'verified': True})
    for invalid in (other, '', None):
        assert edge.request(tmp_path, extension, invalid, {'method': 'next'}) == {}
        assert edge.request(tmp_path, extension, invalid, result) == {}
    payload = edge.request(tmp_path, extension, binding, {'method': 'next'})
    assert payload['id'] == job['id'] and 'binding' not in payload
    assert edge.request(tmp_path, extension, binding, result) == {'accepted': True}
    edge.release(job)

    (tmp_path / f'{extension}.{binding}.mock.listener').touch()
    replacement = edge.enqueue(target, settings)
    assert len(launches) == 1
    assert edge.request(tmp_path, extension, binding, result) == {}
    assert edge.pending(tmp_path, extension, binding)['id'] == replacement['id']


def test_worker_rechecks_mailbox_after_busy_push():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js is needed for the isolated extension worker test')
    path = Path(__file__).with_name('qianfan_worker_harness.cjs')
    subprocess.run([node, str(path)], check=True, timeout=10)
