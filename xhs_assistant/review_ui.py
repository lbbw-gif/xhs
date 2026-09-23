"""One whole-note review and a persistent, account-independent finished-note library."""
from datetime import datetime
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QListWidget, QListWidgetItem, QComboBox, QSplitter)
from .library_ui import Gallery
from .review import Review


def review_time(value):
    return datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M:%S')


class CopySections(QWidget):
    """Readable independent fields for stored content, separate from the live editors."""
    def __init__(self):
        super().__init__(); layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        self.editors = {}
        for field, label in [('title', '标题'), ('body', '正文'), ('topics', '话题')]:
            layout.addWidget(QLabel(label))
            editor = QPlainTextEdit(); editor.setReadOnly(True)
            if field != 'body': editor.setMaximumHeight(64)
            layout.addWidget(editor, 1 if field == 'body' else 0); self.editors[field] = editor

    def set_content(self, copy):
        for field, editor in self.editors.items(): editor.setPlainText(copy.get(field, ''))

    def clear(self):
        self.set_content({})

    def toPlainText(self):
        return '\n'.join(editor.toPlainText() for editor in self.editors.values() if editor.toPlainText())


class ReviewDialog(QDialog):
    """History only. Production confirmation lives in the editable workbench."""
    def __init__(self, parent, library, snapshot, *, history):
        super().__init__(parent); self.setWindowTitle('审核记录 · 只读'); self.resize(850, 680)
        layout = QVBoxLayout(self); p = snapshot['product']
        product = QLabel(f"{p['name']} · 商品 ID：{p['external_id']}")
        product.setTextFormat(Qt.PlainText); product.setWordWrap(True); layout.addWidget(product)
        self.gallery = Gallery(); self.gallery.setMaximumHeight(190)
        self.gallery.set_images([library.root / im['path'] for im in snapshot['images'] if im['path']])
        layout.addWidget(self.gallery)
        self.copy = CopySections(); self.copy.set_content(snapshot['copy']); layout.addWidget(self.copy, 1)
        message = QLabel('确认时间：'+review_time(history['created'])+' · '+('当前可用成稿' if history['valid'] else '历史记录，已失效'))
        layout.addWidget(message)
        close = QPushButton('关闭'); close.clicked.connect(self.reject); layout.addWidget(close)


class FinishedWidget(QWidget):
    def __init__(self, host):
        super().__init__(); self.host = host; self.records = []
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('待发布成稿库 · 审核通过后长期保存，供后续单账号发布使用'))
        row = QHBoxLayout(); layout.addLayout(row)
        row.addWidget(QLabel('商品')); self.products = QComboBox(); row.addWidget(self.products, 1)
        refresh = QPushButton('刷新'); row.addWidget(refresh); refresh.clicked.connect(self.reload)
        split = QSplitter(); layout.addWidget(split, 1)
        left = QWidget(); left_layout = QVBoxLayout(left); left_layout.setContentsMargins(0, 0, 0, 0)
        self.items = QListWidget(); left_layout.addWidget(self.items, 1); split.addWidget(left)
        pane = QWidget(); detail = QVBoxLayout(pane); split.addWidget(pane)
        self.metadata = QLabel(); self.metadata.setTextFormat(Qt.PlainText); self.metadata.setWordWrap(True); detail.addWidget(self.metadata)
        self.text = CopySections(); detail.addWidget(self.text, 1)
        self.gallery = Gallery(); self.gallery.setMaximumHeight(190); left_layout.addWidget(self.gallery)
        edit = QPushButton('返回制作页编辑'); detail.addWidget(edit); edit.clicked.connect(self.edit)
        self.message = QLabel(); layout.addWidget(self.message)
        self.products.currentIndexChanged.connect(self.render)
        self.items.currentRowChanged.connect(self.show_entry)
        self.host.search.textChanged.connect(self.render)

    def clear(self):
        self.records = []; self.items.clear(); self.text.clear(); self.metadata.clear(); self.gallery.clear(); self.message.clear()
        with QSignalBlocker(self.products): self.products.clear()

    def reload(self):
        if not self.host.production.flush_copy():
            self.clear(); self.message.setText('文案保存未完成，请返回制作页处理保存提示后再查看成稿。')
            return
        product = self.products.currentData(); self.clear()
        track = self.host.current_track()
        if not track: return
        self.records = Review(self.host.service).available(track)
        with QSignalBlocker(self.products):
            self.products.addItem('全部商品', None)
            for p in self.host.service.list_products(track): self.products.addItem(p['name']+' · '+p['external_id'], p['id'])
            index = self.products.findData(product)
            self.products.setCurrentIndex(max(0, index))
        self.render()

    def render(self, *args):
        self.items.clear(); self.text.clear(); self.metadata.clear(); self.gallery.clear()
        product = self.products.currentData(); search = self.host.search.text().strip().casefold()
        for r in self.records:
            s = r['content']; p = s['product']; title = s['copy']['title']
            if product and product != p['id']: continue
            if search and search not in (title+' '+s['copy']['body']+' '+p['name']+' '+p['external_id']).casefold(): continue
            item = QListWidgetItem(title+' · '+p['name']); item.setData(Qt.UserRole, r); self.items.addItem(item)
        self.message.setText(f'当前显示 {self.items.count()} 篇可用成稿；制作完成不计入已发布。')
        if self.items.count(): self.items.setCurrentRow(0)

    def show_entry(self, *args):
        item = self.items.currentItem()
        if not item: return
        r = item.data(Qt.UserRole); s = r['content']; p = s['product']; copy = s['copy']
        self.metadata.setText(f"商品：{p['name']} · {p['external_id']}\n确认时间：{review_time(r['created'])}")
        self.text.set_content(copy)
        self.gallery.set_images([self.host.service.root / im['path'] for im in s['images']])
        for i in range(self.gallery.count()): self.gallery.item(i).setText(f'第 {i+1} 张')

    def edit(self):
        item = self.items.currentItem()
        if not item or self.host.future is not None: return
        s = item.data(Qt.UserRole)['content']; ui = self.host.production
        self.host.tabs.setCurrentWidget(ui)
        # A library body search need not match the production table's title search.
        with QSignalBlocker(self.host.search): self.host.search.clear()
        self.host.render_lists()
        # One reload: a product-change signal would otherwise start a competing detail load.
        with QSignalBlocker(ui.products): ui.products.setCurrentIndex(ui.products.findData(s['product']['id']))
        ui.reload(s['draft_id'])
