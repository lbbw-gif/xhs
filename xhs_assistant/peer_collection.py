"""Track-isolated peer note collection ledger, deduplication, thumbnails, stats, and Excel export."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from http.client import IncompleteRead
from io import BytesIO
import os
from pathlib import Path
import re
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlsplit
import urllib.request
from uuid import uuid4

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .qianfan import BEIJING

NOTE_ID_RE = re.compile(r'^[a-f0-9]{24}$', re.IGNORECASE)
ILLEGAL_EXCEL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')
THUMB_DIR_NAME = 'peer-thumbs'
MAX_THUMB_BYTES = 5 * 1024 * 1024

SOURCES = (
    {
        'key': 'note_creation',
        'name': '笔记经营',
        'url': 'https://ark.xiaohongshu.com/app-note/creation?tab=creation',
        'url_match': 'https://ark.xiaohongshu.com/app-note/creation',
        'supported': True,
        'description': '查看同行商笔与同行普笔（图文 / 视频，热销榜 / 点击榜 / 阅读榜等），默认 30 条/页、最多 10 页。',
    },
    {
        'key': 'content_square',
        'name': '内容广场',
        'url': 'https://chengfeng.xiaohongshu.com/microapp/creativity/inspire',
        'url_match': 'https://chengfeng.xiaohongshu.com/microapp/creativity/inspire',
        'supported': True,
        'description': '在 Edge 打开「内容广场」并选好榜单与筛选条件，自动向下滚动加载瀑布流并采集笔记与封面。',
    },
    {
        'key': 'search_ops',
        'name': '搜索运营',
        'url': 'https://ark.xiaohongshu.com/app-note/hot-word/v2',
        'url_match': 'https://ark.xiaohongshu.com/app-note/hot-word',
        'supported': False,
        'description': '按热搜词查看同行热门笔记做法（后续接入自动采集）。',
    },
    {
        'key': 'product_opportunity',
        'name': '商品机会',
        'url': 'https://ark.xiaohongshu.com/app-item/opportunity/center',
        'url_match': 'https://ark.xiaohongshu.com/app-item/opportunity/center',
        'supported': False,
        'description': '查看商品热搜词、热门商品与站内热门笔记参考（后续接入自动采集）。',
    },
    {
        'key': 'trend_hotspot',
        'name': '趋势热点',
        'url': 'https://chengfeng.xiaohongshu.com/microapp/data-analyse/trend-hotspot',
        'url_match': 'https://chengfeng.xiaohongshu.com/microapp/data-analyse/trend-hotspot',
        'supported': False,
        'description': '创意分析入口，查看当前热门话题下的笔记参考（后续接入自动采集）。',
    },
    {
        'key': 'content_theme',
        'name': '内容题材',
        'url': 'https://chengfeng.xiaohongshu.com/microapp/data-analyse/content-theme',
        'url_match': 'https://chengfeng.xiaohongshu.com/microapp/data-analyse/content-theme',
        'supported': False,
        'description': '创意分析入口，查看热门内容题材下的同行笔记（后续接入自动采集）。',
    },
)

SOURCE_BY_KEY = {item['key']: item for item in SOURCES}
SOURCE_BY_NAME = {item['name']: item for item in SOURCES}
SOURCE_NAMES = tuple(item['name'] for item in SOURCES)


def install(conn):
    conn.execute(
        '''CREATE TABLE IF NOT EXISTS peer_collection_runs (
            id TEXT PRIMARY KEY,
            track_id TEXT NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
            source_key TEXT NOT NULL,
            biz_type TEXT NOT NULL DEFAULT '',
            content_type TEXT NOT NULL DEFAULT '',
            rank_type TEXT NOT NULL DEFAULT '',
            filter_summary TEXT NOT NULL DEFAULT '',
            page_count INTEGER NOT NULL DEFAULT 0,
            scanned_count INTEGER NOT NULL DEFAULT 0,
            added_count INTEGER NOT NULL DEFAULT 0,
            skipped_count INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL CHECK(state IN ('complete','partial','failed')),
            message TEXT NOT NULL DEFAULT '',
            collected_at TEXT NOT NULL
        )'''
    )
    conn.execute(
        '''CREATE TABLE IF NOT EXISTS peer_collected_notes (
            id TEXT PRIMARY KEY,
            track_id TEXT NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
            note_id TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            source_key TEXT NOT NULL,
            biz_type TEXT NOT NULL DEFAULT '',
            content_type TEXT NOT NULL DEFAULT '',
            rank_type TEXT NOT NULL DEFAULT '',
            rank_position INTEGER,
            author TEXT NOT NULL DEFAULT '',
            publish_time TEXT NOT NULL DEFAULT '',
            first_run_id TEXT REFERENCES peer_collection_runs(id) ON DELETE SET NULL,
            collected_at TEXT NOT NULL,
            cover_url TEXT NOT NULL DEFAULT '',
            cover_path TEXT NOT NULL DEFAULT '',
            dismissed INTEGER NOT NULL DEFAULT 0 CHECK(dismissed IN (0, 1)),
            exported_at TEXT NOT NULL DEFAULT '',
            UNIQUE(track_id, note_id)
        )'''
    )
    conn.execute(
        'CREATE INDEX IF NOT EXISTS peer_collection_runs_track_source '
        'ON peer_collection_runs(track_id, source_key, collected_at DESC)'
    )
    conn.execute(
        'CREATE INDEX IF NOT EXISTS peer_collected_notes_track_source '
        'ON peer_collected_notes(track_id, source_key, collected_at DESC)'
    )
    conn.execute(
        'CREATE INDEX IF NOT EXISTS peer_collected_notes_track_run '
        'ON peer_collected_notes(track_id, first_run_id)'
    )
    install_thumbnails(conn)
    install_export_status(conn)


def install_thumbnails(conn):
    cols = {row[1] for row in conn.execute('PRAGMA table_info(peer_collected_notes)').fetchall()}
    if not cols:
        install(conn)
        return
    if 'cover_url' not in cols:
        conn.execute("ALTER TABLE peer_collected_notes ADD COLUMN cover_url TEXT NOT NULL DEFAULT ''")
    if 'cover_path' not in cols:
        conn.execute("ALTER TABLE peer_collected_notes ADD COLUMN cover_path TEXT NOT NULL DEFAULT ''")
    if 'dismissed' not in cols:
        conn.execute('ALTER TABLE peer_collected_notes ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0')


def install_export_status(conn):
    cols = {row[1] for row in conn.execute('PRAGMA table_info(peer_collected_notes)')}
    if not cols:
        install(conn)
        return
    if 'exported_at' not in cols:
        conn.execute("ALTER TABLE peer_collected_notes ADD COLUMN exported_at TEXT NOT NULL DEFAULT ''")
    conn.execute(
        'CREATE INDEX IF NOT EXISTS peer_collected_notes_track_source_exported '
        'ON peer_collected_notes(track_id, source_key, dismissed, exported_at)'
    )


def now_beijing_iso():
    return datetime.now(BEIJING).isoformat(timespec='seconds')


def format_timestamp(value):
    text = str(value or '').strip()
    if not text:
        return '尚未采集'
    try:
        dt = datetime.fromisoformat(text)
        return dt.astimezone(BEIJING).strftime('%Y-%m-%d %H:%M')
    except ValueError:
        return text[:16].replace('T', ' ')


def normalize_note_url(note_id, url='', xsec_token=''):
    clean_url = str(url or '').strip()
    if clean_url.startswith('https://') or clean_url.startswith('http://'):
        return clean_url
    clean_id = str(note_id or '').strip().lower()
    token = str(xsec_token or '').strip()
    if NOTE_ID_RE.fullmatch(clean_id):
        if token:
            from urllib.parse import quote
            return (
                f'https://www.xiaohongshu.com/discovery/item/{clean_id}'
                f'?xsec_token={quote(token, safe="")}&xsec_source=pc_trdark'
            )
        return f'https://www.xiaohongshu.com/discovery/item/{clean_id}'
    return ''


def normalize_cover_url(url):
    text = str(url or '').strip()
    if not text:
        return ''
    if text.startswith('//'):
        text = 'https:' + text
    elif text.startswith('http://'):
        text = 'https://' + text[len('http://'):]
    if text.startswith('https://') or text.startswith('http://'):
        return text
    return ''


def detect_image_suffix(data):
    if not data or len(data) < 12:
        return ''
    if data[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    return ''


def _fetch_thumbnail_variant(url, referer):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'image/webp,image/jpeg,image/png,image/*,*/*;q=0.8',
    }
    if referer:
        headers['Referer'] = referer
    req = urllib.request.Request(url, headers=headers)
    for delay in (0.4, 1.0, None):
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = resp.read(MAX_THUMB_BYTES + 1)
            if len(data) > MAX_THUMB_BYTES:
                raise ValueError('缩略图体积超过限制。')
            if not detect_image_suffix(data):
                raise ValueError('缩略图返回了不支持的格式。')
            return data
        except HTTPError as exc:
            if delay is None or (exc.code != 429 and not 500 <= exc.code < 600):
                raise
        except (OSError, IncompleteRead):
            if delay is None:
                raise
        sleep(delay)


def _default_fetch_thumbnail(url):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        raise RuntimeError('离线模式禁止下载外部缩略图。')
    address = urlsplit(url)
    host = address.hostname or ''
    if host == 'ci.xiaohongshu.com' or host == 'xhscdn.com' or host.endswith('.xhscdn.com'):
        query = re.sub(
            r'(^|&)(imageView2/2/w/)(\d+)(?=/|&|$)',
            lambda match: match[1] + match[2] + ('480' if int(match[3]) > 540 else match[3]),
            address.query,
        )
        smaller = address._replace(query=query).geturl()
    else:
        smaller = url
    for candidate in dict.fromkeys((smaller, url)):
        for referer in ('https://ark.xiaohongshu.com/', 'https://chengfeng.xiaohongshu.com/', None):
            try:
                return _fetch_thumbnail_variant(candidate, referer)
            except HTTPError as exc:
                if exc.code == 403 and referer is not None:
                    continue
                if candidate == url:
                    raise
                break
            except (OSError, IncompleteRead, ValueError):
                if candidate == url:
                    raise
                break


def build_filter_summary(biz_type='', content_type='', rank_type='', extra=''):
    parts = [str(part or '').strip() for part in (biz_type, content_type, rank_type, extra)]
    return ' · '.join(part for part in parts if part)


def _clean_excel_text(value):
    text = str(value or '')
    return ILLEGAL_EXCEL_RE.sub('', text)


def export_notes_excel_bytes(rows):
    """Export minimal 2-column workbook: 笔记标题 + 跳转链接."""
    wb = Workbook()
    ws = wb.active
    ws.title = '采集笔记'
    header_fill = PatternFill(start_color='EAF3EE', end_color='EAF3EE', fill_type='solid')
    header_font = Font(name='Microsoft YaHei UI', size=11, bold=True, color='1D5E52')
    body_font = Font(name='Microsoft YaHei UI', size=10, color='243247')
    link_font = Font(name='Microsoft YaHei UI', size=10, color='1D5E52', underline='single')

    ws.append(['笔记标题', '跳转链接'])
    for col in (1, 2):
        cell = ws.cell(row=1, column=col)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical='center')
    ws.row_dimensions[1].height = 26

    for index, row in enumerate(rows, start=2):
        title = _clean_excel_text(row.get('title') or '').strip() or '无笔记标题'
        url = _clean_excel_text(row.get('url') or '').strip()
        title_cell = ws.cell(row=index, column=1, value=title)
        title_cell.data_type = 's'
        title_cell.font = body_font
        title_cell.alignment = Alignment(vertical='center')

        link_cell = ws.cell(row=index, column=2, value=url)
        link_cell.alignment = Alignment(vertical='center')
        if url.startswith('http://') or url.startswith('https://'):
            link_cell.hyperlink = url
            link_cell.font = link_font
        else:
            link_cell.font = body_font
        ws.row_dimensions[index].height = 22

    ws.column_dimensions['A'].width = 56
    ws.column_dimensions['B'].width = 76
    ws.freeze_panes = 'A2'

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def export_notes_excel(rows, destination):
    path = Path(destination)
    data = export_notes_excel_bytes(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f'.{uuid4().hex[:8]}.tmp')
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return path


class PeerCollection:
    def __init__(self, library):
        self.library = library

    @property
    def thumbs_root(self):
        return self.library.root / THUMB_DIR_NAME

    def resolve_thumbnail(self, rel_path):
        text = str(rel_path or '').strip()
        if not text:
            return None
        root = self.thumbs_root.resolve()
        candidate = (self.library.root / text).resolve()
        if not candidate.is_relative_to(root):
            return None
        return candidate if candidate.is_file() else None

    def record_result(self, track_id, source_key, payload, *, collected_at=None):
        if not track_id:
            raise ValueError('请先选择一个赛道。')
        if source_key not in SOURCE_BY_KEY:
            raise ValueError(f'不支持的采集入口：{source_key}')
        if not isinstance(payload, dict):
            raise ValueError('采集结果格式无效。')

        stamp = collected_at or now_beijing_iso()
        meta = payload.get('filters') if isinstance(payload.get('filters'), dict) else {}
        biz_type = str(meta.get('bizType') or payload.get('biz_type') or '').strip()
        content_type = str(meta.get('contentType') or payload.get('content_type') or '').strip()
        rank_type = str(meta.get('rankType') or payload.get('rank_type') or '').strip()
        extra = str(meta.get('extra') or '').strip()
        filter_summary = str(payload.get('filter_summary') or '').strip() or build_filter_summary(
            biz_type, content_type, rank_type, extra
        )
        page_count = int(payload.get('pageCount') or payload.get('page_count') or 0)
        raw_items = payload.get('items') if isinstance(payload.get('items'), list) else []
        state = str(payload.get('state') or 'complete').strip()
        if state not in ('complete', 'partial', 'failed'):
            state = 'failed' if payload.get('reason') and not raw_items else 'complete'
        message = str(payload.get('reason') or payload.get('message') or '').strip()

        normalized = []
        seen_in_batch = set()
        batch_dups = 0
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            note_id = str(item.get('noteId') or item.get('note_id') or '').strip().lower()
            if not NOTE_ID_RE.fullmatch(note_id):
                continue
            url = normalize_note_url(
                note_id,
                item.get('url') or '',
                item.get('xsecToken') or item.get('xsec_token') or '',
            )
            if not url:
                continue
            if note_id in seen_in_batch:
                batch_dups += 1
                continue
            seen_in_batch.add(note_id)
            title = str(item.get('title') or item.get('noteTitle') or '').strip() or '无笔记标题'
            raw_rank = item.get('rank')
            try:
                rank_pos = int(raw_rank) if raw_rank is not None and str(raw_rank).strip() != '' else None
            except (TypeError, ValueError):
                rank_pos = None
            item_content = content_type
            if not item_content and item.get('noteType') in (1, 2, '1', '2'):
                item_content = '视频' if str(item.get('noteType')) == '2' else '图文'
            cover_url = normalize_cover_url(
                item.get('coverUrl') or item.get('cover_url') or item.get('noteImage') or ''
            )
            normalized.append({
                'note_id': note_id,
                'title': title,
                'url': url,
                'cover_url': cover_url,
                'biz_type': biz_type,
                'content_type': item_content,
                'rank_type': rank_type,
                'rank_position': rank_pos,
                'author': str(item.get('author') or item.get('userNickname') or '').strip(),
                'publish_time': str(item.get('publishTime') or item.get('notePublishTime') or '').strip(),
            })

        def save(c):
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM tracks WHERE id=?', (track_id,)).fetchone():
                raise ValueError('当前赛道不存在，请刷新后重试。')
            # Deduplicate against ALL previously seen notes in this track (including dismissed ones)
            existing_map = {
                row[0]: {'id': row[1], 'dismissed': row[2], 'cover_url': row[3], 'cover_path': row[4],
                         'source_key': row[5], 'url': row[6]}
                for row in c.execute(
                    'SELECT note_id, id, dismissed, cover_url, cover_path, source_key, url '
                    'FROM peer_collected_notes WHERE track_id=?',
                    (track_id,),
                ).fetchall()
            }
            to_insert = []
            healed_rows = []
            existing_dups = 0
            for item in normalized:
                prev = existing_map.get(item['note_id'])
                if prev is not None:
                    existing_dups += 1
                    if (not prev['dismissed'] and source_key == prev['source_key'] == 'content_square' and
                            prev['url'] == normalize_note_url(item['note_id']) and item['url'] != prev['url']):
                        c.execute('UPDATE peer_collected_notes SET url=? WHERE id=?', (item['url'], prev['id']))
                    # Backfill missing cover_url/thumbnail for already-collected active notes without duplicating
                    if prev['dismissed'] == 0 and item['cover_url']:
                        needs_url = not prev['cover_url']
                        needs_file = not self.resolve_thumbnail(prev['cover_path'])
                        if needs_url:
                            c.execute(
                                'UPDATE peer_collected_notes SET cover_url=? WHERE id=?',
                                (item['cover_url'], prev['id']),
                            )
                        if needs_url or needs_file:
                            healed_rows.append(
                                {'id': prev['id'], 'note_id': item['note_id'], 'cover_url': item['cover_url']}
                            )
                    continue
                to_insert.append(item)

            run_id = uuid4().hex
            scanned_count = len(raw_items)
            added_count = len(to_insert)
            skipped_count = existing_dups + batch_dups
            final_message = message
            if not final_message and state == 'complete':
                final_message = f'共扫描 {scanned_count} 条，新增 {added_count} 条，跳过重复 {skipped_count} 条'

            c.execute(
                '''INSERT INTO peer_collection_runs
                   (id, track_id, source_key, biz_type, content_type, rank_type, filter_summary,
                    page_count, scanned_count, added_count, skipped_count, state, message, collected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    run_id,
                    track_id,
                    source_key,
                    biz_type,
                    content_type,
                    rank_type,
                    filter_summary,
                    page_count,
                    scanned_count,
                    added_count,
                    skipped_count,
                    state,
                    final_message,
                    stamp,
                ),
            )
            new_rows = []
            for item in to_insert:
                row_id = uuid4().hex
                c.execute(
                    '''INSERT INTO peer_collected_notes
                       (id, track_id, note_id, title, url, source_key, biz_type, content_type,
                        rank_type, rank_position, author, publish_time, first_run_id, collected_at,
                        cover_url, cover_path, dismissed)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0)''',
                    (
                        row_id,
                        track_id,
                        item['note_id'],
                        item['title'],
                        item['url'],
                        source_key,
                        item['biz_type'],
                        item['content_type'],
                        item['rank_type'],
                        item['rank_position'],
                        item['author'],
                        item['publish_time'],
                        run_id,
                        stamp,
                        item['cover_url'],
                    ),
                )
                if item['cover_url']:
                    new_rows.append({'id': row_id, 'note_id': item['note_id'], 'cover_url': item['cover_url']})
            thumb_rows = list(new_rows) + healed_rows
            missing_cover_urls = sum(1 for item in normalized if not item['cover_url'])
            return {
                'run_id': run_id,
                'source_key': source_key,
                'scanned': scanned_count,
                'added': added_count,
                'skipped': skipped_count,
                'page_count': page_count,
                'state': state,
                'filter_summary': filter_summary,
                'message': final_message,
                'collected_at': stamp,
                'new_rows': new_rows,
                'thumb_rows': thumb_rows,
                'healed_thumbs': len(healed_rows),
                'missing_cover_urls': missing_cover_urls,
            }

        with self.library.lock:
            return self.library.db.submit(save).result()

    def pending_thumbnails(self, track_id, source_key=None):
        if not track_id:
            return []
        clauses = ['track_id=?', 'dismissed=0', "cover_url != ''"]
        params = [track_id]
        if source_key:
            clauses.append('source_key=?')
            params.append(source_key)
        rows = self.library.query(
            f"SELECT id, note_id, cover_url, cover_path FROM peer_collected_notes WHERE {' AND '.join(clauses)}",
            tuple(params),
        )
        missing = []
        for row in rows:
            if not self.resolve_thumbnail(row.get('cover_path')):
                missing.append({'id': row['id'], 'note_id': row['note_id'], 'cover_url': row['cover_url']})
        return missing

    def download_thumbnails(
        self,
        track_id,
        items,
        *,
        fetcher=None,
        on_progress=None,
        stop_event=None,
        max_workers=6,
    ):
        """Download cover thumbnails concurrently and persist relative paths under peer-thumbs/<track_id>/."""
        targets = [
            item
            for item in (items or [])
            if isinstance(item, dict) and item.get('id') and item.get('note_id') and item.get('cover_url')
        ]
        if not track_id or not targets:
            return {'total': 0, 'downloaded': 0, 'failed': 0}

        fetch = fetcher or _default_fetch_thumbnail
        safe_track = re.sub(r'[^a-zA-Z0-9_-]', '_', str(track_id))
        dest_dir = self.thumbs_root / safe_track
        dest_dir.mkdir(parents=True, exist_ok=True)

        downloaded = 0
        failed = 0
        saved_updates = []

        def fetch_one(item):
            if stop_event is not None and stop_event.is_set():
                return None
            url = normalize_cover_url(item['cover_url'])
            if not url:
                return None
            data = fetch(url)
            if stop_event is not None and stop_event.is_set():
                return None
            suffix = detect_image_suffix(data)
            if not suffix:
                raise ValueError('返回内容不是有效图片。')
            note_id = str(item['note_id']).strip().lower()
            filename = f'{note_id}{suffix}'
            target = dest_dir / filename
            tmp = dest_dir / f'{note_id}.{uuid4().hex[:6]}.tmp'
            try:
                tmp.write_bytes(data)
                tmp.replace(target)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
            rel = target.relative_to(self.library.root).as_posix()
            return (item['id'], rel)

        def flush_updates(batch):
            if not batch:
                return

            def write(c):
                c.execute('BEGIN IMMEDIATE')
                for row_id, rel in batch:
                    c.execute(
                        'UPDATE peer_collected_notes SET cover_path=? WHERE id=? AND track_id=? AND dismissed=0',
                        (rel, row_id, track_id),
                    )

            with self.library.lock:
                self.library.db.submit(write).result()

        total = len(targets)
        done = 0
        pending_notify = []
        with ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix='peer-thumb') as pool:
            futures = {pool.submit(fetch_one, item): item for item in targets}
            for fut in as_completed(futures):
                if stop_event is not None and stop_event.is_set():
                    break
                done += 1
                try:
                    pair = fut.result()
                    if pair:
                        saved_updates.append(pair)
                        pending_notify.append(pair)
                        downloaded += 1
                    else:
                        failed += 1
                except Exception:
                    failed += 1
                if len(saved_updates) >= 6 or done == total:
                    flush_updates(saved_updates)
                    saved_updates.clear()
                    if on_progress:
                        try:
                            on_progress(done, total, downloaded, failed, list(pending_notify))
                        except TypeError:
                            on_progress(done, total, downloaded, failed)
                        except Exception:
                            pass
                    pending_notify.clear()

        if saved_updates:
            flush_updates(saved_updates)
            if on_progress and pending_notify:
                try:
                    on_progress(done, total, downloaded, failed, list(pending_notify))
                except TypeError:
                    on_progress(done, total, downloaded, failed)
                except Exception:
                    pass

        return {'total': total, 'downloaded': downloaded, 'failed': failed}

    def source_stats(self, track_id):
        if not track_id:
            return [
                {
                    **src,
                    'total_notes': 0,
                    'unexported_notes': 0,
                    'exported_notes': 0,
                    'run_count': 0,
                    'last_collected_at': '',
                    'last_added': 0,
                    'last_scanned': 0,
                    'last_skipped': 0,
                    'last_filter_summary': '',
                    'last_state': '',
                }
                for src in SOURCES
            ]

        note_counts = {
            row['source_key']: row
            for row in self.library.query(
                "SELECT source_key, COUNT(*) AS total, SUM(exported_at = '') AS unexported "
                'FROM peer_collected_notes '
                'WHERE track_id=? AND dismissed=0 GROUP BY source_key',
                (track_id,),
            )
        }
        run_counts = {
            row['source_key']: row['cnt']
            for row in self.library.query(
                "SELECT source_key, COUNT(*) AS cnt FROM peer_collection_runs "
                "WHERE track_id=? AND state IN ('complete','partial') GROUP BY source_key",
                (track_id,),
            )
        }
        latest_runs = {}
        for row in self.library.query(
            '''SELECT source_key, collected_at, added_count, scanned_count, skipped_count,
                      filter_summary, state
               FROM peer_collection_runs
               WHERE track_id=? AND state IN ('complete','partial')
               ORDER BY collected_at DESC, rowid DESC''',
            (track_id,),
        ):
            latest_runs.setdefault(row['source_key'], row)

        result = []
        for src in SOURCES:
            key = src['key']
            latest = latest_runs.get(key) or {}
            counts = note_counts.get(key, {})
            total = int(counts.get('total') or 0)
            unexported = int(counts.get('unexported') or 0)
            result.append({
                **src,
                'total_notes': total,
                'unexported_notes': unexported,
                'exported_notes': total - unexported,
                'run_count': int(run_counts.get(key, 0)),
                'last_collected_at': latest.get('collected_at', ''),
                'last_added': int(latest.get('added_count', 0)),
                'last_scanned': int(latest.get('scanned_count', 0)),
                'last_skipped': int(latest.get('skipped_count', 0)),
                'last_filter_summary': latest.get('filter_summary', ''),
                'last_state': latest.get('state', ''),
            })
        return result

    def list_runs(self, track_id, source_key=None, limit=50):
        if not track_id:
            return []
        sql = (
            'SELECT id, track_id, source_key, biz_type, content_type, rank_type, filter_summary, '
            'page_count, scanned_count, added_count, skipped_count, state, message, collected_at '
            'FROM peer_collection_runs WHERE track_id=?'
        )
        params = [track_id]
        if source_key:
            sql += ' AND source_key=?'
            params.append(source_key)
        sql += ' ORDER BY collected_at DESC, rowid DESC LIMIT ?'
        params.append(int(limit))
        return self.library.query(sql, tuple(params))

    def filter_options(self, track_id, source_key=None):
        if not track_id:
            return {'biz_types': [], 'content_types': [], 'rank_types': []}
        where = 'WHERE track_id=? AND dismissed=0'
        params = [track_id]
        if source_key:
            where += ' AND source_key=?'
            params.append(source_key)
        options = {}
        for col, key in (('biz_type', 'biz_types'), ('content_type', 'content_types'), ('rank_type', 'rank_types')):
            rows = self.library.query(
                f"SELECT DISTINCT {col} AS val FROM peer_collected_notes {where} AND {col} != '' ORDER BY {col}",
                tuple(params),
            )
            options[key] = [row['val'] for row in rows]
        return options

    def list_notes(
        self,
        track_id,
        *,
        source_key=None,
        run_id=None,
        biz_type=None,
        content_type=None,
        rank_type=None,
        keyword='',
        export_status='all',
    ):
        if not track_id:
            return []
        clauses = ['track_id=?', 'dismissed=0']
        params = [track_id]
        if source_key:
            clauses.append('source_key=?')
            params.append(source_key)
        if run_id:
            clauses.append('first_run_id=?')
            params.append(run_id)
        if biz_type:
            clauses.append('biz_type=?')
            params.append(biz_type)
        if content_type:
            clauses.append('content_type=?')
            params.append(content_type)
        if rank_type:
            clauses.append('rank_type=?')
            params.append(rank_type)
        if export_status == 'unexported':
            clauses.append("exported_at = ''")
        elif export_status == 'exported':
            clauses.append("exported_at != ''")
        kw = str(keyword or '').strip()
        if kw:
            clauses.append('(title LIKE ? OR note_id LIKE ? OR author LIKE ?)')
            like = f'%{kw}%'
            params.extend([like, like, like])
        sql = (
            'SELECT id, track_id, note_id, title, url, source_key, biz_type, content_type, '
            'rank_type, rank_position, author, publish_time, first_run_id, collected_at, '
            'cover_url, cover_path, exported_at '
            f"FROM peer_collected_notes WHERE {' AND '.join(clauses)} "
            'ORDER BY collected_at DESC, COALESCE(rank_position, 999999) ASC, rowid ASC'
        )
        return self.library.query(sql, tuple(params))

    def mark_exported(self, track_id, row_ids, exported_at=None) -> int:
        return self._set_exported_at(track_id, row_ids, exported_at or now_beijing_iso())

    def clear_exported(self, track_id, row_ids) -> int:
        return self._set_exported_at(track_id, row_ids, '')

    def _set_exported_at(self, track_id, row_ids, stamp):
        if not track_id or not row_ids:
            return 0
        ids = list(dict.fromkeys(str(row_id) for row_id in row_ids if row_id))
        if not ids:
            return 0

        def update(conn):
            conn.execute('BEGIN IMMEDIATE')
            count = 0
            for start in range(0, len(ids), 900):
                batch = ids[start:start + 900]
                placeholders = ','.join('?' for _ in batch)
                count += conn.execute(
                    'UPDATE peer_collected_notes SET exported_at=? '
                    f'WHERE track_id=? AND dismissed=0 AND id IN ({placeholders})',
                    (stamp, track_id, *batch),
                ).rowcount
            return count

        with self.library.lock:
            return self.library.db.submit(update).result()

    def delete_notes(self, track_id, row_ids):
        """Soft-dismiss unwanted notes so they disappear from UI/export AND stay skipped on future scrapes."""
        ids = list(dict.fromkeys(str(row_id) for row_id in row_ids if row_id))
        if not track_id or not ids:
            return 0

        def remove(c):
            c.execute('BEGIN IMMEDIATE')
            paths = []
            count = 0
            for start in range(0, len(ids), 900):
                batch = ids[start:start + 900]
                placeholders = ','.join('?' for _ in batch)
                where = f'track_id=? AND dismissed=0 AND id IN ({placeholders})'
                params = (track_id, *batch)
                paths.extend(row[0] for row in c.execute(
                    f"SELECT cover_path FROM peer_collected_notes WHERE {where} AND cover_path != ''", params,
                ))
                count += c.execute(
                    f"UPDATE peer_collected_notes SET dismissed=1, cover_path='' WHERE {where}", params,
                ).rowcount
            return count, paths

        with self.library.lock:
            count, paths = self.library.db.submit(remove).result()

        for rel in paths:
            file_path = self.resolve_thumbnail(rel)
            if file_path is not None:
                try:
                    file_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return count
