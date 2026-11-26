"""Final preview with persistent image arrangement and explicit copy editing."""
from html import escape
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import Qt, QSize, QSignalBlocker, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSplitter, QTextBrowser, QDialog, QScrollArea, QPlainTextEdit)

from .library_ui import Gallery
from .production_ui import ImagePreview
from .title_policy import title_hint
from .topics import parse_topics


class ReviewPreview(QWidget):
    def __init__(self, flow):
        super().__init__()
        self.flow = flow
        self.slots = []
        self.signature = None
        self.before = None
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        self.issues = QFrame(); self.issues.setObjectName('reviewIssues')
        self.issues.setStyleSheet('QFrame#reviewIssues { background:#fff8ec; border:1px solid #ead8b4; border-radius:8px; }')
        problems = QVBoxLayout(self.issues)
        self.issue_rows = []
        for index in range(3):
            row = QWidget(); line = QHBoxLayout(row); line.setContentsMargins(0, 0, 0, 0)
            text = QLabel(); text.setWordWrap(True); line.addWidget(text, 1)
            action = QPushButton(['编辑文案', '检查图片', '查看处理'][index])
            action.clicked.connect(lambda checked=False, i=index: self.edit_words() if i == 0 else flow.switch(i))
            line.addWidget(action); problems.addWidget(row); self.issue_rows.append((row, text))
        layout.addWidget(self.issues)
        self.split = QSplitter(Qt.Horizontal); self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        pictures = QFrame(); pictures.setObjectName('flowCard'); left = QVBoxLayout(pictures)
        left.setContentsMargins(20, 18, 20, 16); left.setSpacing(12)
        toolbar = QHBoxLayout(); left.addLayout(toolbar)
        self.image_toolbar = toolbar
        self.counter = QLabel(); self.counter.setObjectName('sectionHeading'); toolbar.addWidget(self.counter, 1)
        self.zoom = QPushButton('放大检查'); toolbar.addWidget(self.zoom); self.zoom.clicked.connect(self.enlarge)
        self.open_directory = QPushButton('打开对应目录')
        toolbar.addWidget(self.open_directory)
        self.open_directory.clicked.connect(self.reveal_image)
        self.image = ImagePreview(); self.image.setMinimumHeight(230)
        self.image.setAccessibleName('成稿最终图片，按住鼠标或空格对比处理前')
        self.image.setStyleSheet('background:#f4f6f4; border-radius:8px;')
        left.addWidget(self.image, 1)
        self.hint = QLabel(); self.hint.setWordWrap(True); left.addWidget(self.hint)
        self.provenance = QLabel(); self.provenance.setWordWrap(True)
        self.provenance.setTextFormat(Qt.PlainText);left.addWidget(self.provenance)
        self.gallery = Gallery(); self.gallery.setIconSize(QSize(60, 68))
        self.gallery.setSpacing(4); self.gallery.setGridSize(QSize(86, 94))
        self.gallery.setMinimumHeight(116); self.gallery.setMaximumHeight(116)
        self.gallery.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.gallery.setWrapping(False); self.gallery.setAccessibleName('成稿图片顺序，第一张为封面')
        self.gallery.setToolTip('点击切换图片；右键可前移、后移、设为首图或删除图片。')
        self.gallery.currentRowChanged.connect(self.select_image)
        self.gallery.itemDoubleClicked.disconnect()
        self.gallery.itemDoubleClicked.connect(lambda _: self.enlarge())
        left.addWidget(self.gallery)
        from .image_context_menu import ImageContextMenu,production_context,editable
        self.image_menu=ImageContextMenu(self.gallery,
            lambda:production_context(flow.ui,self.gallery,self.slots),lambda:editable(flow.ui),
            self.change_image,lambda text:flow.message.setText(text))
        self.split.addWidget(pictures)
        words = QFrame(); words.setObjectName('flowCard'); right = QVBoxLayout(words)
        right.setContentsMargins(24, 18, 24, 18); right.setSpacing(14)
        header = QHBoxLayout(); right.addLayout(header)
        title = QLabel('笔记成稿'); title.setObjectName('sectionHeading'); header.addWidget(title, 1)
        self.edit_copy = QPushButton('编辑模式'); header.addWidget(self.edit_copy)
        self.edit_copy.clicked.connect(self.edit_words)
        self.metrics = QLabel(); right.addWidget(self.metrics)
        self.text = QTextBrowser(); self.text.setOpenLinks(False)
        self.text.setStyleSheet('background:white; border:0;')
        self.text.setAccessibleName('成稿标题、正文和话题'); self.text.setFrameShape(QFrame.NoFrame)
        right.addWidget(self.text, 1)
        self.product = QLabel(); self.product.setTextFormat(Qt.PlainText); self.product.setWordWrap(True)
        product_card=QFrame();product_card.setStyleSheet('background:#f4f7f5;border-radius:8px;')
        product_layout=QHBoxLayout(product_card);product_layout.setContentsMargins(12,10,12,10)
        self.product_image=QLabel('暂无图片');self.product_image.setFixedSize(76,76)
        self.product_image.setAlignment(Qt.AlignCenter);self.product_image.setAccessibleName('关联商品图片')
        product_layout.addWidget(self.product_image);product_layout.addWidget(self.product,1)
        right.addWidget(product_card)
        self.status = QLabel(); self.status.setWordWrap(True); right.addWidget(self.status)
        self.split.addWidget(words); self.split.setSizes([600, 460])

    def refresh(self, detail, values, state, slots):
        self.slots = slots
        pending = [not state.get(k) for k in ('copy', 'images', 'clean')]
        copy_problem = '文案已更新，请核对后确认成稿。'
        if not values.get('title', '').strip() or not values.get('body', '').strip():
            copy_problem = '标题或正文为空，请补充内容。'
        elif '超限' in title_hint(values['title']):
            copy_problem = title_hint(values['title'])
        messages = [copy_problem,
            '还没有图片，请先导入或制作图片。' if not slots else '当前图片尚未全部采用或确认。',
            f"图片处理中：已完成 {state.get('processed', 0)} / {len(slots)} 张。" if state.get('running') else
            f"当前用图中有 {len(slots)-state.get('processed', 0)} 张未完成去暗水印处理，请检查处理状态。"]
        for (row, text), missing, message in zip(self.issue_rows, pending, messages):
            row.setVisible(bool(detail) and missing); text.setText(message)
        self.issues.setVisible(bool(detail) and any(pending))
        title = escape(values.get('title') or '尚未填写标题')
        body = escape(values.get('body') or '尚未填写正文').replace('\n', '<br>')
        topics = '  '.join('#'+escape(t) for t in parse_topics(values.get('topics', '')))
        html = f'<h2 style="font-size:22px;color:#253d35">{title}</h2><p style="line-height:155%;font-size:15px">{body}</p><p style="color:#357869;font-size:14px">{topics}</p>'
        if getattr(self, '_html', None) != html:
            self.text.setHtml(html if detail else '选择一篇笔记查看成稿'); self._html = html
        self.metrics.setText(title_hint(values.get('title', ''))+f'  ·  {len(slots)} 张图片')
        product = detail['product'] if detail else {}
        self.product.setText('关联商品\n'+(product.get('name') or product.get('external_id') or '未选择商品')+'\n'+product.get('external_id', ''))
        from . import manual_notes
        if manual_notes.ENABLED:self.product.setText('普通图文笔记\n本次发布不挂商品')
        paths=detail.get('product_preview_paths',detail.get('product_paths',[])) if detail else []
        pix=QPixmap(str(paths[0])) if paths else QPixmap()
        self.product_image.clear()
        if pix.isNull():self.product_image.setText('暂无图片')
        else:self.product_image.setPixmap(pix.scaled(76,76,Qt.KeepAspectRatio,Qt.SmoothTransformation))
        self.status.setText('已确认成稿，可分发到手机。' if state.get('mobile_confirmed') else
            '请核对封面、图片细节和全文，再确认成稿。')
        signature = (detail['draft']['id'] if detail else None, tuple((s['id'], str(s['path'])) for s in slots))
        if signature != self.signature:
            old = self.gallery.currentRow()
            selected = self.signature[1][old][0] if self.signature and 0 <= old < len(self.signature[1]) else None
            self.signature = signature
            with QSignalBlocker(self.gallery):
                self.gallery.set_images([s['path'] for s in slots])
                for i in range(self.gallery.count()): self.gallery.item(i).setText('封面' if i == 0 else str(i+1))
                self.gallery.setCurrentRow(next((i for i,s in enumerate(slots) if s['id'] == selected), 0) if slots else -1)
        self.select_image(self.gallery.currentRow())

    def select_image(self, index):
        self.before = None
        ui = self.flow.ui
        enabled = bool(ui.detail) and ui.host.future is None and not ui.processing.running and not ui.copy.fill_locked
        valid = 0 <= index < len(self.slots)
        self.edit_copy.setEnabled(enabled and ui.copy.future is None)
        self.zoom.setEnabled(valid)
        self.open_directory.setEnabled(valid)
        if not valid:
            self.provenance.clear()
            self.image.display(); self.counter.setText('暂无图片'); self.hint.setText('请先完成图片制作。'); return
        slot = self.slots[index]
        ui.processing.media.refresh_records()
        self.provenance.setText(ui.processing.media.text_for(slot))
        self.provenance.setToolTip(ui.processing.media.details_for(slot))
        self.counter.setText(f"{'封面' if index == 0 else '图片'}  ·  {index+1} / {len(self.slots)}")
        lib = self.flow.ui.host.service
        jobs = lib.query("SELECT input_asset FROM image_jobs WHERE slot_id=? AND output_version=? AND state='succeeded' ORDER BY rowid DESC LIMIT 1", (slot['id'], slot['adopted_version_id']))
        if jobs:
            paths = lib.paths([jobs[0]['input_asset']])
            self.before = paths[0] if paths and paths[0].is_file() else None
        if self.before:
            self.image.set_comparison(self.before, slot['path'])
            self.hint.setText('按住大图或空格查看处理前 · 检查耳饰细节和画面损伤')
        else:
            self.image.display(slot['path']); self.hint.setText('当前最终用图 · 暂无可用的处理前对比')
        self.image.badge.setText('处理后 · 按住对比')

    def change_image(self, action):
        ui = self.flow.ui; index = self.gallery.currentRow()
        if (not ui.detail or ui.host.future is not None or ui.processing.running
                or ui.copy.fill_locked or not 0 <= index < len(self.slots)): return
        if not ui.flush_copy(): return
        ids = [s['id'] for s in self.slots]
        if action == 'delete':
            method, args = 'set_active', (ids[index], False)
        else:
            target = 0 if action == 'cover' else index + (-1 if action == 'previous' else 1)
            if not 0 <= target < len(ids) or target == index: return
            ids.insert(target, ids.pop(index)); method, args = 'reorder', (ids,)
        def done():
            self.flow.refresh()
            if action == 'delete':
                message = '图片已移除。可在“图文制作 → 图片管理 → 恢复移除图片”找回。'
            elif self.flow.index == 3:
                message = '新顺序已保存，请核对封面和图片顺序，然后确认成稿。'
            else:
                message = '新顺序已保存。点击「一键生成安卓 Live」可优先复用已有实况文件。'
            self.flow.message.setText(message)
        def failed(exc):
            self.select_image(self.gallery.currentRow())
            self.flow.message.setText('图片保存失败：'+str(exc))
        if ui.save_media(dict(ui.detail['draft']), method, args, done, failed):
            self.edit_copy.setEnabled(False)

    def edit_words(self):
        ui = self.flow.ui; copy = ui.copy
        if (not ui.detail or ui.host.future is not None or copy.fill_locked
                or copy.future is not None or not ui.flush_copy()): return
        track, key, revision = copy.track, copy.key, copy.current['revision']
        dialog = QDialog(self); dialog.setWindowTitle('编辑模式 · 标题、正文、话题'); dialog.resize(680, 620)
        layout = QVBoxLayout(dialog); editors = {}
        for field, label in [('title', '标题'), ('body', '正文'), ('topics', '话题（用中文/英文逗号或换行分隔，每项可带 #）')]:
            text = QLabel(label); layout.addWidget(text)
            editor = QPlainTextEdit(copy.values()[field]); editor.setTabChangesFocus(True)
            editor.setAccessibleName(label); text.setBuddy(editor)
            if field != 'body': editor.setMaximumHeight(85)
            layout.addWidget(editor, 1 if field == 'body' else 0); editors[field] = editor
        message = QLabel('保存后返回图文制作，重新审核确认当前文案；文案和全部图片均审核后，才能进入成稿预览。'); message.setWordWrap(True); layout.addWidget(message)
        actions = QHBoxLayout(); layout.addLayout(actions)
        save = QPushButton('保存修改'); cancel = QPushButton('取消')
        actions.addStretch(); actions.addWidget(save); actions.addWidget(cancel); cancel.clicked.connect(dialog.reject)
        def commit():
            if copy.key != key or copy.track != track or copy.fill_locked or ui.host.future is not None:
                message.setText('当前任务状态已变化，请关闭后重新编辑。'); return
            try:
                values = {f: e.toPlainText() for f,e in editors.items()}
                from .title_policy import count_title
                if not values['title'].strip() or not values['body'].strip():
                    raise ValueError('标题和正文不能为空。')
                if count_title(values['title']) > 20:
                    raise ValueError('标题不能超过 20 字。')
                copy.service.save(track, key, revision, values)
            except Exception as exc:
                message.setText('保存失败，输入仍保留：'+str(exc)); return
            copy.activate(track, key); ui.update_task_title(key, copy.current['title'])
            ui.refresh_review_states(); self.flow.refresh(); dialog.accept()
        save.clicked.connect(commit); dialog.exec()

    def reveal_image(self):
        index = self.gallery.currentRow()
        if not 0 <= index < len(self.slots):
            return
        path = Path(self.slots[index]['path']).absolute()
        if not path.parent.is_dir():
            self.flow.message.setText('图片所在目录已不存在。')
            return
        if sys.platform == 'win32' and path.is_file():
            try:
                subprocess.Popen(f'explorer.exe /select,"{path}"')
                return
            except OSError:
                pass
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            self.flow.message.setText('无法打开图片所在目录。')

    def enlarge(self):
        index = self.gallery.currentRow()
        if not 0 <= index < len(self.slots): return
        dialog = QDialog(self); dialog.setWindowTitle('图片细节 · 原始尺寸，可滚动查看'); dialog.resize(1000, 800)
        layout = QVBoxLayout(dialog); controls = QHBoxLayout(); layout.addLayout(controls)
        hint = QLabel('原始尺寸查看 · 滚动检查细节'); controls.addWidget(hint, 1)
        compare = QPushButton('查看处理前'); compare.setCheckable(True); compare.setEnabled(self.before is not None); controls.addWidget(compare)
        area = QScrollArea(); layout.addWidget(area, 1); image = QLabel(); area.setWidget(image)
        def show(before=False):
            pix = QPixmap(str(self.before if before else self.slots[index]['path']))
            image.setPixmap(pix); image.resize(pix.size())
            compare.setText('返回最终图片' if before else '查看处理前')
        compare.toggled.connect(show); show(); dialog.exec()

    def adapt(self, width):
        vertical = width < 780
        self.split.setOrientation(Qt.Vertical if vertical else Qt.Horizontal)
        self.setMinimumHeight(940 if vertical else 510)
