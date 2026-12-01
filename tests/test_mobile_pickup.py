import io
from dataclasses import replace
from html import escape
from pathlib import Path
import socket
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog
from prototypes import qr_receive_trial

from content_fixtures import live_ready
from test_image_processing import scene, submit, success_runner
from test_production_ui import APP
from xhs_assistant.android_motion import split_motion_photo, write_motion_photo
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.library import sha
from xhs_assistant.mobile_distribution import MobileDistribution, dispatched_drafts
from xhs_assistant.mobile_distribution_ui import MobileDistributionDialog
from xhs_assistant.mobile_pickup import PickupServer, receive_page
from xhs_assistant.mobile_pickup_ui import MobilePickupDialog, NATAPP_SETTINGS
from xhs_assistant.note_android_live import NoteAndroidLive
from xhs_assistant.qianfan import reconcile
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


def test_http_pickup_copies_both_fields(offline_test_boundary):
    from playwright.sync_api import sync_playwright
    from offline_browser import OfflineBrowser, launch_offline

    pickup = SimpleNamespace(title='合成标题', body='正文\n#话题', product_id='001234', files=[],
                             account_name='测试手机', platform_label='未绑定')
    url = 'http://pickup.test/note/synthetic/'
    with socket.socket() as proxy, sync_playwright() as playwright:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(playwright, offline_test_boundary,
                                 Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),
                                 proxy.getsockname()[1])
        try:
            context = OfflineBrowser(browser).new_context()
            context.route(url, lambda route: route.fulfill(content_type='text/html',
                                                           body=receive_page(pickup, 'test')))
            page = context.new_page()
            page.goto(url)
            assert page.get_by_role('region', name='领取对象').inner_text().split() == [
                '目标手机', '测试手机', '小红书账号', '未绑定', '今日分发', '0', '篇',
            ]
            assert page.evaluate('!isSecureContext && navigator.clipboard === undefined')
            page.evaluate("document.body.append(document.createElement('textarea'))")
            paste_target = page.locator('body > textarea')
            for field, expected in (('copy', '合成标题\n\n正文\n#话题'), ('product', '001234')):
                page.locator(f'[data-copy="{field}"]').click()
                assert page.locator('#copyStatus').inner_text() == '已复制'
                paste_target.fill('')
                paste_target.press('Control+v')
                assert paste_target.input_value() == expected

            page.evaluate('document.execCommand = () => false')
            page.locator('[data-copy="product"]').click()
            assert page.locator('#copyStatus').inner_text() == '请长按选中文字并复制。'
            assert page.locator('#product').evaluate('field => field.selectionEnd - field.selectionStart') == 6
        finally:
            browser.close()


@pytest.mark.parametrize('profile', ['universal', 'huawei'])
def test_download_preserves_selected_live_container(confirmed, profile):
    distribution, context, account, source = confirmed
    distribution.set_live_format(account['id'], profile)
    account, = distribution.accounts()
    pickup = distribution.prepare_pickup(*context, account)
    origin = PickupServer(pickup, lambda: distribution.pickup_current(pickup))
    try:
        status, headers, html = request(origin, origin.prefix)
        page = html.decode('utf-8')
        assert status == 200 and 'downloadAll' in page and 'data-copy="copy"' in page
        assert f'{escape(pickup.title)}\n\n{escape(pickup.body)}</textarea>' in page
        assert pickup.product_id == '1'
        assert 'readonly value="1"' in page and 'data-copy="product"' in page
        assert b'data-copy="product"' not in receive_page(replace(pickup, product_id=''), 'test')
        assert b'Content-Security-Policy' in headers
        assert request(origin, '/note/invalid/download/1')[0] == 404
        assert request(origin, origin.prefix + '../config.ini')[0] == 404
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
            assert actual.tobytes() == expected.tobytes()
            if profile == 'huawei':
                assert (actual.getexif()[271], actual.getexif()[272]) == ('HONOR', 'REA-AN00')
                assert expected.getexif()[272] == 'Pickup Test Camera'
            else:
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


def test_pickup_huawei_cache_for_universal_phone_rewrites_xiaomi_exif(scene):
    _, library, _, processing, track, key, settings = scene
    processing.run(submit(scene), settings, runner=success_runner)
    output = live_ready(library, track, key, profile='huawei')
    source = output / '01_MP.jpg'
    cover, video = split_motion_photo(source.read_bytes())
    with Image.open(io.BytesIO(cover)) as image, io.BytesIO() as seeded:
        exif = Image.Exif()
        exif[271] = 'HONOR'
        exif[272] = 'REA-AN00'
        image.save(seeded, 'JPEG', exif=exif)
        write_motion_photo(output, '01', 'huawei', seeded.getvalue(), video, 3, None)
    live = NoteAndroidLive(library, key)
    receipt = live.saved_batch()
    receipt['files'][source.name] = sha(source)
    write_json(live.receipt, receipt)

    original = source.read_bytes()
    original_cover, original_video = split_motion_photo(original)
    with Image.open(io.BytesIO(original_cover)) as image:
        assert (image.getexif()[271], image.getexif()[272]) == ('HONOR', 'REA-AN00')

    review = Review(library)
    snapshot = review.preview(track, key)['snapshot']
    review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'], live_motion=MOTION)
    distribution = MobileDistribution(library)
    account = distribution.save_account('小米手机')
    pickup = distribution.prepare_pickup(track, key, MOTION, account)
    origin = PickupServer(pickup, lambda: distribution.pickup_current(pickup))
    try:
        status, _, received = request(origin, origin.prefix + 'download/1')
        assert status == 200
        assert b'GCamera:MotionPhoto=' in received
        assert b'LIVE_' not in received[-60:]
        cover, video = split_motion_photo(received)
        assert video == original_video
        with Image.open(io.BytesIO(cover)) as actual:
            assert (actual.getexif()[271], actual.getexif()[272]) == ('Xiaomi', 'Xiaomi 17 Pro')
        assert source.read_bytes() == original
    finally:
        origin.close()
        pickup.close()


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
        with pytest.raises(ValueError, match='已变化'):
            distribution.confirm_pickup(pickup)
        assert not distribution.last_dispatch(*context)
    finally:
        expiring.close()
        origin.close()
        pickup.close()


def test_mobile_page_copies_combined_text_and_product_separately(confirmed, offline_test_boundary, tmp_path):
    distribution, context, account, _ = confirmed
    nickname = '测试<账号>&'
    distribution.db.submit(lambda c: c.execute(
        'INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
        ('a' * 24, '123', nickname, '其他笔记', '2026-11-18T12:00:00'),
    )).result()
    distribution.bind_qianfan(account['id'], nickname=nickname)
    account, = distribution.accounts()
    pickup = distribution.prepare_pickup(*context, account)
    try:
        with offline_test_boundary.owned_cdp(tmp_path) as browser:
            page = browser.owner.new_page()
            page.set_viewport_size({'width': 390, 'height': 844})
            page.add_init_script("""
                Object.defineProperty(navigator, 'clipboard', {
                    value: {writeText: async text => { window.copiedText = text; }}
                });
            """)
            url = 'http://127.0.0.1/note/synthetic/'
            page.route(url, lambda route: route.fulfill(content_type='text/html; charset=utf-8',
                                                        body=receive_page(pickup, 'test')))
            page.goto(url)
            recipient = page.get_by_role('region', name='领取对象')
            assert recipient.inner_text().split() == [
                '目标手机', account['name'], '小红书账号', nickname, '今日分发', '0', '篇',
            ]
            assert recipient.bounding_box()['y'] < page.locator('#downloadAll').bounding_box()['y']
            page.get_by_role('button', name='复制文案').click()
            assert page.evaluate('window.copiedText') == f'{pickup.title}\n\n{pickup.body}'
            page.get_by_role('button', name='复制商品 ID').click()
            assert page.evaluate('window.copiedText') == pickup.product_id
    finally:
        pickup.close()


def test_pickup_with_legacy_account_id_revokes_when_rebound(confirmed):
    distribution, context, account, _ = confirmed
    distribution.db.submit(lambda c: c.executemany(
        'INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
        [
            ('a' * 24, '123', '旧版绑定账号', '其他笔记', '2026-11-18T12:00:00'),
            ('b' * 24, '456', '新绑定账号', '其他笔记', '2026-11-18T13:00:00'),
        ],
    )).result()
    distribution.bind_qianfan(account['id'], platform_id='123')
    account, = distribution.accounts()
    pickup = distribution.prepare_pickup(*context, account)
    origin = PickupServer(pickup, lambda: distribution.pickup_current(pickup))
    try:
        status, _, data = request(origin, origin.prefix)
        assert status == 200 and '旧版绑定账号' in data.decode('utf-8')
        distribution.bind_qianfan(account['id'], nickname='新绑定账号')
        assert request(origin, origin.prefix + 'download/1')[0] == 410
        with pytest.raises(ValueError, match='手机设置已变化'):
            distribution.confirm_pickup(pickup)
    finally:
        origin.close()
        pickup.close()


def test_pickup_page_reads_selected_phones_current_beijing_day_count(confirmed, monkeypatch):
    distribution, context, account, _ = confirmed
    other = distribution.save_account('另一部手机')
    timestamp = '2026-11-28T15:59:00+00:00'
    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: timestamp)
    pickup = distribution.prepare_pickup(*context, account)
    origin = PickupServer(
        pickup, lambda: distribution.pickup_current(pickup),
        dispatch_counts=distribution.today_account_dispatch_counts,
    )
    try:
        assert distribution.distribute(*context, [other])[0]['state'] == 'written'
        status, _, data = request(origin, origin.prefix)
        assert status == 200 and '<dt>今日分发</dt><dd>0 篇</dd>' in data.decode('utf-8')

        assert distribution.distribute(*context, [account])[0]['state'] == 'written'
        status, _, data = request(origin, origin.prefix)
        assert status == 200 and '<dt>今日分发</dt><dd>1 篇</dd>' in data.decode('utf-8')

        timestamp = '2026-11-28T16:00:00+00:00'
        status, _, data = request(origin, origin.prefix)
        assert status == 200 and '<dt>今日分发</dt><dd>0 篇</dd>' in data.decode('utf-8')
    finally:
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


def test_confirm_pickup_updates_dispatch_history_and_recovers_earliest_receipt(confirmed, monkeypatch):
    distribution, context, account, _ = confirmed
    library = distribution.library
    track, key, _ = context
    timestamps = ['2026-11-19T12:00:00+08:00']
    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: timestamps[-1])
    first = distribution.prepare_pickup(*context, account)
    repeat = distribution.prepare_pickup(*context, account)
    try:
        assert not library.db.submit(lambda c: dispatched_drafts(c, track)).result()
        distribution.confirm_pickup(first)
        timestamps.append('2026-11-19T13:00:00+08:00')
        distribution.confirm_pickup(first)
        assert distribution.last_dispatch(*context) == {account['id']: {account['folder']: timestamps[0]}}
        distribution.confirm_pickup(repeat)
        assert distribution.last_dispatch(*context) == {account['id']: {account['folder']: timestamps[1]}}
        assert library.db.submit(lambda c: dispatched_drafts(c, track)).result() == {key}
        assert not list(Path(account['folder']).iterdir())
        assert not library.query('SELECT * FROM publication_queue')
        library.db.submit(lambda c: c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
            ('a' * 24, '123', '隔离账号', '其他笔记', '2026-11-18T12:00:00'))).result()
        distribution.bind_qianfan(account['id'], nickname='隔离账号')
        assert library.query('SELECT account_id,product_id,sent_at FROM qianfan_dispatch') == [
            {'account_id': '123', 'product_id': '1', 'sent_at': timestamps[0]}]
        delivered, = distribution.distribute(*context, distribution.accounts())
        assert delivered['state'] == 'written'
        assert Path(delivered['path']).is_dir()
    finally:
        first.close()
        repeat.close()


def test_new_review_requires_its_own_pickup_confirmation(confirmed):
    distribution, context, account, _ = confirmed
    library = distribution.library
    track, key, _ = context
    library.db.submit(lambda c: c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
        ('a' * 24, '123', '隔离账号', '其他笔记', '2026-11-18T12:00:00'))).result()
    distribution.bind_qianfan(account['id'], nickname='隔离账号')
    account, = distribution.accounts()
    pickup = distribution.prepare_pickup(*context, account)
    try:
        distribution.confirm_pickup(pickup)
        assert library.db.submit(lambda c: dispatched_drafts(c, track)).result() == {key}
        assert library.query('SELECT version FROM qianfan_dispatch WHERE draft_id=?', (key,))
        old_history = distribution.last_dispatch(*context)
        motion = '缓慢缩小'
        live_ready(library, track, key, motion)
        review = Review(library)
        snapshot = review.preview(track, key)['snapshot']
        review.finish(track, key, snapshot['image_revision'], snapshot['copy_revision'], live_motion=motion)
        assert distribution.last_dispatch(track, key, motion) == old_history
        assert not library.db.submit(lambda c: dispatched_drafts(c, track)).result()
        fresh = distribution.prepare_pickup(track, key, motion, account)
        try:
            distribution.confirm_pickup(fresh)
            assert library.db.submit(lambda c: dispatched_drafts(c, track)).result() == {key}
        finally:
            fresh.close()
    finally:
        pickup.close()


@pytest.mark.parametrize('bind_before_pickup', [True, False])
def test_cross_day_pickup_reconciles_using_first_delivery_on_publication_day(
        confirmed, monkeypatch, bind_before_pickup):
    distribution, context, account, _ = confirmed
    library = distribution.library
    _, key, _ = context
    library.db.submit(lambda c: c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
        ('a' * 24, '123', '隔离账号', '其他笔记', '2026-11-18T12:00:00'))).result()
    if bind_before_pickup:
        distribution.bind_qianfan(account['id'], nickname='隔离账号')
        account, = distribution.accounts()

    # First delivery and second delivery are on different Beijing dates.
    for timestamp in ('2026-11-19T15:30:00+00:00', '2026-11-19T16:15:00+00:00',
                      '2026-11-20T07:00:00+00:00'):
        monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: timestamp)
        pickup = distribution.prepare_pickup(*context, account)
        try:
            distribution.confirm_pickup(pickup)
            title = pickup.title
        finally:
            pickup.close()

    note = 'b' * 24

    def save_collected_note(c):
        c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                  (note, '123', '隔离账号', title, '2026-11-20T14:00:00+08:00'))
        c.execute('INSERT INTO qianfan_products VALUES (?,?)', (note, '1'))

    library.db.submit(save_collected_note).result()
    if bind_before_pickup:
        library.db.submit(reconcile).result()
    else:
        distribution.bind_qianfan(account['id'], nickname='隔离账号')
    assert library.query('SELECT draft_id FROM qianfan_notes WHERE id=?', (note,)) == [{'draft_id': key}]
    assert library.query('SELECT sent_day,sent_at FROM qianfan_dispatch_days ORDER BY sent_day') == [
        {'sent_day': '2026-11-19', 'sent_at': '2026-11-19T23:30:00.000000+08:00'},
        {'sent_day': '2026-11-20', 'sent_at': '2026-11-20T00:15:00.000000+08:00'},
    ]


@pytest.mark.parametrize('confirmation, linked', [
    ('2026-11-21T00:02:00+08:00', True),
    ('2026-11-21T00:15:00+08:00', False),
])
def test_qianfan_reconciliation_runs_when_pickup_is_confirmed_after_collection(
        confirmed, monkeypatch, confirmation, linked):
    distribution, context, account, _ = confirmed
    library = distribution.library
    _, draft, _ = context
    note = 'a' * 24
    snapshot = Review(library).preview(context[0], draft)['snapshot']

    def save_collected_note(c):
        c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                  (note, '', '隔离账号', snapshot['copy']['title'], '2026-11-20T23:59:00'))
        c.execute('INSERT INTO qianfan_products VALUES (?,?)', (note, snapshot['product']['external_id']))

    library.db.submit(save_collected_note).result()
    distribution.bind_qianfan(account['id'], nickname='隔离账号')
    account, = distribution.accounts()
    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: '2026-11-21T00:00:00+08:00')
    assert distribution.distribute(*context, [account])[0]['state'] == 'written'
    assert library.query('SELECT draft_id FROM qianfan_notes WHERE id=?', (note,)) == [{'draft_id': None}]
    monkeypatch.setattr('xhs_assistant.mobile_distribution.now', lambda: confirmation)
    pickup = distribution.prepare_pickup(*context, account)
    try:
        distribution.confirm_pickup(pickup)
        distribution.confirm_pickup(pickup)
    finally:
        pickup.close()

    assert library.query('SELECT draft_id FROM qianfan_notes WHERE id=?', (note,)) == [
        {'draft_id': draft if linked else None}]
    assert library.query('SELECT draft_id FROM publication_records') == ([{'draft_id': draft}] if linked else [])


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
    address = 'http://test-note.natappfree.cc'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    window.port.setValue(port)
    window.address.setText(address)

    def wait_for_qr():
        for _ in range(50):
            if window.copy.isEnabled():
                break
            QTest.qWait(20)
        assert window.url.startswith(address + '/note/')
        assert not window.qr.pixmap().isNull()

    try:
        window.start()
        assert '离线模式' in window.status.text() and window.origin is None
        monkeypatch.delenv('XHS_OFFLINE_SERVICES')
        matches = False

        def probe(query):
            assert query.url().toString() == address + window.origin.probe_path
            assert query.attribute(QNetworkRequest.RedirectPolicyAttribute) == QNetworkRequest.ManualRedirectPolicy
            assert window.origin.port == port
            status, _, body = request(window.origin, window.origin.probe_path)
            reply = Mock()
            reply.error.return_value = QNetworkReply.NoError
            reply.attribute.return_value = status
            reply.readAll.return_value = body if matches else b'wrong-origin'
            reply.finished.connect.side_effect = lambda finish: QTimer.singleShot(0, finish)
            return reply

        monkeypatch.setattr(window.network, 'get', probe)
        window.retry.click()
        QTest.qWait(40)
        assert window.origin is None and '公网地址未连到' in window.status.text()
        assert not distribution.db.get(NATAPP_SETTINGS)
        matches = True
        window.retry.click()
        wait_for_qr()
        first_link, first_origin = window.url, window.origin
        assert address in distribution.db.get(NATAPP_SETTINGS)
        with pytest.raises(OSError):
            PickupServer(pickup, lambda: True, port=port)
        assert window.retry.isEnabled() and window.confirm.isEnabled()
        assert not distribution.last_dispatch(*context)
        window.retry.click()
        wait_for_qr()
        assert window.url != first_link and first_origin.stopped.is_set()
        assert request(window.origin, first_origin.prefix)[0] == 404
        window.origin.deadline = 0
        window.tick()
        assert window.retry.isEnabled() and not window.url and window.origin is None
        window.retry.click()
        wait_for_qr()
        origin = window.origin
        with monkeypatch.context() as patch:
            warning = Mock()
            patch.setattr('xhs_assistant.mobile_pickup_ui.QMessageBox.warning', warning)
            patch.setattr(distribution, 'confirm_pickup', Mock(side_effect=OSError('fixture save failure')))
            window.confirm.click()
            warning.assert_called_once()
            assert window.origin is origin and window.confirm.isEnabled()
            assert not distribution.last_dispatch(*context)
        window.confirm.click()
        assert window.delivery_confirmed and not window.confirm.isEnabled()
        assert window.result() == QDialog.Accepted
        assert window.origin is None and not window.url and origin.stopped.is_set()
        assert distribution.last_dispatch(*context)[account['id']][account['folder']]
    finally:
        window.reject()
    assert not Path(pickup.directory.name).exists()
    assert origin.stopped.is_set()


def test_managed_natapp_uses_local_config_and_stops_only_its_process(confirmed, monkeypatch, tmp_path):
    distribution, context, account, _ = confirmed
    pickup = distribution.prepare_pickup(*context, account)
    window = MobilePickupDialog(None, distribution, pickup)
    client = tmp_path / 'natapp.exe'
    client.touch()
    config = tmp_path / 'config.ini'
    config.write_text('[default]\nauthtoken=test-placeholder\n', encoding='ascii')
    window.client.setText(str(client))
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        window.port.setValue(listener.getsockname()[1])

    from xhs_assistant import mobile_pickup_ui
    process = Mock()
    process.state.return_value = mobile_pickup_ui.QProcess.Running
    process.readAllStandardOutput.side_effect = [
        b'older=http://older.natappfree.cc\ncurrent=http://new.natapp',
        b'free.cc\n',
    ]
    process_factory = Mock(return_value=process)
    process_factory.NotRunning = mobile_pickup_ui.QProcess.NotRunning
    process_factory.MergedChannels = mobile_pickup_ui.QProcess.MergedChannels
    monkeypatch.setattr(mobile_pickup_ui, 'QProcess', process_factory)
    check = Mock()
    monkeypatch.setattr(window, 'check_tunnel', check)
    try:
        window.start()
        process_factory.assert_not_called()
        monkeypatch.delenv('XHS_OFFLINE_SERVICES')
        window.start()
        process.start.assert_called_once_with(str(client), [f'-config={config}', '-log=stdout', '-loglevel=INFO'])
        window.read_tunnel_address(process)
        window.read_tunnel_address(process)
        window.tick()
        check.assert_called_once_with('http://new.natappfree.cc', window.port.value())
        origin = window.origin
        window.show()
        assert window.close()
        assert window.result() == QDialog.Rejected
        assert origin.stopped.is_set()
        assert not window.delivery_confirmed and not distribution.last_dispatch(*context)
    finally:
        window.cleanup()
    process.kill.assert_called_once()
    assert not Path(pickup.directory.name).exists()


def test_managed_mefrp_uses_single_toml_parses_ready_log_and_stops_process(confirmed, monkeypatch, tmp_path):
    distribution, context, account, _ = confirmed
    pickup = distribution.prepare_pickup(*context, account)
    window = MobilePickupDialog(None, distribution, pickup)
    client = tmp_path / 'mefrpc.exe'
    client.touch()
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    config = tmp_path / 'mefrpc_config_211218.toml'
    config.write_text(
        "\n".join([
            "serverAddr = '203.0.113.10'",
            "serverPort = 2333",
            "user = 'test-placeholder'",
            "[[proxies]]",
            "name = 'xhs'",
            "type = 'tcp'",
            "localIP = '127.0.0.1'",
            f"localPort = {port}",
            "remotePort = 53783",
        ]),
        encoding='utf-8',
    )
    window.client.setText(str(client))
    window.address.setText('http://old.example.com:50001')
    window.port.setValue(port)

    from xhs_assistant import mobile_pickup_ui
    ready_line = (
        '2026-11-29 10:18:04.871 [I] [run123] 启动 [tcp] 隧道 [xhs] 成功, '
        '您可以使用 [203.0.113.10:53783] 访问您的服务\n'
    ).encode('utf-8')
    split = len(ready_line) // 2
    process = Mock()
    process.state.return_value = mobile_pickup_ui.QProcess.Running
    process.readAllStandardOutput.side_effect = [ready_line[:split], ready_line[split:]]
    process_factory = Mock(return_value=process)
    process_factory.NotRunning = mobile_pickup_ui.QProcess.NotRunning
    process_factory.MergedChannels = mobile_pickup_ui.QProcess.MergedChannels
    monkeypatch.setattr(mobile_pickup_ui, 'QProcess', process_factory)
    check = Mock()
    monkeypatch.setattr(window, 'check_tunnel', check)
    try:
        monkeypatch.delenv('XHS_OFFLINE_SERVICES')
        window.start()
        process.start.assert_called_once_with(str(client), ['-c', str(config), '-n', '--disable-log-color'])
        assert window.fallback_address == 'http://203.0.113.10:53783'
        window.read_tunnel_address(process)
        assert not window.tunnel_ready
        window.read_tunnel_address(process)
        assert window.tunnel_ready
        window.tick()
        check.assert_called_once_with('http://203.0.113.10:53783', port)
        window.show()
        assert window.close()
        assert window.result() == QDialog.Rejected
    finally:
        window.cleanup()
    process.kill.assert_called_once()
    assert not Path(pickup.directory.name).exists()


@pytest.mark.parametrize('client_name', ['mefrpc.exe', 'frpc.exe'])
@pytest.mark.parametrize('user', ['', 'pickup-user'])
def test_managed_mefrp_allows_qr_when_local_proxy_blocks_high_port_probe(
        confirmed, monkeypatch, tmp_path, client_name, user):
    distribution, context, account, _ = confirmed
    pickup = distribution.prepare_pickup(*context, account)
    window = MobilePickupDialog(None, distribution, pickup)
    client = tmp_path / client_name
    client.touch()
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    (tmp_path / 'mefrpc_config_211218.toml').write_text(
        "\n".join([
            "serverAddr = '203.0.113.10'",
            "serverPort = 2333",
            f"user = '{user}'",
            "[[proxies]]",
            "name = 'other-proxy'",
            "localPort = 1",
            "remotePort = 50000",
            "[[proxies]]",
            "name = 'xhs'",
            "type = 'tcp'",
            "localIP = '127.0.0.1'",
            f"localPort = {port}",
            "remotePort = 53783",
        ]),
        encoding='utf-8',
    )
    window.client.setText(str(client))
    window.port.setValue(port)

    from xhs_assistant import mobile_pickup_ui
    process = Mock()
    process.state.return_value = mobile_pickup_ui.QProcess.Running

    def ready_log(name):
        if client_name == 'frpc.exe':
            return f'\x1b[32m[I] [run123] [{name}] start proxy success\x1b[0m\n'.encode()
        return (
            f'[I] [run123] 启动 [tcp] 隧道 [{name}] 成功, '
            '您可以使用 [203.0.113.10:53783] 访问您的服务\n'
        ).encode()

    process.readAllStandardOutput.side_effect = [
        ready_log('other-user.xhs'),
        ready_log(f'{user}.xhs' if user else 'xhs'),
    ]
    process_factory = Mock(return_value=process)
    process_factory.NotRunning = mobile_pickup_ui.QProcess.NotRunning
    process_factory.MergedChannels = mobile_pickup_ui.QProcess.MergedChannels
    monkeypatch.setattr(mobile_pickup_ui, 'QProcess', process_factory)

    def make_reply(err, status, body):
        reply = Mock()
        reply.error.return_value = err
        reply.attribute.return_value = status
        reply.readAll.return_value = body
        reply.finished.connect.side_effect = lambda finish: QTimer.singleShot(0, finish)
        return reply

    responses = [
        make_reply(QNetworkReply.RemoteHostClosedError, None, b''),
        make_reply(QNetworkReply.NoError, 200, b'wrong-origin'),
        make_reply(QNetworkReply.RemoteHostClosedError, None, b''),
        make_reply(QNetworkReply.RemoteHostClosedError, None, b''),
    ]
    monkeypatch.setattr(window.network, 'get', lambda _query: responses.pop(0))
    try:
        monkeypatch.delenv('XHS_OFFLINE_SERVICES')
        window.start()
        window.read_tunnel_address(process)
        assert not window.tunnel_ready
        window.read_tunnel_address(process)
        assert window.tunnel_ready
        old_reply = make_reply(QNetworkReply.RemoteHostClosedError, None, b'')
        window.probe = old_reply
        window.probe_transport_failures = 1
        window.checked_tunnel(old_reply, 'http://old.example.com:50001', port)
        assert not window.url and window.probe_transport_failures == 1
        window.probe_transport_failures = 0
        if client_name == 'frpc.exe':
            window.tunnel_started -= 2
        window.tick()
        QTest.qWait(30)
        assert not window.url and window.probe_transport_failures == 1
        window.tick()
        QTest.qWait(30)
        assert not window.url and window.probe_transport_failures == 0
        # Two consecutive transport-level errors after ME Frp ready log -> activates unverified QR.
        window.tick()
        QTest.qWait(30)
        assert not window.url and window.probe_transport_failures == 1
        window.tick()
        QTest.qWait(30)
        assert window.url.startswith('http://203.0.113.10:53783/note/')
        assert not window.qr.pixmap().isNull()
        assert window.probe_unverified
        assert '高位端口自检' in window.status.text()
        saved = distribution.db.get(NATAPP_SETTINGS)
        assert 'http://203.0.113.10:53783' in saved and client_name in saved
    finally:
        window.cleanup()


def test_managed_mefrp_rejects_port_mismatch_and_ambiguous_configs(confirmed, monkeypatch, tmp_path):
    distribution, context, account, _ = confirmed
    pickup = distribution.prepare_pickup(*context, account)
    window = MobilePickupDialog(None, distribution, pickup)
    client = tmp_path / 'mefrpc.exe'
    client.touch()
    window.client.setText(str(client))
    window.port.setValue(18765)

    from xhs_assistant import mobile_pickup_ui
    process_factory = Mock(side_effect=AssertionError('不应启动未通过校验的进程'))
    monkeypatch.setattr(mobile_pickup_ui, 'QProcess', process_factory)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES')
    try:
        cfg_a = tmp_path / 'a.toml'
        cfg_a.write_text("serverAddr='203.0.113.10'\n[[proxies]]\nlocalIP='127.0.0.1'\nlocalPort=18766\nremotePort=53783\n",
                         encoding='utf-8')
        window.start()
        assert '18766' in window.status.text() and '18765' in window.status.text()

        cfg_a.write_text("serverAddr='203.0.113.10'\n[[proxies]]\nlocalIP='192.168.1.2'\nlocalPort=18765\nremotePort=53783\n",
                         encoding='utf-8')
        window.start()
        assert '127.0.0.1' in window.status.text()

        cfg_a.write_text("serverAddr='203.0.113.10'\n[[proxies]]\nlocalPort=18765\nremotePort=70000\n",
                         encoding='utf-8')
        window.start()
        assert '远程端口须在 1 到 65535 之间' in window.status.text()

        cfg_b = tmp_path / 'b.toml'
        cfg_b.write_text("serverAddr='203.0.113.10'\n", encoding='utf-8')
        window.start()
        assert '多个 .toml 配置文件' in window.status.text()
    finally:
        window.cleanup()
