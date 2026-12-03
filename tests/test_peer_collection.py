"""Offline automated tests for peer note collection backend, thumbnails, bridge, extension scripts, and UI."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
from io import BytesIO
from threading import Event
from time import monotonic
import json
import os
from pathlib import Path
import sqlite3
from urllib.error import HTTPError

import pytest
from openpyxl import load_workbook
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from tests.test_library_ui import APP, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.library import Library
from xhs_assistant.navigation_ui import GROUPS
from xhs_assistant.peer_collection import (
    SOURCES,
    PeerCollection,
    export_notes_excel,
    install_export_status,
)
from xhs_assistant import qianfan_edge as edge
from xhs_assistant import peer_collection as peer_module
from xhs_assistant.storage import Runtime


def _fake_jpeg_bytes(color=(180, 120, 140)):
    buf = BytesIO()
    Image.new('RGB', (120, 160), color=color).save(buf, format='JPEG', quality=85)
    return buf.getvalue()


def _note_item(suffix, title, *, rank=1, note_type=1, author='同行作者', cover=True):
    note_id = f'{suffix:0>24}'
    token = f'ABtoken_{suffix}'
    return {
        'noteId': note_id,
        'title': title,
        'xsecToken': token,
        'url': f'https://www.xiaohongshu.com/discovery/item/{note_id}?xsec_token={token}&xsec_source=pc_trdark',
        'coverUrl': f'http://ci.xiaohongshu.com/fake_{suffix}?imageView2/2/w/270/format/jpg' if cover else '',
        'rank': rank,
        'noteType': note_type,
        'author': author,
        'publishTime': '2026-11-30',
    }


def test_peer_collection_dedup_thumbnails_dismiss_and_excel_export(tmp_path):
    rt = Runtime(tmp_path / 'data')
    try:
        lib = Library(rt)
        track_a = lib.save_track('耳饰')
        track_b = lib.save_track('项链')
        svc = PeerCollection(lib)

        first = svc.record_result(
            track_a,
            'note_creation',
            {
                'state': 'complete',
                'pageCount': 10,
                'filters': {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '热销榜'},
                'items': [
                    _note_item('a1', '复古珍珠耳环', rank=1),
                    _note_item('a2', '极简银色耳圈', rank=2),
                    _note_item('a2', '极简银色耳圈重复', rank=3),  # within-batch dup
                ],
            },
            collected_at='2026-12-01T10:00:00+08:00',
        )
        assert first['scanned'] == 3
        assert first['added'] == 2
        assert first['skipped'] == 1
        assert len(first['new_rows']) == 2
        assert first['filter_summary'] == '同行商笔 · 图文 · 热销榜'

        # Download thumbnails via offline fake fetcher -> saved under peer-thumbs/ and ignored by audit_assets
        jpeg_bytes = _fake_jpeg_bytes()
        dl = svc.download_thumbnails(track_a, first['new_rows'], fetcher=lambda url: jpeg_bytes)
        assert dl == {'total': 2, 'downloaded': 2, 'failed': 0}
        assert lib.audit_assets() == {'damaged': [], 'unregistered': []}

        notes_a = svc.list_notes(track_a)
        assert len(notes_a) == 2
        thumb_paths = [svc.resolve_thumbnail(r['cover_path']) for r in notes_a]
        assert all(p is not None and p.is_file() for p in thumb_paths)

        # Re-collecting in same track where an earlier row had empty cover_url backfills cover_url without duplicating
        no_cover = svc.record_result(
            track_a,
            'note_creation',
            {
                'state': 'complete',
                'pageCount': 1,
                'filters': {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '热销榜'},
                'items': [_note_item('a4', '历史缺图笔记', rank=4, cover=False)],
            },
            collected_at='2026-12-01T14:00:00+08:00',
        )
        assert no_cover['added'] == 1
        assert no_cover['missing_cover_urls'] == 1
        assert no_cover['thumb_rows'] == []

        healed = svc.record_result(
            track_a,
            'note_creation',
            {
                'state': 'complete',
                'pageCount': 1,
                'filters': {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '热销榜'},
                'items': [_note_item('a4', '历史缺图笔记', rank=4, cover=True)],
            },
            collected_at='2026-12-01T14:30:00+08:00',
        )
        assert healed['added'] == 0
        assert healed['skipped'] == 1
        assert healed['healed_thumbs'] == 1
        assert len(healed['thumb_rows']) == 1
        assert svc.download_thumbnails(track_a, healed['thumb_rows'], fetcher=lambda url: jpeg_bytes)['downloaded'] == 1
        assert svc.resolve_thumbnail(svc.list_notes(track_a, keyword='历史缺图')[0]['cover_path']) is not None

        # Re-collecting in same track across another board/type strictly skips already-collected notes
        second = svc.record_result(
            track_a,
            'note_creation',
            {
                'state': 'complete',
                'pageCount': 10,
                'filters': {'bizType': '同行普笔', 'contentType': '视频', 'rankType': '点击榜'},
                'items': [
                    _note_item('a1', '复古珍珠耳环(再次出现)', rank=5, note_type=2),
                    _note_item('a3', '法式小众耳钉视频', rank=6, note_type=2),
                ],
            },
            collected_at='2026-12-01T15:30:00+08:00',
        )
        assert second['scanned'] == 2
        assert second['added'] == 1
        assert second['skipped'] == 1

        # Track B is strictly isolated: same note IDs are collected independently
        other_track = svc.record_result(
            track_b,
            'note_creation',
            {
                'state': 'complete',
                'pageCount': 2,
                'filters': {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '热销榜'},
                'items': [_note_item('a1', '复古珍珠耳环', rank=1)],
            },
            collected_at='2026-12-01T16:00:00+08:00',
        )
        assert other_track['added'] == 1
        assert other_track['skipped'] == 0

        stats_a = svc.source_stats(track_a)
        assert [s['key'] for s in stats_a] == [s['key'] for s in SOURCES]
        note_creation_stat = stats_a[0]
        assert note_creation_stat['total_notes'] == 4
        assert note_creation_stat['run_count'] == 4
        assert note_creation_stat['last_collected_at'] == '2026-12-01T15:30:00+08:00'

        # Deleting an unwanted note removes its thumbnail, hides it from UI/stats/export,
        # AND remembers it so future re-scrapes skip it automatically!
        unwanted = svc.list_notes(track_a, keyword='耳圈')[0]
        unwanted_thumb = svc.resolve_thumbnail(unwanted['cover_path'])
        assert unwanted_thumb is not None and unwanted_thumb.is_file()
        assert svc.delete_notes(track_a, [unwanted['id']]) == 1
        assert not unwanted_thumb.exists()
        assert len(svc.list_notes(track_a)) == 3
        assert svc.source_stats(track_a)[0]['total_notes'] == 3

        recollect = svc.record_result(
            track_a,
            'note_creation',
            {
                'state': 'complete',
                'pageCount': 1,
                'filters': {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '阅读榜'},
                'items': [_note_item('a2', '极简银色耳圈', rank=1)],
            },
        )
        assert recollect['added'] == 0
        assert recollect['skipped'] == 1

        # Minimal 2-column Excel export: 笔记标题 + 跳转链接 (only active notes, no thumbnails)
        export_path = tmp_path / 'out' / 'peer.xlsx'
        export_notes_excel(svc.list_notes(track_a), export_path)
        wb = load_workbook(export_path)
        ws = wb.active
        headers = [ws.cell(1, col).value for col in range(1, ws.max_column + 1)]
        assert headers == ['笔记标题', '跳转链接']
        assert ws.max_row == 4  # 1 header + 3 retained notes
        assert ws.cell(2, 2).value.startswith('https://www.xiaohongshu.com/discovery/item/')
        assert ws.cell(2, 2).hyperlink.target == ws.cell(2, 2).value
    finally:
        rt.close()


def test_peer_export_state_migrates_v30_with_backup(tmp_path):
    root = tmp_path / 'data'
    runtime = Runtime(root)
    try:
        library = Library(runtime)
        track_id = library.save_track('历史赛道')
        service = PeerCollection(library)
        service.record_result(track_id, 'note_creation', {
            'state': 'complete', 'items': [_note_item('a1', '历史笔记', cover=False)],
        })
    finally:
        runtime.close()

    with closing(sqlite3.connect(root / 'xhs.sqlite3')) as conn, conn:
        conn.execute('DROP INDEX peer_collected_notes_track_source_exported')
        conn.execute('ALTER TABLE peer_collected_notes DROP COLUMN exported_at')
        conn.execute('PRAGMA user_version=30')

    runtime = Runtime(root)
    try:
        from xhs_assistant.storage import SCHEMA_VERSION
        assert runtime.db.health().result()['schema_version'] == SCHEMA_VERSION
        service = PeerCollection(Library(runtime))
        rows = service.list_notes(track_id, export_status='unexported')
        assert [(row['title'], row['exported_at']) for row in rows] == [('历史笔记', '')]
        runtime.db.submit(install_export_status).result()
        assert any(row[1] == 'peer_collected_notes_track_source_exported' for row in runtime.db.submit(
            lambda conn: conn.execute('PRAGMA index_list(peer_collected_notes)').fetchall()
        ).result())
        backup, = (root / 'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3')
        with closing(sqlite3.connect(backup)) as conn:
            assert conn.execute('PRAGMA user_version').fetchone() == (30,)
            assert conn.execute('SELECT title FROM peer_collected_notes').fetchone() == ('历史笔记',)
            assert 'exported_at' not in {row[1] for row in conn.execute('PRAGMA table_info(peer_collected_notes)')}
    finally:
        runtime.close()


def test_peer_export_status_filters_and_track_boundary(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    try:
        library = Library(runtime)
        track = library.save_track('耳饰')
        other_track = library.save_track('项链')
        service = PeerCollection(library)
        first = _note_item('a1', '第一批', cover=False)
        second = _note_item('a2', '第二批', cover=False)
        dismissed = _note_item('a3', '已删除', cover=False)
        service.record_result(track, 'note_creation', {'state': 'complete', 'items': [first, dismissed]})
        service.record_result(other_track, 'note_creation', {'state': 'complete', 'items': [first]})
        first_id, dismissed_id = (row['id'] for row in sorted(service.list_notes(track), key=lambda row: row['note_id']))
        other_id = service.list_notes(other_track)[0]['id']
        assert service.delete_notes(track, [dismissed_id]) == 1
        stamp = '2026-12-01T21:13:00+08:00'
        assert service.mark_exported(track, [first_id, dismissed_id, other_id], exported_at=stamp) == 1
        assert service.list_notes(other_track, export_status='exported') == []
        result = service.record_result(track, 'note_creation', {'state': 'complete', 'items': [first, second, dismissed]})
        assert (result['added'], result['skipped']) == (1, 2)
        assert [row['title'] for row in service.list_notes(track, export_status='unexported')] == ['第二批']
        exported, = service.list_notes(track, export_status='exported')
        assert (exported['id'], exported['exported_at']) == (first_id, stamp)
        assert len(service.list_notes(track, export_status='all')) == 2
        stats = next(row for row in service.source_stats(track) if row['key'] == 'note_creation')
        assert (stats['total_notes'], stats['unexported_notes'], stats['exported_notes']) == (2, 1, 1)
        assert service.clear_exported(track, [first_id, dismissed_id, other_id]) == 1
        assert len(service.list_notes(track, export_status='unexported')) == 2
    finally:
        runtime.close()


def test_peer_excel_exports_formula_like_titles_as_text(tmp_path):
    destination = tmp_path / 'peer.xlsx'
    title = '=1+1'
    url = 'https://www.xiaohongshu.com/discovery/item/111111111111111111111111'
    export_notes_excel([{'title': title, 'url': url}], destination)

    wb = load_workbook(destination)
    assert wb.active['A2'].value == title
    assert wb.active['A2'].data_type == 's'
    assert wb.active['B2'].hyperlink.target == url
    wb.close()


def test_peer_edge_mailbox_protocol_and_cancellation(tmp_path, monkeypatch):
    box = tmp_path / 'mailbox'
    box.mkdir()
    monkeypatch.setattr(edge, 'mailbox', lambda: box)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)

    ext = 'a' * 32
    binding = '0123456789abcdef0123456789abcdef'
    (box / f'{ext}.{binding}.test.listener').write_text('', encoding='utf-8')
    settings = {'extension': ext, 'binding': binding, 'edge': 'msedge.exe', 'profile': 'Default'}

    job = edge.enqueue_peer_collect('note_creation', settings)
    assert job['kind'] == 'peer_collect'
    assert job['source'] == 'note_creation'

    fetched = edge.request(box, ext, binding, {'method': 'peer_next'})
    assert fetched['id'] == job['id']
    assert 'binding' not in fetched and 'extension' not in fetched

    prog_reply = edge.request(
        box,
        ext,
        binding,
        {'method': 'peer_progress', 'id': job['id'], 'progress': {'page': 2, 'pageCount': 10, 'collected': 60}},
    )
    assert prog_reply == {'accepted': True, 'cancelled': False}
    assert edge.read_peer_progress(job['id'])['page'] == 2

    res_reply = edge.request(
        box,
        ext,
        binding,
        {'method': 'peer_result', 'id': job['id'], 'result': {'state': 'complete', 'items': []}},
    )
    assert res_reply == {'accepted': True}
    assert edge.read_peer_result(job['id'])['state'] == 'complete'

    edge.release_peer_collect(job)
    assert edge.pending_peer(box, ext, binding) == {}
    assert edge.request(box, ext, binding, {'method': 'peer_progress', 'id': job['id'], 'progress': {}}) == {
        'cancelled': True
    }


def test_extension_manifest_unified_name_and_scripts():
    ext_dir = Path(__file__).resolve().parents[1] / 'edge-qianfan'
    manifest = json.loads((ext_dir / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['name'] == '小红书助手'
    assert 'https://ark.xiaohongshu.com/*' in manifest.get('host_permissions', [])
    scripts = [script for entry in manifest['content_scripts'] for script in entry['js']]
    assert 'peer_notes_main.js' in scripts
    assert 'peer_notes.js' in scripts
    assert (ext_dir / 'peer_notes_main.js').is_file()
    assert (ext_dir / 'peer_notes.js').is_file()
    square_script, = [entry for entry in manifest['content_scripts'] if 'content_square.js' in entry['js']]
    assert 'https://chengfeng.xiaohongshu.com/*' in square_script['matches']
    assert (ext_dir / 'content_square.js').is_file()
    main_script, = [entry for entry in manifest['content_scripts'] if 'content_square_main.js' in entry['js']]
    assert (main_script['world'], main_script['run_at']) == ('MAIN', 'document_start')
    assert manifest['version'] == '1.4.8'


def test_content_square_default_expiration_follows_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(edge, 'mailbox', lambda: tmp_path)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    extension, binding = 'a' * 32, '1' * 32
    (tmp_path / f'{extension}.{binding}.test.listener').touch()
    settings = {'extension': extension, 'binding': binding}
    job = edge.enqueue_peer_collect('content_square', settings)
    assert job['max_items'] == 0
    job['expires'] = (datetime.now(edge.BEIJING) - timedelta(seconds=10)).isoformat()
    edge.write_json(tmp_path / edge.PEER_JOB_FILE, job)
    assert not edge.pending_peer(tmp_path, extension, binding)

    progress = edge.peer_progress_path(tmp_path, job['id'])
    edge.write_json(progress, {'collected': 2000})
    assert edge.pending_peer(tmp_path, extension, binding)['id'] == job['id']
    with pytest.raises(ValueError, match='已有批量采集任务'):
        edge.enqueue_peer_collect('content_square', settings)

    stale = (datetime.now(edge.BEIJING) - timedelta(seconds=job['idle_timeout_seconds'] + 1)).timestamp()
    os.utime(progress, (stale, stale))
    assert not edge.pending_peer(tmp_path, extension, binding)


def test_thumbnail_smaller_variant_retry_and_original_fallback(monkeypatch):
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    delays, calls = [], []
    monkeypatch.setattr(peer_module, 'sleep', delays.append)
    image_data = _fake_jpeg_bytes()
    original = 'https://ci.xiaohongshu.com/cover?imageView2/2/w/1080/format/jpg'
    smaller = original.replace('/1080/', '/480/')

    def fetch(request, timeout):
        calls.append((request.full_url, request.get_header('Referer')))
        assert 'image/avif' not in request.get_header('Accept')
        if len(calls) == 1:
            raise TimeoutError()
        if request.full_url == smaller:
            raise HTTPError(smaller, 404, '', None, None)
        if len(calls) < 5:
            raise HTTPError(original, 403, '', None, None)
        return BytesIO(image_data)

    monkeypatch.setattr(peer_module.urllib.request, 'urlopen', fetch)
    assert peer_module._default_fetch_thumbnail(original) == image_data
    assert calls == [(smaller, 'https://ark.xiaohongshu.com/')] * 2 + [
        (original, 'https://ark.xiaohongshu.com/'),
        (original, 'https://chengfeng.xiaohongshu.com/'),
        (original, None),
    ]
    assert delays == [0.4]


def test_content_square_visual_insertion_order_and_large_dismissal(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    try:
        library = Library(runtime)
        track = library.save_track('耳饰')
        service = PeerCollection(library)
        items = [{'noteId': f'{i:024x}', 'title': f'{1200 - i:04d}'} for i in range(1101)]
        service.record_result(track, 'content_square', {'items': items})
        rows = service.list_notes(track, source_key='content_square')
        assert [row['title'] for row in rows] == [item['title'] for item in items]
        if hasattr(sqlite3.Connection, 'setlimit'):
            library.db.submit(lambda conn: conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)).result()
        assert service.delete_notes(track, [row['id'] for row in rows]) == 1101
        assert not service.list_notes(track, source_key='content_square')
        assert service.record_result(track, 'content_square', {'items': items})['skipped'] == 1101
    finally:
        runtime.close()


def test_content_square_recollects_missing_covers_without_duplicates(tmp_path):
    runtime = Runtime(tmp_path / 'data')
    try:
        service = PeerCollection(Library(runtime))
        track = service.library.save_track('耳饰')
        initial = [
            {'noteId': f'{i:024x}', 'title': f'笔记 {i}',
             'coverUrl': f'https://ci.xiaohongshu.com/{i}.jpg' if i < 12 else ''}
            for i in range(34)
        ]
        previous = service.record_result(track, 'content_square', {'items': initial})
        assert (previous['added'], previous['missing_cover_urls']) == (34, 22)
        jpeg = _fake_jpeg_bytes()
        assert service.download_thumbnails(track, previous['thumb_rows'], fetcher=lambda url: jpeg)['downloaded'] == 12
        updated = [
            {'noteId': f'{i:024x}', 'title': f'笔记 {i}', 'coverUrl': f'https://ci.xiaohongshu.com/{i}.jpg',
             'url': f'https://www.xiaohongshu.com/explore/{i:024x}?xsec_token=fixture&xsec_source=pc_pgy'}
            for i in range(100)
        ]
        summary = service.record_result(track, 'content_square', {'items': updated})
        assert (summary['added'], summary['skipped'], summary['healed_thumbs']) == (66, 34, 22)
        assert service.download_thumbnails(track, summary['thumb_rows'], fetcher=lambda url: jpeg)['downloaded'] == 88
        rows = service.list_notes(track, source_key='content_square')
        assert len(rows) == 100
        assert all(row['cover_path'] and '/explore/' in row['url'] for row in rows)
        assert service.pending_thumbnails(track) == []
    finally:
        runtime.close()


def test_content_square_snapshot_loading_empty_and_export(offline_test_boundary, tmp_path):
    import socket
    from playwright.sync_api import sync_playwright
    from offline_browser import OfflineBrowser, launch_offline

    script = Path(__file__).resolve().parents[1] / 'edge-qianfan' / 'content_square.js'
    url = 'https://chengfeng.xiaohongshu.com/microapp/creativity/inspire'
    picture_id = 'a' * 24
    video_id = 'b' * 24
    html = '''<!doctype html><meta charset="utf-8">
    <div class="square__search__container"><div class="search-content-wrapper">
      <input value="耳饰"><span>推荐词</span>
    </div></div>
    <div class="square-tabs-item active"><h6>电商推广</h6></div>
    <div class="search-filter-items">
      <div class="dropdown-trigger">耳钉</div>
      <div class="dropdown-trigger dropdown-trigger--empty">内容类型</div>
    </div>
    <div class="search-filter-right"><div class="dropdown-trigger">7日支付金额</div>
      <div class="dropdown-trigger">近7日</div></div>
    <section class="square__notes">
      <div class="waterfall-container">
        <div id="busy" hidden><div class="d-spinner">加载中</div></div>
        <div class="waterfall-column">
          <section class="note-card" data-track-impression='{"attributes":{"triggerValue":"PICTURE"}}'>
            <div class="note-covers"><div class="note-image-item"><img src="https://ci.xiaohongshu.com/cover.jpg"></div></div>
            <div class="note-meta"><span>耳钉图文</span></div>
            <div class="note-stats"><svg><use href="#icon-picture"></use></svg></div>
            <div class="note-video-container" hidden></div>
          </section>
          <section class="note-card" data-track-impression="invalid">无效卡片</section>
        </div>
        <div class="waterfall-column" style="margin-top:3200px">
          <section class="note-card" data-track-impression='{"attributes":{"triggerValue":"VIDEO"}}'>
            <div class="note-covers"><div class="note-image-item"><img></div></div>
            <div class="note-meta"><span>耳钉视频</span></div>
            <div class="note-stats"><svg><use href="#icon-play"></use></svg></div>
          </section>
        </div>
      </div>
      <div class="d-result" hidden>当前筛选条件下暂无相关内容</div>
    </section>'''.replace('PICTURE', picture_id).replace('VIDEO', video_id)
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(
            pw, offline_test_boundary, Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),
            proxy.getsockname()[1],
        )
        try:
            context = OfflineBrowser(browser).new_context()
            context.route(url, lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
            page = context.new_page()
            page.goto(url)
            page.evaluate('''() => {
                window.chrome = {runtime: {
                    onMessage: {addListener(fn) {window.collect = fn;}},
                    sendMessage: async () => ({cancelled: false}),
                }};
            }''')
            page.add_script_tag(content=script.read_text(encoding='utf-8'))
            collect = '''() => new Promise(resolve => window.collect(
                {kind:'peer_collect', source:'content_square', id:'square'}, {}, resolve))'''
            result = page.evaluate(collect)
            assert result['state'] == 'partial'
            assert '1 张卡片缺少有效笔记 ID' in result['reason']
            assert result['total'] == 3
            assert result['items'] == [
                {'noteId': picture_id, 'title': '耳钉图文', 'coverUrl': 'https://ci.xiaohongshu.com/cover.jpg', 'noteType': 1},
                {'noteId': video_id, 'title': '耳钉视频', 'coverUrl': '', 'noteType': 2},
            ]
            assert page.evaluate('window.scrollY') == 0
            assert result['filters'] == {
                'bizType': '电商推广', 'contentType': '', 'rankType': '7日支付金额',
                'extra': '近7日 · 关键词：耳饰 · 耳钉',
            }
            page.evaluate('document.querySelector("#busy").hidden = false')
            assert '仍在加载' in page.evaluate(collect)['reason']
            page.evaluate('''() => {
                document.querySelector('#busy').hidden = true;
                setTimeout(() => {document.querySelector('h6').textContent = '产品种草';}, 100);
            }''')
            assert '发生变化' in page.evaluate(collect)['reason']
            page.evaluate('document.querySelectorAll(".note-card").forEach(card => card.remove())')
            assert page.evaluate(collect)['state'] == 'failed'
            page.evaluate('document.querySelector(".d-result").hidden = false')
            empty = page.evaluate(collect)
            assert (empty['state'], empty['pageCount'], empty['items']) == ('complete', 0, [])
        finally:
            browser.close()

    runtime = Runtime(tmp_path / 'data')
    try:
        lib = Library(runtime)
        track = lib.save_track('耳饰')
        service = PeerCollection(lib)
        first = service.record_result(track, 'content_square', result)
        duplicate = service.record_result(track, 'content_square', result)
        zero = service.record_result(track, 'content_square', empty)
        assert (first['added'], duplicate['added'], duplicate['skipped'], zero['scanned']) == (2, 0, 2, 0)
        assert zero['filter_summary'].startswith('产品种草')
        rows = service.list_notes(track, source_key='content_square')
        assert all(row['rank_position'] is None for row in rows)
        assert {row['content_type'] for row in rows} == {'图文', '视频'}
        path = tmp_path / 'content-square.xlsx'
        export_notes_excel(rows, path)
        with closing(load_workbook(path)) as book:
            assert book.active.max_column == 2
            assert {cell.value for cell in book.active['B'][1:]} == {f'https://www.xiaohongshu.com/discovery/item/{note_id}' for note_id in (picture_id, video_id)}
    finally:
        runtime.close()


def test_content_square_scrolls_lazily_loaded_batches_in_visual_order(offline_test_boundary):
    import socket
    from playwright.sync_api import sync_playwright
    from offline_browser import OfflineBrowser, launch_offline

    extension = Path(__file__).resolve().parents[1] / 'edge-qianfan'
    url = 'https://chengfeng.xiaohongshu.com/microapp/creativity/inspire'
    html = """<!doctype html><meta charset="utf-8">
    <style>
      #scroll {width:720px;height:220px;overflow-y:auto}
      #columns {display:flex}
      .waterfall-column {position:relative;flex:1}
      .note-card {position:absolute;height:170px;width:100%}
    </style>
    <div id="app-creativity-center">
      <div id="filters">
        <div class="square-tabs-item active"><h6>电商推广</h6></div>
        <div class="search-filter-items"><div class="dropdown-trigger">耳饰</div></div>
        <div class="search-filter-right"><div class="dropdown-trigger">曝光量</div></div>
      </div>
      <div id="scroll"><section class="square__notes">
        <div class="waterfall-container"><div id="columns"></div><div id="end" hidden>没有更多了</div></div>
      </section></div>
    </div>
    <script>
      const scroller = document.querySelector('#scroll');
      const grid = document.querySelector('#columns');
      const mount = document.querySelector('#app-creativity-center');
      const type = new URLSearchParams(location.search).get('case');
      const large = type === 'large';
      const imgObserver = new IntersectionObserver(entries => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setTimeout(() => {entry.target.src = entry.target.attributes['data-lazy'].value}, 40);
            imgObserver.unobserve(entry.target);
          }
        }
      }, {root: scroller});
      for (let col = 0; col < 6; col++) {
        const column = document.createElement('div');
        column.className = 'waterfall-column';
        grid.append(column);
      }
      let fetched = 0;
      let loading = false;
      let moved = false;
      const vnodes = [];
      function next() {
        const start = fetched++ * 6;
        for (let col = 0; col < (large ? 1601 : 6); col++) {
          const n = start + col + 1;
          const noteId = n.toString(16).padStart(24, '0');
          const cover = 'https://ci.xiaohongshu.com/test/' + n;
          const card = document.createElement('section');
          card.className = 'note-card';
          card.style.top = large ? '0px' : String(start * 100 + Math.floor(col / 2) * 200) + 'px';
          card.setAttribute('data-track-impression', JSON.stringify({attributes: {triggerValue: noteId}}));
          card.innerHTML = '<div class="note-covers"><div class="note-image-item"><img width="80" height="72"></div></div>' +
            '<div class="note-meta"><span>Card ' + n + '</span></div>';
          const img = card.querySelector('img');
          img.setAttribute('data-lazy', cover);
          if (n <= 2) img.src = cover;
          imgObserver.observe(img);
          grid.children[col % 6].append(card);
          if (type === 'component' || large) {
            img.remove();
            vnodes.push({component: {subTree: {el: card}, props: {
              noteId, coverUrls: [cover], title: 'Vue ' + n, type: n % 2 ? 'video' : 'note',
              noteLink: 'https://www.xiaohongshu.com/explore/' + noteId + '?xsec_token=fixture&xsec_source=pc_pgy',
            }}});
          }
        }
        mount._vnode = {children: vnodes};
        grid.style.height = large ? '170px' : (start * 100 + 600) + 'px';
        if (large || fetched === 3) document.querySelector('#end').hidden = false;
      }
      next();
      scroller.addEventListener('scroll', () => {
        if (!moved && scroller.scrollTop > 20) {
          moved = true;
          if (type === 'hidden') document.querySelector('#filters').hidden = true;
          if (type === 'changed') document.querySelector('.search-filter-items .dropdown-trigger').textContent = '项链';
        }
        if (large || fetched >= 3 || loading || scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 105) return;
        loading = true;
        setTimeout(() => {next(); loading = false;}, 180);
      });
    </script>"""
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(
            pw, offline_test_boundary, Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),
            proxy.getsockname()[1],
        )
        try:
            context = OfflineBrowser(browser).new_context()
            context.route(url + '?case=*', lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
            page = context.new_page()
            page.add_init_script("""window.progress = [];
                window.chrome = {runtime: {
                    onMessage: {addListener(fn) {window.collect = fn;}},
                    sendMessage: async ({progress}) => {
                      window.progress.push(progress);
                      return {cancelled: location.search.includes('cancelled')};
                    },
                }};""")

            def collect(case, limit):
                page.goto(url + '?case=' + case)
                assert page.locator('.note-card').count() == (1601 if case == 'large' else 6)
                page.add_script_tag(content=(extension / 'content_square_main.js').read_text(encoding='utf-8'))
                page.add_script_tag(content=(extension / 'content_square.js').read_text(encoding='utf-8'))
                return page.evaluate("""maxItems => new Promise(resolve => window.collect(
                    {kind:'peer_collect', source:'content_square', id:'square', maxItems}, {}, resolve))""", limit)

            all_notes = collect('hidden', 0)
            assert (all_notes['state'], all_notes['pageCount']) == ('complete', 3)
            assert [row['title'] for row in all_notes['items']] == [f'Card {n}' for n in range(1, 19)]
            assert all(row['coverUrl'] for row in all_notes['items'])
            assert page.evaluate('document.querySelector("#scroll").scrollTop') == 0
            progress = page.evaluate('window.progress')
            assert progress[-1]['withCover'] == 18
            assert all(entry['checkpoint']['state'] == 'partial' for entry in progress)

            limited = collect('limited', 8)
            assert (limited['state'], limited['pageCount'], len(limited['items'])) == ('complete', 2, 8)
            assert all(row['coverUrl'] for row in limited['items'])

            changed = collect('changed', 0)
            assert changed['state'] == 'partial' and len(changed['items']) == 6
            assert '筛选条件发生变化' in changed['reason']

            cancelled = collect('cancelled', 0)
            assert cancelled['state'] == 'partial' and cancelled['cancelled']
            assert len(cancelled['items']) == 6

            component = collect('component', 6)
            assert component['state'] == 'complete'
            assert all(row['title'].startswith('Vue ') and row['coverUrl'] for row in component['items'])
            assert component['items'][0]['noteType'] == 2
            assert component['items'][0]['url'].endswith('?xsec_token=fixture&xsec_source=pc_pgy')

            full = collect('large', None)
            assert (full['state'], len(full['items'])) == ('complete', 1601)
            assert all(row['coverUrl'] for row in full['items'])
        finally:
            browser.close()


def test_content_square_ui_only_records_confirmed_empty_batch(tmp_path, monkeypatch):
    box = tmp_path / 'mailbox'
    box.mkdir()
    monkeypatch.setattr(edge, 'mailbox', lambda: box)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    monkeypatch.setattr(QMessageBox, 'warning', lambda parent, title, message: pytest.fail(message))
    extension, binding = 'a' * 32, '1' * 32
    (box / f'{extension}.{binding}.test.listener').touch()
    window = MainWindow(Runtime(tmp_path / 'data'))
    host = window.library
    try:
        settle(host)
        track = host.service.save_track('测试赛道')
        host.refresh_all()
        settle(host)
        assert host.current_track() == track
        host.service.db.set('qianfan_edge', json.dumps({
            'accepted': True, 'extension': extension, 'binding': binding, 'edge': 'msedge.exe', 'profile': 'Default',
        }))
        assert host.navigate('内容广场')
        controller = host.peer_collection
        page = controller.source_pages['content_square']
        assert page.limit_combo.currentData() == 0
        assert not hasattr(controller.source_pages['note_creation'], 'limit_combo')
        assert page.table.isColumnHidden(5)
        results = [
            {'state': 'failed', 'reason': '内容广场仍在加载结果'},
            {'state': 'complete', 'items': [], 'pageCount': 0, 'filters': {'bizType': '电商推广'},
             'message': '当前筛选条件下暂无相关内容。'},
        ]
        for max_items, result in zip((0, 100), results, strict=True):
            page.limit_combo.setCurrentIndex(page.limit_combo.findData(max_items))
            page.start_collect()
            job = edge.request(box, extension, binding, {'method': 'peer_next'})
            assert job['source'] == 'content_square'
            assert job['url_prefix'].endswith('/microapp/creativity/inspire')
            assert job['max_items'] == max_items
            assert not page.limit_combo.isEnabled()
            edge.request(box, extension, binding, {'method': 'peer_progress', 'id': job['id'],
                         'progress': {'collected': 50, 'target': 200}})
            controller.poll()
            assert (page.progress_bar.value(), page.progress_bar.maximum()) == (50, 200)
            assert edge.request(box, extension, binding, {
                'method': 'peer_result', 'id': job['id'], 'result': result,
            }) == {'accepted': True}
            controller.poll()
            assert result.get('reason', result.get('message', '')) in page.banner_text.text()
            assert not controller.running
        batch, = controller.service.list_runs(track, source_key='content_square')
        assert (batch['state'], batch['scanned_count'], batch['filter_summary']) == ('complete', 0, '电商推广')
    finally:
        window.close()


def test_content_square_partial_covers_and_thumbnail_queue(tmp_path, monkeypatch):
    box = tmp_path / 'mailbox'
    box.mkdir()
    monkeypatch.setattr(edge, 'mailbox', lambda: box)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    window = MainWindow(Runtime(tmp_path / 'data'))
    release_first = Event()
    jobs = []
    host = window.library
    try:
        settle(host)
        track = host.service.save_track('耳饰')
        host.refresh_all()
        settle(host)
        assert host.navigate('内容广场')
        controller = host.peer_collection
        page = controller.source_pages['content_square']

        def download(track_id, items, **kwargs):
            jobs.append((track_id, [row['id'] for row in items]))
            if len(jobs) == 1:
                assert release_first.wait(5)
            return {'downloaded': 0, 'failed': len(items)}

        monkeypatch.setattr(controller.service, 'download_thumbnails', download)
        controller._finish_job({'id': 'first'}, 'content_square', track, {'state': 'complete', 'items': [
            _note_item('e1', '有封面', rank=None), _note_item('e2', '无封面', rank=None, cover=False),
        ]})
        assert '另有 1 条未获取到封面地址' in page.banner_text.text()
        assert page.retry_thumbs_btn.isHidden()
        second = {'id': 'second', 'note_id': '0' * 24, 'cover_url': 'https://ci.xiaohongshu.com/test.jpg'}
        third = {**second, 'id': 'third'}
        controller.start_thumbnail_download(track, 'content_square', [second])
        controller.start_thumbnail_download(track, 'content_square', [second, third])
        assert len(controller._thumb_queue) == 1
        release_first.set()
        deadline = monotonic() + 5
        while controller.downloading_thumbs and monotonic() < deadline:
            controller._thumb_thread.join(timeout=.05)
            APP.processEvents()
        assert not controller.downloading_thumbs
        assert [len(ids) for _, ids in jobs] == [1, 2]
        assert jobs[1] == (track, ['second', 'third'])
        assert not page.retry_thumbs_btn.isHidden()
        assert page.retry_thumbs_btn.text() == '补下缩略图 (1)'
    finally:
        release_first.set()
        window.close()


@pytest.mark.parametrize(
    'scenario, pages, expected_suffixes, missing, reason',
    [
        ('complete', 3, 'ABCDEF', 0, ''),
        ('missing_link', 3, 'ABCDE', 1, '有 1 条笔记缺少有效跳转链接'),
        ('tokenless_pages', 3, 'E', 5, '有 5 条笔记缺少有效跳转链接'),
        ('pagination_error', 1, 'AB', 0, '第 2 页采集失败'),
    ],
)
def test_peer_notes_scripts_multipage_dom_collection(
    offline_test_boundary, scenario, pages, expected_suffixes, missing, reason,
):
    import socket
    from playwright.sync_api import sync_playwright
    from offline_browser import OfflineBrowser, launch_offline

    ext_dir = Path(__file__).resolve().parents[1] / 'edge-qianfan'
    main_js = (ext_dir / 'peer_notes_main.js').read_text(encoding='utf-8')
    iso_js = (ext_dir / 'peer_notes.js').read_text(encoding='utf-8')

    html = """<!doctype html><html><body>
    <div id="ark-app-note-mount-container" data-v-app="">
      <section class="peer-notes" aria-busy="false">
        <div class="d-tabs"><div class="d-tabs-header active">同行商笔</div><div class="d-tabs-header">同行普笔</div></div>
        <div class="peer-notes__filters">
          <div class="d-segment-item active">图文</div><div class="d-segment-item">视频</div>
          <div class="peer-notes__rank-filter">
            <button class="d-button active">热销榜</button><button class="d-button">点击榜</button>
          </div>
        </div>
        <div class="peer-notes__list"></div>
        <div class="peer-notes__pagination">
          <div class="d-pagination">
            <span class="d-pagination-total">共 6 条，3 页</span>
            <div class="d-pagination-page prev"><svg></svg></div>
            <div class="d-pagination-page page-1"><span class="d-pagination-page-content">1</span></div>
            <div class="d-pagination-page page-2 --color-primary"><span class="d-pagination-page-content">2</span></div>
            <div class="d-pagination-page page-3"><span class="d-pagination-page-content">3</span></div>
            <div class="d-pagination-page next"><svg></svg></div>
          </div>
        </div>
      </section>
    </div>
    <script>
      const PAGES = {
        1: [
          {noteId: '111111111111111111111111', noteTitle: '第1页笔记A', noteImage: 'http://ci.xiaohongshu.com/img1a?imageView2/2/w/270/format/jpg', xsecToken: 'tok1a', rank: 1, noteType: 1, userNickname: '作者A', notePublishTime: '2026-11-29'},
          {noteId: '111111111111111111111112', noteTitle: '第1页笔记B', noteImage: 'http://ci.xiaohongshu.com/img1b?imageView2/2/w/270/format/jpg', xsecToken: 'tok1b', rank: 2, noteType: 1, userNickname: '作者B', notePublishTime: '2026-11-29'}
        ],
        2: [
          {noteId: '222222222222222222222221', noteTitle: '第2页笔记C', noteImage: 'http://ci.xiaohongshu.com/img2c?imageView2/2/w/270/format/jpg', xsecToken: 'tok2c', rank: 3, noteType: 1, userNickname: '作者C', notePublishTime: '2026-11-28'},
          {noteId: '222222222222222222222222', noteTitle: '第2页笔记D', noteImage: 'http://ci.xiaohongshu.com/img2d?imageView2/2/w/270/format/jpg', xsecToken: 'tok2d', rank: 4, noteType: 1, userNickname: '作者D', notePublishTime: '2026-11-28'}
        ],
        3: [
          {noteId: '333333333333333333333331', noteTitle: '第3页笔记E', noteImage: 'http://ci.xiaohongshu.com/img3e?imageView2/2/w/270/format/jpg', xsecToken: 'tok3e', rank: 5, noteType: 1, userNickname: '作者E', notePublishTime: '2026-11-27'},
          {noteId: '333333333333333333333332', noteTitle: '第3页笔记F', noteImage: '', xsecToken: '', rank: 6, noteType: 1, userNickname: '作者F', notePublishTime: '2026-11-27'}
        ]
      };
      let currentPage = 2;
      function render(page) {
        currentPage = page;
        const list = document.querySelector('.peer-notes__list');
        list.innerHTML = '';
        const children = [];
        for (const note of PAGES[page]) {
          const el = document.createElement('article');
          el.className = 'peer-notes__card';
          el.textContent = note.noteTitle;
          list.appendChild(el);
          children.push({component: {type: {name: 'PeerNoteCard'}, props: {note}, subTree: {el}}});
        }
        document.querySelector('#ark-app-note-mount-container')._vnode = {children};
        for (const p of [1, 2, 3]) {
          document.querySelector('.page-' + p).classList.toggle('--color-primary', p === page);
        }
        document.querySelector('.next').classList.toggle('disabled', page === 3);
      }
      document.querySelector('.page-1').addEventListener('click', () => setTimeout(() => render(1), 20));
      document.querySelector('.next').addEventListener('click', () => {
        if (currentPage < 3) setTimeout(() => render(currentPage + 1), 20);
      });
      render(2);
    </script></body></html>"""

    if scenario == 'complete':
        html = html.replace("xsecToken: '', rank: 6", "xsecToken: 'tok3f', rank: 6")
    elif scenario == 'tokenless_pages':
        for token in ('tok1a', 'tok1b', 'tok2c', 'tok2d'):
            html = html.replace(f"xsecToken: '{token}'", "xsecToken: ''")
    elif scenario == 'pagination_error':
        html = html.replace("toggle('disabled', page === 3)", "toggle('disabled', page === 1 || page === 3)")

    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(
            pw,
            offline_test_boundary,
            Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),
            proxy.getsockname()[1],
        )
        try:
            context = OfflineBrowser(browser).new_context()
            url = 'https://ark.xiaohongshu.com/app-note/creation?tab=creation'
            context.route(url, lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
            page = context.new_page()
            page.add_init_script(
                """window.__progress = [];
                window.__listener = null;
                window.chrome = {
                  runtime: {
                    onMessage: { addListener(fn) { window.__listener = fn; } },
                    sendMessage: async (msg) => { window.__progress.push(msg); return {cancelled: false}; }
                  }
                };"""
            )
            page.goto(url)
            page.add_script_tag(content=main_js)
            page.add_script_tag(content=iso_js)

            result = page.evaluate(
                """() => new Promise(resolve => {
                  window.__listener({kind: 'peer_collect', id: 'job-1', source: 'note_creation'}, {}, resolve);
                })"""
            )
            progress = page.evaluate('window.__progress')
            assert result['state'] == ('partial' if reason else 'complete')
            assert result['pageCount'] == pages
            assert result['missingTokenCount'] == missing
            if reason:
                assert reason in result['reason']
            assert result['filters'] == {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '热销榜'}
            titles = ('第1页笔记A', '第1页笔记B', '第2页笔记C', '第2页笔记D', '第3页笔记E', '第3页笔记F')
            assert [item['title'] for item in result['items']] == [
                titles['ABCDEF'.index(suffix)] for suffix in expected_suffixes
            ]
            if expected_suffixes.startswith('A'):
                assert result['items'][0]['coverUrl'] == 'http://ci.xiaohongshu.com/img1a?imageView2/2/w/270/format/jpg'
                assert result['items'][0]['url'] == (
                    'https://www.xiaohongshu.com/discovery/item/111111111111111111111111'
                    '?xsec_token=tok1a&xsec_source=pc_trdark'
                )
            assert len(progress) == pages
            assert progress[-1]['progress']['page'] == pages
        finally:
            browser.close()


def test_peer_collection_ui_card_wall_table_and_dismiss(tmp_path, monkeypatch):
    box = tmp_path / 'mailbox'
    box.mkdir()
    monkeypatch.setattr(edge, 'mailbox', lambda: box)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    # Prevent live network calls during UI test; thumbnail downloading is verified via fake fetcher
    monkeypatch.setattr('xhs_assistant.peer_collection._default_fetch_thumbnail', lambda url: _fake_jpeg_bytes())

    window = MainWindow(Runtime(tmp_path / 'data'))
    host = window.library
    try:
        settle(host)
        assert list(GROUPS.keys())[0] == '批量采集'
        assert GROUPS['批量采集'] == ('采集总览', '比特采集管理', '笔记经营', '内容广场', '搜索运营', '商品机会', '趋势热点', '内容题材')

        track_id = host.service.save_track('测试赛道')
        host.refresh_all()
        settle(host)
        assert host.current_track() == track_id

        ext = 'b' * 32
        binding = 'fedcba9876543210fedcba9876543210'
        (box / f'{ext}.{binding}.ui.listener').write_text('', encoding='utf-8')
        host.service.db.set(
            'qianfan_edge',
            json.dumps({'accepted': True, 'extension': ext, 'binding': binding, 'edge': 'msedge.exe', 'profile': 'Default'}),
        )

        window.resize(1180, 800)
        window.show()
        assert host.navigate('笔记经营')
        APP.processEvents()
        page = host.peer_collection.source_pages['note_creation']
        assert page.start_btn.isEnabled()
        assert page.grid_mode_btn.isChecked()

        page.start_collect()
        assert host.peer_collection.running
        job_id = host.peer_collection.job['id']
        assert not page.stop_btn.isHidden()

        edge.request(
            box,
            ext,
            binding,
            {'method': 'peer_progress', 'id': job_id, 'progress': {'page': 4, 'pageCount': 10, 'message': '正在采集第 4 / 10 页…'}},
        )
        host.peer_collection.poll()
        assert '第 4 / 10 页' in page.banner_text.text()
        assert not page.progress_bar.isHidden()
        assert page.progress_bar.value() == 4
        assert page.progress_bar.maximum() == 10

        host.peer_collection.cancel_collect()
        assert host.peer_collection.running
        assert edge.request(box, ext, binding, {'method':'peer_progress', 'id':job_id,
                                                 'progress':{'page':4}})['cancelled']
        edge.request(
            box,
            ext,
            binding,
            {
                'method': 'peer_result',
                'id': job_id,
                'result': {
                    'state': 'partial',
                    'pageCount': 10,
                    'reason': '有 1 条笔记缺少有效跳转链接，已跳过。',
                    'filters': {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '热销榜'},
                    'items': [_note_item('c1', '爆款耳钉标题', rank=1), _note_item('c2', '小众项链标题', rank=2)],
                },
            },
        )
        host.peer_collection.poll()
        # Wait briefly for background fake thumbnail download thread to finish
        if host.peer_collection._thumb_thread is not None:
            host.peer_collection._thumb_thread.join(timeout=5)
        APP.processEvents()

        assert not host.peer_collection.running
        assert not edge.peer_result_path(box,job_id).exists()
        assert '部分采集完成' in page.banner_text.text()
        assert '有 1 条笔记缺少有效跳转链接' in page.banner_text.text()
        assert page.card_grid.count() == 2
        assert isinstance(page.card_grid.item(0).data(Qt.UserRole), str)
        first_id = page.card_grid.item(0).data(Qt.UserRole)
        assert page._row_by_id[first_id]['_thumb_abs']
        assert page._thumb_cache.get(page._row_by_id[first_id]['_thumb_abs'], 236, 296) is not None
        assert '保留 2 条' in page.summary_label.text()

        # Click first card to check it -> delete button updates & syncs with table view
        page._on_card_clicked(page.card_grid.item(0))
        assert len(page.checked_ids) == 1
        assert page.delete_btn.text() == '删除勾选 (1)'

        page.set_view_mode('table')
        APP.processEvents()
        assert page.table.rowCount() == 2
        assert page.table.item(0, 0).checkState() == Qt.Checked
        assert not page.table.item(0, 1).icon().isNull()

        # Switching back and forth without data change must NOT rebuild either view
        rebuilt = []
        orig_render_grid = page._render_grid
        orig_render_table = page._render_table
        monkeypatch.setattr(page, '_render_grid', lambda: (rebuilt.append('grid'), orig_render_grid()))
        monkeypatch.setattr(page, '_render_table', lambda: (rebuilt.append('table'), orig_render_table()))
        page.set_view_mode('grid')
        page.set_view_mode('table')
        assert rebuilt == []
        assert page.progress_bar.isHidden()

        # Confirm delete -> removes checked card cleanly
        monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
        page.delete_checked()
        APP.processEvents()
        assert page.table.rowCount() == 1
        page.set_view_mode('grid')
        assert page.card_grid.count() == 1

        # DB save failure keeps current peer-result file and hides progress bar
        page.start_collect()
        fail_job_id = host.peer_collection.job['id']
        monkeypatch.setattr(
            host.peer_collection.service,
            'record_result',
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('simulated db error')),
        )
        edge.request(
            box,
            ext,
            binding,
            {'method': 'peer_result', 'id': fail_job_id, 'result': {'state': 'complete', 'items': []}},
        )
        host.peer_collection.poll()
        assert edge.peer_result_path(box, fail_job_id).exists()
        assert page.progress_bar.isHidden()
        assert '保存采集结果失败' in page.banner_text.text()

        # Overview reflects retained count = 1
        assert host.navigate('采集总览')
        APP.processEvents()
        overview = host.peer_collection.overview_page
        assert overview.stat_total.text() == '1'
        assert overview.stat_runs.text() == '1'
        assert overview.run_table.rowCount() == 1
    finally:
        window.close()
        host.close_service()


def test_peer_collection_ui_export_status_workflow(tmp_path, monkeypatch):
    monkeypatch.setenv('XHS_OFFLINE_SERVICES', '1')
    window = MainWindow(Runtime(tmp_path / 'data'))
    host = window.library
    try:
        settle(host)
        track = host.service.save_track('导出测试')
        host.refresh_all()
        settle(host)
        assert host.navigate('笔记经营')
        controller = host.peer_collection
        page = controller.source_pages['note_creation']
        service = controller.service

        def select_view(value):
            page.export_filter.setCurrentIndex(page.export_filter.findData(value))

        def visible_titles():
            return {row['title'] for row in page._rows}

        def excel_titles(destination):
            with closing(load_workbook(destination, read_only=True)) as workbook:
                return {title for title, _ in workbook.active.iter_rows(min_row=2, values_only=True)}

        def collect(*items, rank_type):
            service.record_result(track, 'note_creation', {
                'state': 'complete', 'items': list(items), 'filters': {'rankType': rank_type},
            }, collected_at='2026-12-01T21:13:00+08:00')
            controller.refresh_all_pages()

        assert page.export_filter.currentData() == 'unexported'
        select_view('latest_run')
        assert not visible_titles()
        select_view('unexported')
        first = _note_item('a1', '第一批', cover=False)
        collect(first, rank_type='热销榜')
        assert visible_titles() == {'第一批'}

        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: ('', ''))
        page.export_view_btn.click()
        assert not service.list_notes(track, export_status='exported')

        warnings = []
        monkeypatch.setattr(QMessageBox, 'warning', lambda *args: warnings.append(args[1]))
        blocked_destination = tmp_path / 'blocked.xlsx'
        # A directory at the destination triggers an actual workbook write error.
        blocked_destination.mkdir()
        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(blocked_destination), ''))
        page.export_view_btn.click()
        assert warnings == ['导出失败']
        assert visible_titles() == {'第一批'}
        assert not service.list_notes(track, export_status='exported')

        destination = tmp_path / 'first.xlsx'
        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(destination), ''))
        page.export_view_btn.click()
        assert excel_titles(destination) == {'第一批'}
        assert not visible_titles()
        assert '历史已导出 1 条' in page.count_label.text()
        assert '未导出 0 条' in page.summary_label.text()
        assert controller.overview_page.source_table.item(0, 3).text() == '1 / 0'

        select_view('exported')
        assert visible_titles() == {'第一批'}
        page.set_view_mode('table')
        assert '已导出' in page.table.item(0, 6).text()
        select_view('all')
        assert visible_titles() == {'第一批'}
        select_view('unexported')
        collect(first, _note_item('a2', '第二批甲', cover=False), rank_type='热销榜')
        assert visible_titles() == {'第二批甲'}
        collect(_note_item('a3', '第二批乙', cover=False), rank_type='趋势榜')
        assert visible_titles() == {'第二批甲', '第二批乙'}
        select_view('latest_run')
        assert visible_titles() == {'第二批乙'}
        select_view('unexported')

        multi_destination = tmp_path / 'multiple-batches.xlsx'
        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(multi_destination), ''))
        page.export_view_btn.click()
        assert excel_titles(multi_destination) == {'第二批甲', '第二批乙'}
        assert not visible_titles()

        select_view('exported')
        monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.Yes)
        page.search_input.setText('第二批')
        page.mark_exported_btn.click()
        assert not visible_titles()
        page.search_input.clear()
        assert visible_titles() == {'第一批'}
        select_view('unexported')
        assert visible_titles() == {'第二批甲', '第二批乙'}

        confirmations = []

        def decline(*args):
            confirmations.append(args[2])
            return QMessageBox.No

        monkeypatch.setattr(QMessageBox, 'question', decline)
        row_index = next(i for i, row in enumerate(page._rows) if row['title'] == '第二批甲')
        page.table.item(row_index, 0).setCheckState(Qt.Checked)
        page.mark_exported_btn.click()
        assert not confirmations
        assert not page.checked_ids
        assert visible_titles() == {'第二批乙'}
        page.mark_exported_btn.click()
        assert len(confirmations) == 1
        assert visible_titles() == {'第二批乙'}

        monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.Yes)
        page.mark_exported_btn.click()
        assert not visible_titles()
        select_view('exported')
        assert visible_titles() == {'第一批', '第二批甲', '第二批乙'}
        assert page.mark_exported_btn.text() == '恢复未导出'
        page.mark_exported_btn.click()
        assert not visible_titles()
        select_view('unexported')
        assert visible_titles() == {'第一批', '第二批甲', '第二批乙'}

        latest_destination = tmp_path / 'latest.xlsx'
        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(latest_destination), ''))
        page.export_latest_btn.click()
        assert excel_titles(latest_destination) == {'第二批乙'}
        assert visible_titles() == {'第一批', '第二批甲'}

        all_destination = tmp_path / 'all.xlsx'
        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(all_destination), ''))
        controller.overview_page.export_all_btn.click()
        assert excel_titles(all_destination) == {'第一批', '第二批甲', '第二批乙'}
        assert not visible_titles()
        assert len(service.list_notes(track, export_status='exported')) == 3
    finally:
        window.close()
        host.close_service()


def test_peer_card_grid_wheel_snaps_exactly_one_row_per_notch(tmp_path):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    window = MainWindow(Runtime(tmp_path / 'data'))
    host = window.library
    try:
        settle(host)
        track_id = host.service.save_track('滚轮测试')
        svc = PeerCollection(host.service)
        svc.record_result(
            track_id,
            'note_creation',
            {
                'state': 'complete',
                'pageCount': 1,
                'filters': {'bizType': '同行商笔', 'contentType': '图文', 'rankType': '热销榜'},
                'items': [_note_item(f'a{i:02x}', f'笔记 {i}', rank=i, cover=False) for i in range(1, 25)],
            },
        )
        host.refresh_all()
        settle(host)
        window.resize(1440, 900)
        window.show()
        assert host.navigate('笔记经营')
        APP.processEvents()

        grid = host.peer_collection.source_pages['note_creation'].card_grid
        bar = grid.verticalScrollBar()
        assert bar.value() == 0
        assert bar.maximum() > 0

        model = grid.model()
        top0 = grid.visualRect(model.index(0, 0)).top()
        # Find first card on row 1 and row 2
        row1_idx = next(i for i in range(1, grid.count()) if grid.visualRect(model.index(i, 0)).top() > top0)
        row1_top_initial = grid.visualRect(model.index(row1_idx, 0)).top()
        pitch = grid.row_pitch()
        assert pitch == row1_top_initial - top0

        def send_wheel(angle_y):
            ev = QWheelEvent(
                QPointF(100, 100),
                QPointF(100, 100),
                QPoint(0, 0),
                QPoint(0, angle_y),
                Qt.NoButton,
                Qt.NoModifier,
                Qt.NoScrollPhase,
                False,
            )
            grid.wheelEvent(ev)
            APP.processEvents()

        # 1 notch down -> row 1 aligns to exact top0
        send_wheel(-120)
        assert bar.value() == pitch
        assert grid.visualRect(model.index(row1_idx, 0)).top() == top0

        # 2nd notch down -> row 2 aligns to exact top0
        send_wheel(-120)
        assert bar.value() == pitch * 2
        assert grid.visualRect(model.index(row1_idx * 2, 0)).top() == top0

        # 1 notch up -> back to row 1 exact alignment
        send_wheel(120)
        assert bar.value() == pitch
        assert grid.visualRect(model.index(row1_idx, 0)).top() == top0
    finally:
        window.close()
        host.close_service()
