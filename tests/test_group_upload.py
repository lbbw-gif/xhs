"""Actual isolated DOM uploads: no user profile, network or publication."""
from io import BytesIO
import time

from PIL import Image
import pytest

from test_xhs_page import chromium, page
from xhs_assistant.browser_fill import FillError
from xhs_assistant.integrations.image_upload import ImageUpload
from xhs_assistant.integrations.xhs_page import XhsPage, read_account


def files(count=3):
    result = []
    for i in range(count):
        data = BytesIO()
        Image.new('RGB', (24, 32), (i * 13, 100, 150)).save(data, format='PNG')
        result.append(dict(name=f'{i:02d}.png', mimeType='image/png', buffer=data.getvalue()))
    return result


def uploader(page):
    adapter = XhsPage(page, page, read_account(page))
    return ImageUpload(page, adapter.guard)


def simulate(page, mode='normal'):
    page.evaluate('''mode => {
        window.selections = []; window.completed = [];
        document.querySelector('input[type=file]').onchange = e => {
            const files = Array.from(e.target.files);
            selections.push(files.map(f => f.name));
            const append = (file, i) => {
                const div = document.createElement('div'); div.className = 'img-container';
                const img = document.createElement('img'); img.className = 'img preview';
                img.src = URL.createObjectURL(file); div.append(img); images.append(div);
                if(mode === 'failed' && i === 1) {div.append('上传失败'); return;}
                if(mode === 'pending' || mode === 'stop') return;
                const finish = () => {
                    const edit = document.createElement('button'); edit.className = 'edit-btn';
                    div.append(edit); completed.push(i);
                };
                if(mode === 'reversed-completion') setTimeout(finish, (files.length-i)*100);
                else finish();
            };
            if(mode === 'missing') files.pop();
            if(mode === 'wrong-order') files.reverse();
            if(mode === 'duplicate') files[1] = files[0];
            if(mode === 'extra') files.push(files[0]);
            files.forEach(append);
        };
    }''', mode)


@pytest.mark.parametrize('count', [1, 3, 18])
def test_one_selection_complete_ordered_group(page, count):
    simulate(page)
    batch = files(count)
    uploader(page).upload(batch, timeout=5, quiet=.05)
    assert page.evaluate('selections') == [[f['name'] for f in batch]]
    assert page.locator('.edit-btn').count() == count
    assert page.evaluate('window.submitted === true') is False


def test_reversed_completion_keeps_selection_order(page):
    simulate(page, 'reversed-completion')
    uploader(page).upload(files(), timeout=5, quiet=.05)
    assert page.evaluate('completed') == [2, 1, 0]
    assert len(page.evaluate('selections')) == 1


@pytest.mark.parametrize('mode,message', [
    ('wrong-order', '内容或顺序'), ('duplicate', '内容或顺序'),
    ('extra', '数量超过'), ('failed', '上传失败'),
    ('missing', '超时'), ('pending', '超时')])
def test_bad_group_preserved_without_retry(page, mode, message):
    simulate(page, mode)
    with pytest.raises(FillError, match=message):
        uploader(page).upload(files(), timeout=.9, quiet=.05)
    assert len(page.evaluate('selections')) == 1
    assert page.locator('.img-container').count() > 0
    assert page.evaluate('window.submitted === true') is False


@pytest.mark.parametrize('mutation', [
    "document.querySelector('input[type=file]').removeAttribute('multiple')",
    "document.querySelector('input[type=file]').disabled=true",
    "document.querySelector('input[placeholder]').value='已有标题'",
    "document.querySelector('.tiptap').innerText='已有正文'",
    "images.innerHTML='<div class=img-container>正在上传</div>'",
])
def test_preexisting_content_or_unavailable_control_never_submits(page, mutation):
    simulate(page)
    page.evaluate(mutation)
    with pytest.raises(FillError): uploader(page).upload(files())
    assert page.evaluate('selections') == []


def test_stop_while_waiting_retains_partial_upload(page):
    simulate(page, 'stop')
    worker = uploader(page)
    original = worker.guard
    checks = []
    def stop(stage):
        original(stage)
        if stage.startswith('整组图片已就绪'):
            checks.append(time.monotonic())
            if len(checks) == 2: raise FillError('用户停止')
    worker.guard = stop
    with pytest.raises(FillError, match='用户停止'): worker.upload(files())
    assert checks[1] - checks[0] < 2
    assert page.locator('.img-container').count() == 3
    assert len(page.evaluate('selections')) == 1


@pytest.mark.parametrize('mode', ['stop', 'timeout', 'failed', 'reorder'])
def test_hash_readback_is_bounded_cancelable_and_cleans_up(page, mode):
    simulate(page)
    if mode in ('stop', 'timeout'):
        page.evaluate('''() => {
            const original = window.fetch;
            window.fetch = (url, ...args) => String(url).startsWith('blob:')
                ? new Promise(()=>{}) : original(url, ...args);
        }''')
    if mode == 'failed':
        page.evaluate('''() => {
            const original = window.fetch;
            window.fetch = (url, ...args) => String(url).startsWith('blob:')
                ? Promise.reject(new Error('Cookie: secret-token')) : original(url, ...args);
        }''')
    worker = uploader(page)
    original = worker.guard
    def checkpoint(stage):
        original(stage)
        if stage.startswith('核对整组'):
            if mode == 'stop': raise FillError('用户停止')
            if mode == 'reorder': page.evaluate('images.prepend(images.lastElementChild)')
    worker.guard = checkpoint
    with pytest.raises(FillError) as exc:
        worker.upload(files(), timeout=.9, quiet=.05)
    assert 'secret-token' not in str(exc.value)
    assert page.evaluate("Object.keys(window).filter(k=>k.startsWith('__xhsImageHash_'))") == []
    assert len(page.evaluate('selections')) == 1


def test_account_changed_during_wait_stops(page):
    simulate(page, 'pending')
    page.locator('input[type=file]').evaluate('''e=>e.addEventListener('change',()=>{
        document.querySelector('.name-box').innerText='另一账号';
    })''')
    with pytest.raises(FillError, match='账号已变化'): uploader(page).upload(files())
    assert len(page.evaluate('selections')) == 1


@pytest.mark.parametrize('batch', [[], files(19), [dict(name='empty.png', buffer=b'')]])
def test_invalid_group_rejected_before_selection(page, batch):
    simulate(page)
    with pytest.raises(FillError): uploader(page).upload(batch)
    assert page.evaluate('selections') == []


def test_oversized_last_image_blocks_entire_group(page, monkeypatch):
    from xhs_assistant.integrations import image_upload
    simulate(page)
    batch = files()
    monkeypatch.setattr(image_upload, 'MAX_IMAGE_BYTES', max(len(f['buffer']) for f in batch))
    batch[-1]['buffer'] += b'too large'
    with pytest.raises(FillError, match='第 3 张'): uploader(page).upload(batch)
    assert page.evaluate('selections') == []


def test_submission_error_after_selection_is_not_retried_or_exposed(page, monkeypatch):
    simulate(page)
    locator_type = type(page.locator('input[type=file]'))
    original = locator_type.set_input_files
    def uncertain(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise RuntimeError('Cookie: secret-token')
    monkeypatch.setattr(locator_type, 'set_input_files', uncertain)
    with pytest.raises(FillError, match='可能已有部分图片') as exc:
        uploader(page).upload(files())
    assert 'secret-token' not in str(exc.value)
    assert len(page.evaluate('selections')) == 1
    assert page.locator('.img-container').count() == 3


def test_group_over_50_mib_uses_one_native_path_selection_and_cleans_snapshots(page, monkeypatch):
    from pathlib import Path
    from playwright.sync_api import Error
    simulate(page)
    batch = []
    for i in range(3):
        data = BytesIO()
        Image.new('RGB', (2048, 3072), (i*70, 100, 150)).save(data, format='PNG', compress_level=0)
        batch.append(dict(name=f'{i:02d}.png', mimeType='image/png', buffer=data.getvalue()))
    assert sum(len(f['buffer']) for f in batch) > 50*1024**2
    assert all(len(f['buffer']) < 32*1024**2 for f in batch)
    with pytest.raises(Error, match='50Mb'):
        page.locator('input[type=file]').set_input_files(batch)
    assert page.evaluate('selections') == []
    locator_type = type(page.locator('input[type=file]'))
    original = locator_type.set_input_files
    submitted = []
    def capture(self, paths, **kwargs):
        assert all(isinstance(p, str) and Path(p).is_file() for p in paths)
        submitted.append(paths)
        return original(self, paths, **kwargs)
    monkeypatch.setattr(locator_type, 'set_input_files', capture)
    uploader(page).upload(batch, timeout=20, quiet=.05)
    assert page.evaluate('selections') == [[f['name'] for f in batch]]
    assert len(submitted) == 1
    assert all(Path(p).exists() for p in submitted[0])
    assert XhsPage(page, page, read_account(page)).image_hashes() == [
        __import__('hashlib').sha256(f['buffer']).hexdigest() for f in batch]
    page.close()
    assert all(not Path(p).exists() for p in submitted[0])


def test_failed_submission_cleans_only_its_snapshot_files(page, monkeypatch):
    from pathlib import Path
    simulate(page)
    captured = []
    def fail(self, paths, **kwargs):
        captured.extend(paths)
        assert all(Path(p).is_file() for p in paths)
        raise RuntimeError('submission failed')
    monkeypatch.setattr(type(page.locator('input[type=file]')), 'set_input_files', fail)
    with pytest.raises(FillError, match='提交未完成'): uploader(page).upload(files())
    assert captured and all(Path(p).exists() for p in captured)
    assert page.evaluate('selections') == []
    page.close()
    assert all(not Path(p).exists() for p in captured)


def test_native_assets_remain_readable_and_unchanged_after_upload(page, tmp_path):
    simulate(page)
    batch = files()
    for f in batch:
        path = tmp_path / f['name']; path.write_bytes(f['buffer'])
        f['source_path'] = str(path)
    uploader(page).upload(batch, timeout=5, quiet=.05)
    assert XhsPage(page, page, read_account(page)).image_hashes() == [
        __import__('hashlib').sha256(f['buffer']).hexdigest() for f in batch]
    page.close()
    assert all((tmp_path/f['name']).read_bytes() == f['buffer'] for f in batch)


def test_changed_source_asset_blocks_entire_group(page, tmp_path):
    simulate(page)
    batch = files()
    for f in batch:
        path = tmp_path / f['name']; path.write_bytes(f['buffer'])
        f['source_path'] = str(path)
    (tmp_path/batch[-1]['name']).write_bytes(b'changed')
    with pytest.raises(FillError, match='素材内容已变化'): uploader(page).upload(batch)
    assert page.evaluate('selections') == []


def test_oversized_last_image_blocks_entire_group(page, monkeypatch):
    from xhs_assistant.integrations import image_upload
    simulate(page)
    batch = files()
    monkeypatch.setattr(image_upload, 'MAX_IMAGE_BYTES', max(len(f['buffer']) for f in batch))
    batch[-1]['buffer'] += b'too large'
    with pytest.raises(FillError, match='第 3 张'): uploader(page).upload(batch)
    assert page.evaluate('selections') == []


def test_submission_error_after_selection_is_not_retried_or_exposed(page, monkeypatch):
    simulate(page)
    locator_type = type(page.locator('input[type=file]'))
    original = locator_type.set_input_files
    def uncertain(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise RuntimeError('Cookie: secret-token')
    monkeypatch.setattr(locator_type, 'set_input_files', uncertain)
    with pytest.raises(FillError, match='可能已有部分图片') as exc:
        uploader(page).upload(files())
    assert 'secret-token' not in str(exc.value)
    assert len(page.evaluate('selections')) == 1
    assert page.locator('.img-container').count() == 3
