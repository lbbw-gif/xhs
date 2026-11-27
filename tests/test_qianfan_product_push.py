import json
import os
from pathlib import Path
import socket
import sys
from uuid import uuid4

import pytest
from PIL import Image
from PySide6.QtGui import QPixmap
from playwright.sync_api import expect, sync_playwright

from offline_browser import OfflineBrowser, launch_offline
from test_codex_formal import fake, wait
from test_codex_queue import pump
from test_production_ui import settle
from xhs_assistant import qianfan_edge as edge
from xhs_assistant import qianfan_products
from xhs_assistant.app import MainWindow
from xhs_assistant.codex_queue import CodexQueue
from xhs_assistant.codex_runtime import CodexRuntime, settings
from xhs_assistant.importers import Candidate, ImageInput
from xhs_assistant.library import Library, sha
from xhs_assistant.production import Production
from xhs_assistant.product_widgets import PRODUCT_ROLE
from xhs_assistant.qianfan_products import gallery, push, push_receipt, selected
from xhs_assistant.storage import Runtime


@pytest.fixture
def sample(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    library = Library(runtime)
    track = library.save_track('测试耳饰')
    images = {}
    for number, color in enumerate(('red', 'blue', 'green', 'yellow', 'purple'), 1):
        image = tmp_path / f'material-{number}.jpg'
        Image.new('RGB', (32, 48), color).save(image)
        images[image.stem] = image
    source = ImageInput(str(images['material-1']))
    library.import_items(track, [Candidate(
        'note', 'sample', '试用耳饰', '这是一篇测试文案。', images=[source], source_key='sample', fingerprint='v1')])
    product = {'id': 'a' * 24, 'name': '测试商品', 'images': list(images)}
    downloads = []

    def fetch(material, path):
        downloads.append(material)
        path.write_bytes(images[material].read_bytes())

    yield library, track, images, product, downloads, fetch
    runtime.close()


def test_retry_and_reuse_existing_product_without_replacing_references(sample):
    library, track, images, product, downloads, fetch = sample
    key = library.save_product(track, product['id'], '手工商品', specs='2 cm',
                               images=[ImageInput(str(images['material-1'])), ImageInput(str(images['material-3']))])
    request_id = uuid4().hex

    def interrupted(material, path):
        if material == 'material-2':
            raise OSError('synthetic interruption')
        fetch(material, path)

    with pytest.raises(ValueError, match='还有 1 张'):
        push(library, track, request_id, product, fetch=interrupted)
    assert not library.query('SELECT id FROM drafts')
    receipt = push(library, track, request_id, product, fetch=fetch)
    assert receipt == {'track_id': track, 'product_id': key}
    assert downloads == ['material-1', 'material-3', 'material-4', 'material-5', 'material-2']
    assert push(library, track, request_id, product, fetch=fetch) == receipt
    assert not library.query('SELECT id FROM drafts')
    assert not library.query('SELECT id FROM production_plans')
    assert [row['asset'] for row in gallery(library, key)] == [sha(image) for image in images.values()]
    previous, = library.list_products(track)
    assert previous['name'] == '手工商品' and previous['specs'] == '2 cm'
    assert json.loads(previous['images']) == [sha(images[key]) for key in ('material-1', 'material-3')]


def test_schema_upgrade_keeps_legacy_push_receipts_and_their_tasks(sample):
    library, track, _, product, downloads, fetch = sample
    key = library.save_product(track, product['id'], '旧商品')
    production = Production(library)
    draft, = production.create_plan(production.preview(track, key, 'boost', None, 1))
    request_id = uuid4().hex
    orphaned_request_id = uuid4().hex

    def use_legacy_schema(c):
        c.execute('DROP TABLE qianfan_product_receipts')
        c.execute('INSERT INTO qianfan_product_pushes VALUES (?,?,?)', (request_id, draft, track))
        c.execute('INSERT INTO qianfan_product_pushes VALUES (?,?,?)', (orphaned_request_id, uuid4().hex, track))
        c.execute('PRAGMA user_version=24')

    library.db.submit(use_legacy_schema).result()
    root = library.root
    library.runtime.close()
    with_legacy_receipt = Runtime(root)
    try:
        reopened = Library(with_legacy_receipt)
        assert push_receipt(reopened, request_id) == {'track_id': track, 'product_id': key}
        assert push(reopened, track, request_id, product, fetch=fetch)['product_id'] == key
        assert not downloads
        assert reopened.query('SELECT id FROM drafts') == [{'id': draft}]
        assert list((root / 'backups').glob('before-v*.sqlite3'))
        assert push_receipt(reopened, orphaned_request_id) is None
        assert not reopened.query('SELECT id FROM qianfan_product_receipts WHERE id=?', (orphaned_request_id,))

        # An earlier v25 build may already have materialized the orphan with a NULL product ID.
        reopened.db.submit(lambda c: c.execute('INSERT INTO qianfan_product_receipts VALUES (?,?,NULL)',
                                               (orphaned_request_id, track))).result()
        assert push(reopened, track, orphaned_request_id, product, fetch=fetch)['product_id'] == key
        assert downloads == product['images']
    finally:
        with_legacy_receipt.close()


def test_native_product_request_honors_binding_and_waits_for_receipt(tmp_path, monkeypatch):
    extension, binding = 'a' * 32, 'b' * 32
    key = uuid4().hex
    inbox = edge.product_inbox(tmp_path, extension, binding)
    edge.write_json(inbox / 'ready.json', {'store': '测试店铺', 'target': 'test-target'})
    product = {'id': 'a' * 24, 'name': '耳饰', 'images': ['material-1'], 'published_count': 123}
    message = dict(method='push_product', id=key, store='测试店铺', product=product)
    assert edge.request(tmp_path, extension, 'c' * 32, message)['state'] == 'unavailable'
    assert edge.request(tmp_path, extension, binding, {**message, 'store': '另一店铺'})['state'] == 'failed'
    assert edge.request(tmp_path, extension, binding, message) == {'state': 'queued'}
    queued = json.loads((inbox / f'{key}.request').read_text(encoding='utf-8'))
    assert set(queued['product']) == {'id', 'name', 'images'}
    assert edge.request(tmp_path, extension, binding, {'method': 'push_status', 'id': key}) == {'state': 'queued'}
    edge.write_json(inbox / f'{key}.result', {'state': 'done', 'product_id': 'test-product'})
    assert edge.request(tmp_path, extension, binding, message)['state'] == 'done'
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    edge.write_json(tmp_path / 'native-host.json', {'path': 'other.exe', 'allowed_origins': [f'chrome-extension://{extension}/']})
    assert edge.request(tmp_path, extension, binding, {'method': 'push_store'})['state'] == 'unavailable'
    edge.write_json(tmp_path / 'native-host.json', {'path': sys.executable, 'allowed_origins': [f'chrome-extension://{extension}/']})
    assert edge.request(tmp_path, extension, binding, {'method': 'push_store'})['state'] == 'unavailable'
    edge.write_json(inbox / 'ready.json', {'store': '测试店铺', 'target': 'test-target', 'program': sys.executable})
    assert edge.request(tmp_path, extension, binding, {'method': 'push_store'})['state'] == 'ready'


def test_status_preserves_slow_requests_and_reads_receipt_after_queue_drains(tmp_path, monkeypatch):
    extension, binding, key = 'a' * 32, 'b' * 32, uuid4().hex
    inbox = edge.product_inbox(tmp_path, extension, binding)
    pending = inbox / f'{key}.request'
    receipt = pending.with_suffix('.result')
    message = {'method': 'push_status', 'id': key}
    assert edge.request(tmp_path, extension, binding, message)['state'] == 'unknown'
    edge.write_json(pending, {})
    os.utime(pending, (edge.epoch() - 601,) * 2)
    assert edge.request(tmp_path, extension, binding, message) == {'state': 'queued'}

    original_is_file = Path.is_file
    done = {'state': 'done', 'product_id': 'test-product'}

    def drain(path):
        if path == pending:
            edge.write_json(receipt, done)
            pending.unlink()
        return original_is_file(path)

    monkeypatch.setattr(Path, 'is_file', drain)
    assert edge.request(tmp_path, extension, binding, message) == done


@pytest.mark.parametrize('scenario', ['current-track', 'other-track', 'empty-library'])
def test_desktop_push_selects_received_product_without_creating_tasks(sample, tmp_path, monkeypatch, scenario):
    library, track, images, product, _, fetch = sample
    current_track = track
    if scenario == 'empty-library':
        library = Library(Runtime(tmp_path / 'empty'))
        current_track = track = None
    else:
        library.save_product(track, 'current-selection', '原本选择的商品')
        if scenario == 'other-track':
            track = library.save_track('另一个赛道')
            library.save_product(track, product['id'], product['name'])
            remembered = library.save_product(track, 'previous-selection', '其他赛道原本选择的商品')
            library.db.set('last_content_product:' + track, remembered)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES')
    mailbox = tmp_path / 'mailbox'
    monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
    monkeypatch.setattr(qianfan_products, 'push',
                        lambda lib, target, key, data: push(lib, target, key, data, fetch=fetch))
    extension, binding = 'a' * 32, 'b' * 32
    library.db.set('qianfan_edge', json.dumps(dict(store='测试店铺', extension=extension, binding=binding)))
    window = MainWindow(library.runtime)
    host = window.library
    try:
        settle(host)
        if current_track is not None:
            host.tracks.setCurrentIndex(host.tracks.findData(current_track))
            settle(host)
        assert host.current_track() == current_track
        selected_before_push = host.production.products.currentData()
        host.qianfan.poll_products()
        key = uuid4().hex
        message = dict(method='push_product', id=key, store='测试店铺', product=product)
        assert edge.request(mailbox, extension, binding, message) == {'state': 'queued'}
        inbox = edge.product_inbox(mailbox, extension, binding)
        request_path = inbox / f'{key}.request'
        envelope = json.loads(request_path.read_text(encoding='utf-8'))
        host.qianfan.poll_products()
        settle(host)
        receipt = edge.request(mailbox, extension, binding, {'method': 'push_status', 'id': key})
        if track is not None:
            assert host.current_track() == track
        saved, = (row for row in library.list_products(host.current_track()) if row['external_id'] == product['id'])
        assert receipt == {'state': 'done', 'product_id': saved['id']}
        assert host.production.products.currentData() == saved['id'] != selected_before_push
        assert library.db.get('last_content_product:' + host.current_track()) == saved['id']
        assert host.production.tasks.count() == 0
        assert not library.query('SELECT id FROM drafts')
        previews = host.production.products.currentData(PRODUCT_ROLE)['paths']
        assert len(previews) == len(images) and not QPixmap(previews[0]).isNull()
        if scenario == 'empty-library':
            assert host.tracks.currentText() == '默认'
        row = next(i for i in range(host.product_list.count())
                   if host.product_list.item(i).data(PRODUCT_ROLE)['external_id'] == product['id'])
        host.product_list.setCurrentRow(row)
        assert host.product_gallery.count() == len(images)
        if scenario == 'current-track':
            # A restart can leave the request after the product receipt commits to the database.
            result_path = inbox / f'{key}.result'
            result_path.unlink()
            edge.write_json(request_path, envelope)
            os.utime(request_path, (edge.epoch() - 601,) * 2)
            host.qianfan.poll_products()
            assert edge.request(mailbox, extension, binding, {'method': 'push_status', 'id': key}) == receipt

            library.delete_product(track, receipt['product_id'])
            os.utime(result_path, (edge.epoch() - 86401,) * 2)
            host.qianfan.poll_products()
            assert edge.request(mailbox, extension, binding, message) == {'state': 'queued'}
            host.qianfan.poll_products()
            settle(host)
            replacement, = (row for row in library.list_products(track) if row['external_id'] == product['id'])
            assert replacement['id'] != receipt['product_id'] and replacement['external_id'] == product['id']
            assert edge.request(mailbox, extension, binding, {'method': 'push_status', 'id': key}) == {
                'state': 'done', 'product_id': replacement['id']}
            assert push_receipt(library, key) == {'track_id': track, 'product_id': replacement['id']}
            assert host.production.products.currentData() == replacement['id']
            assert len(gallery(library, replacement['id'])) == len(images)
            assert not library.query('SELECT id FROM drafts')
    finally:
        window.close()
        host.close_service()


def test_shelf_button_requires_one_checked_product_and_uses_list_response(offline_test_boundary):
    url = 'https://ark.xiaohongshu.com/app-item/list/shelf'
    api = 'https://ark.xiaohongshu.com/api/edith/product/search_item_v2'
    key = 'a' * 24
    materials = ['material-1', 'material-2']
    payload = {'data': {'items': [{'item_id': key, 'item_name': '测试商品', 'product_note_num': 6,
        'images': [{'material_id': material, 'link': f'https://qimg.xiaohongshu.com/material_space/{material}'}
                   for material in materials]}]}}
    html = f'''<header><a id="datacenter-navigation-entry">千帆数据</a><div>店铺分</div>
      <div id="current-store">另一店铺</div></header>
      <div>测试店铺</div><button>导出查询结果</button><table><tbody>
      <tr><td><input type="checkbox"></td><td class="product-info-cell">商品ID: {key}</td></tr>
      <tr><td><input type="checkbox"></td><td class="product-info-cell">商品ID: {'b' * 24}</td></tr>
      </tbody></table><script>window.loaded = fetch({json.dumps(api)})</script>'''
    extension = Path(__file__).resolve().parents[1] / 'edge-qianfan'
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(pw, offline_test_boundary,
            Path('C:/Program Files/Google/Chrome/Application/chrome.exe'), proxy.getsockname()[1])
        try:
            context = OfflineBrowser(browser).new_context()
            context.route(url, lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
            context.route(api, lambda route: route.fulfill(json=payload))
            page = context.new_page()
            page.add_init_script('''window.sent = [];
              window.chrome.runtime = {sendMessage: async message => {
                window.sent.push(message);
                if (message.method === 'push_store') return {state: 'ready', store: '测试店铺'};
                if (message.method === 'push_status') return {state: message.id === 'fixture-id' ? 'done' : 'failed'};
                if (!localStorage.getItem('firstAttempt')) {
                  localStorage.setItem('firstAttempt', 'yes');
                  return {state: 'unknown'};
                }
                return {state: 'queued', id: 'fixture-id'};
              }};
              Object.defineProperty(window.chrome, 'storage', {get() {
                throw new Error('Access to storage is not allowed from this context.');
              }});''')
            page.add_init_script(path=extension / 'shelf-response.js')
            page.add_init_script(path=extension / 'shelf.js')
            page.goto(url)
            button = page.get_by_role('button', name='推送到小红书助手')
            expect(button).to_be_disabled()
            checked = page.get_by_role('checkbox')
            checked.first.check()
            expect(button).to_be_enabled()
            checked.last.check()
            expect(button).to_be_disabled()
            checked.last.uncheck()
            expect(button).to_be_enabled()
            button.evaluate('button => button.click()')
            assert page.evaluate('window.sent.length') == 0
            button.click()
            expect(page.get_by_role('status')).to_have_text('当前千帆店铺与助手绑定的店铺不一致。')
            assert page.evaluate('window.sent.length') == 1
            page.locator('#current-store').evaluate("element => element.textContent = '测试店铺'")
            button.click()
            expect(page.get_by_role('status')).to_have_text('助手仍在处理，再次推送可检查结果。')
            page.reload()
            checked.first.check()
            page.locator('#current-store').evaluate("element => element.textContent = '测试店铺'")
            button.click()
            expect(page.get_by_role('status')).to_have_text('已推送，商品已入库')
            message = page.evaluate('window.sent[1]')
            assert message['product'] == {'id': key, 'name': '测试商品', 'images': materials}
            assert 'id' not in message
            assert page.evaluate('window.sent[2]') == {
                'method': 'push_status', 'id': 'fixture-id', 'store': '测试店铺', 'productId': key}
        finally:
            browser.close()


@pytest.mark.parametrize('bulk', [False, True])
def test_first_ai_turn_selects_once_and_only_selected_images_are_reattached(sample, tmp_path, bulk):
    library, track, images, product, downloads, fetch = sample
    receipt = push(library, track, uuid4().hex, product, fetch=fetch)
    original, generated = fake(tmp_path)
    script = tmp_path / 'choose.py'
    script.write_text('''
import json, sys
from pathlib import Path
directory = Path(sys.argv[1])
payload = json.loads((directory / 'request.json').read_text(encoding='utf-8'))
result = {k: payload[k] for k in ('batch_id', 'round_id', 'request_sha256', 'kind', 'slot_id')}
result.update(product_images=[3], wearing_image=5, visual_observations=['fixture']*5)
(directory / 'result.json').write_text(json.dumps(result), encoding='utf-8')
print(json.dumps(dict(type='thread.started', thread_id=sys.argv[2])))
print(json.dumps(dict(type='turn.completed')))
''', encoding='utf-8')

    session_ids, copy_started = {}, []
    overlap_on_second = []
    def launch(args, directory, payload, session):
        group = jobs.shared_session(payload['batch_id'])['group_id']
        session = session or session_ids.setdefault(group, str(uuid4()))
        if payload['kind'] == 'reference':
            assert payload['target'] is None and len(payload['references']) == 5
            return [sys.executable, str(script), str(directory), session]
        assert [item['sha256'] for item in payload['references']] == [
            sha(images['material-3']), sha(images['material-5'])]
        if bulk:
            if len(copy_started) == 1:
                overlap_on_second.append(any(worker.record and worker.record['batch_id']==copy_started[0]
                                             for worker in queue.active))
            copy_started.append(payload['batch_id'])
        return original(args, directory, payload, session)

    runner = CodexRuntime(library, command_override=launch, generated_root=generated)
    jobs = runner.jobs
    keys = jobs.production.create_plan(jobs.production.preview(track, receipt['product_id'], 'boost', None, 3 if bulk else 1))
    if bulk:
        queue = CodexQueue(runner, None)
        try:
            queue.submit(jobs.production.list_drafts(track), 'copy', ['title'])
            queue.dispatch()
            assert len(queue.active) == 1 and queue.reference_draft
            pump(lambda: not queue.pending)
            assert [item['state'] for item in queue.items] == ['succeeded'] * 3
            assert overlap_on_second == [True]
            assert sum(row['kind']=='reference' for item in queue.items for row in jobs.rounds(item['batch'])) == 1
            assert len(session_ids) == 2
        finally:
            queue.shutdown()
        return
    draft, = keys
    batch = jobs.prepare(track, draft, settings(library))
    runner.start(batch['id'], 'copy')
    wait(runner)
    assert [(row['kind'], row['state']) for row in jobs.rounds(batch['id'])] == [
        ('reference', 'succeeded'), ('copy', 'succeeded')]
    assert [item['role'] for item in selected(library, receipt['product_id'])] == ['product', 'wearing']
    jobs.adopt_copy(batch['id'], jobs.copies(batch['id'])[0]['id'])
    slot = jobs.production.detail(track, draft)['slots'][0]['id']
    runner.start(batch['id'], 'image', slot=slot)
    wait(runner)
    assert jobs.rounds(batch['id'])[-1]['state'] == 'succeeded'
    assert len(downloads) == 5
    runner.shutdown()


def test_source_native_host_bridge_registration_and_stdio_roundtrip(tmp_path, monkeypatch):
    import struct
    import subprocess
    import winreg
    from contextlib import contextmanager

    extension = 'a' * 32
    binding = 'b' * 32
    monkeypatch.setattr(edge, 'mailbox', lambda: tmp_path)
    monkeypatch.setattr(sys, 'frozen', False, raising=False)

    recorded_reg = {}

    @contextmanager
    def fake_create_key(root_key, sub_key):
        recorded_reg['sub_key'] = sub_key
        yield object()

    monkeypatch.setattr(winreg, 'CreateKey', fake_create_key)
    monkeypatch.setattr(winreg, 'SetValueEx', lambda k, name, r, t, val: recorded_reg.__setitem__('value', val))

    edge.register(extension)
    cmd_path = tmp_path / 'native-host.cmd'
    manifest_path = tmp_path / 'native-host.json'
    assert cmd_path.is_file()
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    assert manifest['path'] == str(cmd_path)
    assert manifest['allowed_origins'] == [f'chrome-extension://{extension}/']
    assert recorded_reg['value'] == str(manifest_path)
    assert edge.owns_product_bridge(tmp_path, extension) is True

    inbox = edge.product_inbox(tmp_path, extension, binding)
    edge.write_json(inbox / 'ready.json', {
        'store': '测试店铺',
        'target': 'test-target',
        'program': edge.bridge_program(tmp_path),
    })
    assert edge.request(tmp_path, extension, binding, {'method': 'push_store'})['state'] == 'ready'

    edge.write_json(inbox / 'ready.json', {
        'store': '测试店铺',
        'target': 'test-target',
        'program': 'other.exe',
    })
    assert edge.request(tmp_path, extension, binding, {'method': 'push_store'})['state'] == 'unavailable'

    body = json.dumps({'extension': extension, 'binding': binding, 'method': 'ad_next'}).encode('utf-8')
    framed = struct.pack('<I', len(body)) + body
    proc = subprocess.run(
        [str(cmd_path), f'chrome-extension://{extension}/'],
        input=framed,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr.decode('utf-8', errors='replace')
    assert len(proc.stdout) >= 4
    out_len = struct.unpack('<I', proc.stdout[:4])[0]
    assert len(proc.stdout) == 4 + out_len
    assert json.loads(proc.stdout[4:].decode('utf-8')) == {}
