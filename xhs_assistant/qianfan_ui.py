"""Browse the local platform ledger and confirm a candidate against a draft."""
from datetime import date, datetime
from difflib import SequenceMatcher
from hashlib import sha256
import json
import os
import sys
from time import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .qianfan import (BEIJING, START, Qianfan, beijing_time, collected_accounts, dispatch_in_window,
                      matching_dispatches, missing, note_identity, title_key, yesterday)
from . import qianfan_edge as edge


class QianfanWidget(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索日期、账号、标题、笔记 ID 或商品 ID')
        self.search.returnPressed.connect(self.refresh)
        controls.addWidget(self.search, 1)
        for label, action in [('查询', self.refresh), ('复制笔记 ID 和商品 ID', self.copy_ids),
                              ('确认关联成稿', self.associate), ('配置 / 暂停采集', self.configure),
                              ('立即采集', lambda: self.start(yesterday())), ('补采指定日期', self.backfill)]:
            button = QPushButton(label)
            button.clicked.connect(action)
            controls.addWidget(button)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(['标题', '笔记 ID', '发布账号', '关联商品 ID', '发布时间', '本地成稿'])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.table, 1)
        self.job = None
        self.auto_retry_after = None
        self.timer = QTimer(self, interval=5000)
        self.timer.timeout.connect(self.poll)
        self.timer.timeout.connect(self.poll_products)
        self.timer.start()

    def settings(self):
        return json.loads(self.host.service.db.get('qianfan_edge', '{}'))

    def configure(self):
        settings = self.settings()
        if settings.get('enabled') and edge.valid_binding(settings.get('binding')):
            settings['enabled'] = False
            self.host.service.db.set('qianfan_edge', json.dumps(settings))
            self.cancel()
            self.status.setText('自动采集已暂停。')
            return
        fields = [
            ('edge', 'Edge 可执行文件完整路径', r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'),
            ('profile', '个人配置目录名（从 edge://version 的配置文件路径末尾获取）', 'Default'),
            ('store', '千帆店铺显示名称', 'Sylux.寻光的店'),
            ('extension', '已加载 edge-qianfan 目录后显示的扩展 ID', ''),
            ('binding', '从指定 Edge 用户目录的千帆扩展「选项」页复制绑定码', ''),
        ]
        for name, label, default in fields:
            value, ok = QInputDialog.getText(self, '千帆 Edge 设置', label, text=settings.get(name, default))
            if not ok:
                return
            settings[name] = value.strip()
        from pathlib import Path
        if not Path(settings['edge']).is_file() or Path(settings['edge']).name.lower() != 'msedge.exe' or not settings['profile']:
            self.status.setText('Edge 路径或配置目录名无效。')
            return
        if not edge.valid_binding(settings['binding']):
            self.status.setText('绑定码无效，请打开指定 Edge 用户目录的扩展选项重新复制。')
            return
        try:
            edge.register(settings['extension'])
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        settings['enabled'] = True
        settings['accepted'] = True
        self.host.service.db.set('qianfan_edge', json.dumps(settings))
        self.status.setText('昨日自动采集已启用。北京时间 12:00 起检查，午后启动时立即检查。')

    def backfill(self):
        value, ok = QInputDialog.getText(self, '补采指定日期', '统计日期（YYYY-MM-DD）',
                                         text=yesterday().isoformat())
        if ok:
            try:
                self.start(date.fromisoformat(value))
            except ValueError:
                self.status.setText('请输入有效日期。')

    def start(self, target):
        settings = self.settings()
        if self.job or not settings.get('extension') or not START <= target <= yesterday():
            self.status.setText('请先设置 Edge，并选择有效日期。已有采集时请等待完成。')
            return
        try:
            self.job = edge.enqueue(target, settings)
            self.job['accepted'] = bool(settings.get('accepted')) and target == yesterday()
            self.job['library'] = self.host.service
            self.status.setText(f'正在读取 {target} 的千帆数据…')
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))

    def cancel(self):
        if self.job:
            edge.release(self.job)
            self.job = None

    def poll(self):
        if self.job:
            job = self.job
            if job['library'] is not self.host.service:
                self.cancel()
                return
            result_path = edge.mailbox() / (job['id'] + '.json')
            if not result_path.exists() and datetime.now(BEIJING) < datetime.fromisoformat(job['expires']):
                return
            try:
                result = (json.loads(result_path.read_text(encoding='utf-8')) if result_path.exists()
                          else {'reason': '等待 Edge 扩展超时。'})
                if job['accepted']:
                    count = Qianfan(job['library']).ingest(job['target'], result.get('actual', ''), result.get('entries', []),
                                                  verified=result.get('verified') is True, reason=result.get('reason', ''))
                self.refresh()
                if job['accepted']:
                    if result.get('verified') is True and result.get('actual') == job['target'] and not result.get('reason'):
                        self.status.setText(f"已登记 {job['target']} 的 {count} 篇商品笔记")
                    else:
                        self.status.setText(result.get('reason') or '采集范围未通过核验。')
                else:
                    entries = result.get('entries', [])
                    reason = result.get('reason')
                    if entries:
                        self.show_preview(entries)
                        self.status.setText(reason or f"预览 · {len(entries)} 篇")
                    else:
                        message = reason or '本次预览没有返回笔记。'
                        self.status.setText(f"{job['target']} · {message} 本地台账仍显示在下方。")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.status.setText(str(exc))
            finally:
                finished = datetime.now(BEIJING)
                if job['accepted'] and finished.hour >= 12 and job['target'] == yesterday().isoformat():
                    self.auto_retry_after = finished + edge.RETRY_INTERVAL
                self.cancel()
                result_path.unlink(missing_ok=True)
            return
        settings = self.settings()
        if settings.get('accepted') and settings.get('enabled'):
            if not edge.valid_binding(settings.get('binding')):
                self.status.setText('千帆自动采集等待重新配置 Edge 用户目录绑定码。')
                return
            moment = datetime.now(BEIJING)
            retry_after = self.auto_retry_after
            target = self.host.service.db.submit(lambda c: edge.due(c, moment, retry_after)).result()
            if target:
                # A launch or result-processing error may leave no database run.
                self.auto_retry_after = moment + edge.RETRY_INTERVAL
                self.start(target)

    def poll_products(self):
        from . import manual_notes
        if manual_notes.ENABLED or os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            return
        settings = self.settings()
        if not settings.get('store') or not edge.valid_binding(settings.get('binding')):
            return
        try:
            root = edge.mailbox()
            extension = settings.get('extension')
            inbox = edge.product_inbox(root, extension, settings['binding'])
            if not edge.owns_product_bridge(root, extension):
                return
            library = self.host.service
            target = sha256(str(library.root).encode()).hexdigest()
            ready = inbox / 'ready.json'
            receiver = {'target': target, 'store': settings['store'], 'program': sys.executable}
            if not ready.is_file() or json.loads(ready.read_text(encoding='utf-8')) != receiver:
                edge.write_json(ready, receiver)
            else:
                ready.touch()
            if self.host.future is not None:
                return
            for receipt in inbox.glob('*.result'):
                if time() - receipt.stat().st_mtime > 86400:
                    receipt.unlink(missing_ok=True)
            for queued in sorted(inbox.glob('*.request'), key=lambda path: path.stat().st_mtime):
                envelope = json.loads(queued.read_text(encoding='utf-8'))
                if envelope.get('target') != target:
                    continue
                receipt = queued.with_suffix('.result')
                if receipt.is_file():
                    queued.unlink(missing_ok=True)
                    continue
                if time() - queued.stat().st_mtime > 600:
                    stored = library.query('SELECT draft_id FROM qianfan_product_pushes WHERE id=?', (queued.stem,))
                    result = ({'state': 'done', 'draft_id': stored[0]['draft_id']} if stored else
                              {'state': 'failed', 'error': '接收超时，请重新推送。'})
                    edge.write_json(receipt, result)
                    queued.unlink(missing_ok=True)
                    continue
                track = self.host.current_track()

                def work():
                    from .qianfan_products import push
                    return push(library, track, queued.stem, envelope['product'])

                def reply(value):
                    edge.write_json(receipt, value)
                    queued.unlink(missing_ok=True)

                def done(value):
                    reply({'state': 'done', 'draft_id': value['draft_id']})
                    if value['product_id'] and not self.host.current_track():
                        self.host.refresh_all(value['track_id'], pushed=value)
                        return
                    if value['track_id'] == self.host.current_track() and value['product_id']:
                        self.host.production.skill_workspace.refresh_product_views(reload=False)
                        self.host.production.creation_finished([value['draft_id']], product_id=value['product_id'])
                    track_name = library.query('SELECT name FROM tracks WHERE id=?', (value['track_id'],))
                    label = track_name[0]['name'] if track_name else ''
                    self.host.status.setText(f'千帆商品已加入「{label}」的任务清单。')

                def failed(exc):
                    stored = library.query('SELECT draft_id FROM qianfan_product_pushes WHERE id=?', (queued.stem,))
                    if stored:
                        reply({'state': 'done', 'draft_id': stored[0]['draft_id']})
                    else:
                        reply({'state': 'failed', 'error': str(exc)})

                self.host.busy(work, done, failed)
                break
        except (OSError, ValueError, KeyError) as exc:
            self.status.setText(str(exc))

    def show_preview(self, entries):
        self.table.setRowCount(len(entries))
        for index, row in enumerate(entries):
            values = (row['title'], row['id'], row['account_name'],
                      '、'.join(row['products']), row['published_at'], '采集预览')
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(value))

    def refresh(self):
        library = self.host.service
        absent = library.db.submit(missing).result()
        query = self.search.text().strip()
        identity = note_identity(query)
        terms = (identity or query).casefold().split()
        ledger = library.query('''SELECT n.*, GROUP_CONCAT(p.product_id, '、') AS products
            FROM qianfan_notes n JOIN qianfan_products p ON p.note_id=n.id
            GROUP BY n.id ORDER BY n.published_at DESC, n.id''')
        ledger = [row for row in ledger if all(term in ' '.join(str(v) for v in row.values()).casefold() for term in terms)]
        self.table.setRowCount(len(ledger))
        for index, row in enumerate(ledger):
            for col, key in enumerate(('title', 'id', 'account_name', 'products', 'published_at', 'draft_id')):
                self.table.setItem(index, col, QTableWidgetItem(str(row[key] or '')))
        self.status.setText(f'{len(ledger)} 篇 · 欠采 {len(absent)} 天' +
                            (f' · 最早欠采 {absent[0]}' if absent else ''))

    def copy_ids(self):
        row = self.table.currentRow()
        if row >= 0:
            QApplication.clipboard().setText(self.table.item(row, 1).text() + '\n' + self.table.item(row, 3).text())

    def associate(self):
        row = self.table.currentRow()
        if row < 0:
            return
        note = self.table.item(row, 1).text()
        choices = self.host.service.query('''SELECT d.id, d.product_id, r.snapshot, p.external_id
            FROM drafts d JOIN reviews r ON r.draft_id=d.id AND r.valid=1
            JOIN products p ON p.id=d.product_id
            JOIN qianfan_products q ON q.product_id=p.external_id AND q.note_id=?
            WHERE NOT EXISTS(SELECT 1 FROM qianfan_notes n WHERE n.draft_id=d.id)
            ORDER BY d.rowid DESC''', (note,))
        if not choices:
            self.status.setText('找不到同商品的已确认本地成稿。')
            return
        account = self.host.service.query(
            'SELECT id,account_name,account_id,published_at,title FROM qianfan_notes WHERE id=?', (note,))[0]
        dispatches = self.host.service.db.submit(lambda c: matching_dispatches(c, account, collected_accounts(c))).result()
        published = beijing_time(account['published_at'])
        title = title_key(account['title'])

        def rank(dispatch):
            sent_at = beijing_time(dispatch['sent_at'])
            similarity = SequenceMatcher(None, title, title_key(dispatch['title'])).ratio()
            return not dispatch_in_window(dispatch, published), -similarity, abs(sent_at - published)

        sent = {}
        for dispatch in sorted(dispatches, key=rank):
            sent.setdefault(dispatch['draft_id'], dispatch)
        choices.sort(key=lambda item: (0, rank(sent[item['id']])) if item['id'] in sent else (1, ()))
        labels = []
        for item in choices:
            dispatch = sent.get(item['id'])
            snapshot = json.loads(item['snapshot'])
            title = dispatch['title'] if dispatch else snapshot['copy']['title']
            stamp = f"分发 {beijing_time(dispatch['sent_at']):%Y-%m-%d %H:%M:%S}" if dispatch else '无匹配分发记录'
            labels.append(f"{title} · {stamp} · {item['id']}")
        summary = ' · '.join(self.table.item(row, col).text() for col in (0, 2, 3, 4))
        label, ok = QInputDialog.getItem(self, '确认关联成稿', summary, labels, editable=False)
        if not ok:
            return
        try:
            Qianfan(self.host.service).manual(note, choices[labels.index(label)]['id'])
            self.refresh()
        except ValueError as exc:
            QMessageBox.warning(self, '无法确认', str(exc))
