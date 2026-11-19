import io
from pathlib import Path
import socket
import sys
from threading import Thread
from unittest.mock import Mock

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog
from prototypes import qr_receive_trial

from content_fixtures import live_ready
from test_image_processing import scene, submit, success_runner
from test_production_ui import APP
from xhs_assistant.android_motion import split_motion_photo, write_motion_photo
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.library import sha
from xhs_assistant.mobile_distribution import MobileDistribution
from xhs_assistant.mobile_distribution_ui import MobileDistributionDialog
from xhs_assistant.mobile_pickup import PickupServer
from xhs_assistant.mobile_pickup_ui import MobilePickupDialog
from xhs_assistant.note_android_live import NoteAndroidLive
from xhs_assistant.review import Review
from xhs_assistant.storage import write_json


MOTION = '缓慢放大'


@pytest.fixture
def confirmed(scene):
    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key, profile='universal')
    source = output / '01_MP.jpg'
    cover, video = split_motion_photo(source.read_bytes())
    with Image.open(io.BytesIO(cover)) as image, io.BytesIO() as original:
        exif = Image.Exif()
        exif[272] = 'Pickup Test Camera'
        image.save(original, 'JPEG', exif=exif)
        write_motion_photo(output, '01', 'universal', original.getvalue(), video, 3, None)
    live = NoteAndroidLive(library, key)
    receipt = live.saved_batch()
    receipt['files'][source.name] = sha(source)
    write_json(live.receipt, receipt)
    review = Review(library)
    distribution = MobileDistribution(library)
    account = distribution.save_account('隔离手机')
    context = track, key, MOTION
    with pytest.raises(ValueError, match='重新确认'):
        distribution.prepare_pickup(*context, account)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'], live_motion=MOTION)
    return distribution, context, account, source


def request(origin, path, method='GET'):
    # Use the test boundary's owned socket pair and the real HTTP handler.
    client, connection = socket.socketpair()

    def respond():
        with connection:
            origin.server.finish_request(connection, ('127.0.0.1', 0))

    worker = Thread(target=respond, daemon=True)
    worker.start()
    with client:
        client.settimeout(3)
        client.sendall(f'{method} {path} HTTP/1.0\r\n\r\n'.encode('ascii'))
        with client.makefile('rb') as response:
            headers, _, data = response.read().partition(b'\r\n\r\n')
    worker.join(timeout=3)
    return int(headers.split()[1]), headers, data


@pytest.mark.parametrize('profile', ['universal', 'huawei'])
def test_download_preserves_selected_live_container(confirmed, profile):
    distribution, context, account, source = confirmed
    distribution.set_live_format(account['id'], profile)
    account, = distribution.accounts()
    pickup = distribution.prepare_pickup(*context, account)
    origin = PickupServer(pickup, lambda: distribution.pickup_current(pickup))
    try:
        status, headers, page = request(origin, origin.prefix)
        assert status == 200 and b'downloadAll' in page and b'data-copy="body"' in page
        assert b'Content-Security-Policy' in headers
        assert request(origin, '/note/invalid/download/1')[0] == 404
        assert request(origin, origin.prefix + '../cloudflared.yml')[0] == 404
        status, headers, received = request(origin, origin.prefix + 'download/1')
        assert status == 200 and b'filename="01_MP.jpg"' in headers
        assert b'no-store, no-transform' in headers
        assert received == pickup.files[0].read_bytes()
        assert request(origin, origin.prefix + 'download/1', 'HEAD')[2] == b''
        if profile == 'universal':
            assert received == source.read_bytes()
        else:
            assert received[-60:-40].strip() == b'v2_f15'
        original_cover, original_video = split_motion_photo(source.read_bytes())
        cover, video = split_motion_photo(received)
        assert video == original_video
        with Image.open(io.BytesIO(cover)) as actual, Image.open(io.BytesIO(original_cover)) as expected:
            assert actual.info['exif'] == expected.info['exif']
        assert not list(Path(account['folder']).iterdir())
        assert not distribution.account_status(*context)
        assert not distribution.library.query('SELECT * FROM qianfan_dispatch')
        distribution.set_live_format(account['id'], 'huawei' if profile == 'universal' else 'universal')
        assert request(origin, origin.prefix + 'download/1')[0] == 410
    finally:
        origin.close()
        pickup.close()
    assert not Path(pickup.directory.name).exists()


def test_changed_copy_and_expiry_revoke_link(confirmed):
    distribution, context, account, _ = confirmed
    pickup = distribution.prepare_pickup(*context, account)
    ticks = [0]
    origin = PickupServer(pickup, lambda: distribution.pickup_current(pickup))
    expiring = PickupServer(pickup, lambda: True, clock=lambda: ticks[0])
    try:
        assert request(expiring, expiring.prefix)[0] == 200
        ticks[0] = 3600
        assert request(expiring, expiring.prefix)[0] == 410
        track, key, _ = context
        copy = Copywriting(distribution.library)
        current = copy.get(track, key)['current']
        copy.save(track, key, current['revision'], {'body': '审核后修改'})
        assert request(origin, origin.prefix)[0] == 410
        with pytest.raises(ValueError, match='重新确认'):
            distribution.prepare_pickup(*context, account)
    finally:
        expiring.close()
        origin.close()
        pickup.close()


@pytest.mark.parametrize('changed_file', ['live', 'reviewed_image'])
def test_replaced_final_file_revokes_existing_link(confirmed, changed_file):
    distribution, context, account, source = confirmed
    if changed_file == 'reviewed_image':
        snapshot = Review(distribution.library).preview(*context[:2])['snapshot']
        source = distribution.library.root / snapshot['images'][0]['path']
    original = source.read_bytes()
    pickup = distribution.prepare_pickup(*context, account)
    origin = PickupServer(pickup, lambda: distribution.pickup_current(pickup))
    path = origin.prefix + 'download/1'
    try:
        assert request(origin, path)[0] == 200
        source.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        assert request(origin, path)[0] == 410
        source.write_bytes(original)
        assert distribution.pickup_current(pickup)
        assert request(origin, path)[0] == 410
    finally:
        origin.close()
        pickup.close()


def test_standalone_trial_offline_blocks_server_and_tunnel(monkeypatch):
    server = Mock(side_effect=AssertionError('离线模式启动了领取服务'))
    process = Mock(side_effect=AssertionError('离线模式启动了 cloudflared'))
    monkeypatch.setattr(qr_receive_trial, 'make_server', server)
    monkeypatch.setattr(qr_receive_trial.subprocess, 'Popen', process)
    trial = qr_receive_trial.Trial.__new__(qr_receive_trial.Trial)
    trial.status = Mock()
    trial.start()
    server.assert_not_called()
    process.assert_not_called()
    assert '离线模式' in trial.status.configure.call_args.kwargs['text']


def test_dialog_selection_retry_and_close(confirmed, monkeypatch):
    distribution, context, account, _ = confirmed
    link = MobileDistributionDialog(None, distribution, '隔离成稿')
    assert not link.pickup.isEnabled()
    link.accounts.item(0).setCheckState(Qt.Checked)
    assert link.confirm.isEnabled()
    link.pickup.click()
    assert link.pickup_requested and link.result() == QDialog.Accepted
    pickup = distribution.prepare_pickup(*context, account)
    window = MobilePickupDialog(None, distribution, pickup)
    try:
        window.start()
        assert '离线模式' in window.status.text() and window.origin is None
        command = "import time; print('https://test-note.trycloudflare.com |', flush=True); print('Registered tunnel connection', flush=True); time.sleep(20)"
        monkeypatch.setattr('xhs_assistant.mobile_pickup_ui.tunnel_command',
                            lambda *_: (sys.executable, ['-c', command]))
        window.retry.click()
        for _ in range(50):
            if window.copy.isEnabled():
                break
            QTest.qWait(20)
        assert window.url.startswith('https://test-note.trycloudflare.com/note/')
        assert not window.qr.pixmap().isNull()
        process = window.process
        origin = window.origin
    finally:
        window.reject()
    assert not Path(pickup.directory.name).exists()
    assert origin.stopped.is_set() and process.state() == type(process).NotRunning
