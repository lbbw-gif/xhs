"""Read-only final preview of the current persisted note and adopted images."""
from html import escape

from PySide6.QtCore import Qt, QSize, QSignalBlocker
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSplitter, QTextBrowser, QDialog, QScrollArea)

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
            action = QPushButton(['修改 / 确认文案', '检查图片', '查看处理'][index])
            action.clicked.connect(lambda checked=False, i=index: flow.switch(i))
            line.addWidget(action); problems.addWidget(row); self.issue_rows.append((row, text))
        layout.addWidget(self.issues)
        self.split = QSplitter(Qt.Horizontal); self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        pictures = QFrame(); pictures.setObjectName('flowCard'); left = QVBoxLayout(pictures)
        left.setContentsMargins(20, 18, 20, 16); left.setSpacing(12)
        toolbar = QHBoxLayout(); left.addLayout(toolbar)
        self.counter = QLabel(); self.counter.setObjectName('sectionHeading'); toolbar.addWidget(self.counter, 1)
        self.zoom = QPushButton('放大检查'); toolbar.addWidget(self.zoom); self.zoom.clicked.connect(self.enlarge)
        self.image = ImagePreview(); self.image.setMinimumHeight(230)
        self.image.setAccessibleName('成稿最终图片，按住鼠标或空格对比处理前')
        self.image.setStyleSheet('background:#f4f6f4; border-radius:8px;')
        left.addWidget(self.image, 1)
        self.hint = QLabel(); self.hint.setWordWrap(True); left.addWidget(self.hint)
        self.gallery = Gallery(); self.gallery.setIconSize(QSize(60, 68))
        self.gallery.setSpacing(4); self.gallery.setGridSize(QSize(86, 94))
        self.gallery.setMinimumHeight(116); self.gallery.setMaximumHeight(116)
        self.gallery.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.gallery.setWrapping(False); self.gallery.setAccessibleName('成稿图片顺序，第一张为封面')
        self.gallery.currentRowChanged.connect(self.select_image)
        self.gallery.itemDoubleClicked.disconnect()
        self.gallery.itemDoubleClicked.connect(lambda _: self.enlarge())
        left.addWidget(self.gallery)
        edit_images = QPushButton('调整封面与图片顺序'); edit_images.clicked.connect(lambda: flow.switch(1))
        left.addWidget(edit_images, alignment=Qt.AlignLeft)
        self.split.addWidget(pictures)
        words = QFrame(); words.setObjectName('flowCard'); right = QVBoxLayout(words)
        right.setContentsMargins(24, 18, 24, 18); right.setSpacing(14)
        header = QHBoxLayout(); right.addLayout(header)
        title = QLabel('笔记成稿'); title.setObjectName('sectionHeading'); header.addWidget(title, 1)
        edit_copy = QPushButton('修改文案'); edit_copy.clicked.connect(lambda: flow.switch(0)); header.addWidget(edit_copy)
        self.metrics = QLabel(); right.addWidget(self.metrics)
        self.text = QTextBrowser(); self.text.setOpenLinks(False)
        self.text.setStyleSheet('background:white; border:0;')
        self.text.setAccessibleName('成稿标题、正文和话题'); self.text.setFrameShape(QFrame.NoFrame)
        right.addWidget(self.text, 1)
        self.product = QLabel(); self.product.setTextFormat(Qt.PlainText); self.product.setWordWrap(True)
        self.product.setStyleSheet('background:#f4f7f5; padding:14px; border-radius:8px;')
        right.addWidget(self.product)
        self.status = QLabel(); self.status.setWordWrap(True); right.addWidget(self.status)
        self.split.addWidget(words); self.split.setSizes([600, 460])

    def refresh(self, detail, values, state, slots):
        self.slots = slots
        pending = [not state.get(k) for k in ('copy', 'images', 'clean')]
        copy_problem = '文案尚未确认，请核对后确认。'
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
        self.status.setText('已确认并加入发布清单' if state.get('review') and state.get('queued') else
            '内容已变更，需重新确认后再发布。' if state.get('queued') and not state.get('review') else
            '请核对封面、图片细节和全文，再确认加入发布清单。')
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
        self.zoom.setEnabled(0 <= index < len(self.slots))
        if not 0 <= index < len(self.slots):
            self.image.display(); self.counter.setText('暂无图片'); self.hint.setText('请先完成图片制作。'); return
        slot = self.slots[index]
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
