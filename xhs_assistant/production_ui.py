"""2A plan preview and manual image editing, using the library's serialized worker."""
from .status_hint import StatusHint
import json
import random
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker, QSize, QTimer, QEvent, QPoint, QRect
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QSpinBox, QFormLayout, QDialog, QDialogButtonBox, QListWidget, QListWidgetItem,
    QSplitter, QScrollArea, QLayout, QFileDialog, QMessageBox, QPlainTextEdit, QInputDialog, QSizePolicy, QPushButton)

from .library_ui import Gallery, button
from .importers import ImageInput
from .production import Production
from .task_table import TaskTable


def display_time(value):
    return datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M:%S')


class SavingDialog(QDialog):
    def reject(self):
        if self.isEnabled():
            super().reject()


class PlanPreview(SavingDialog):
    def __init__(self, parent, preview):
        super().__init__(parent)
        self.preview = preview
        self.refs = {r['id']: r for r in preview['references']}
        self.on_save = None
        self.setWindowTitle('创建前预览：逐篇选择参考组'); self.resize(1000, 680)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"本次 {len(preview['entries'])} 篇；参考组可重复使用。图片只作参考，导入成品后仍需后续审核。"))
        split = QSplitter(); layout.addWidget(split)
        self.tasks = QListWidget(); split.addWidget(self.tasks)
        right = QWidget(); rv = QVBoxLayout(right); split.addWidget(right); split.setSizes([220, 730])
        self.reference = QComboBox(); self.reference.addItem('无来源（直接导入已有成品）', None)
        for ref in preview['references']:
            self.reference.addItem((ref['title'] or '无标题') + ' · ' + ref['id'][:6], ref['id'])
        rv.addWidget(self.reference)
        button('随机更换当前篇的参考组', self.randomize, rv)
        self.text = QPlainTextEdit(); self.text.setReadOnly(True); self.text.setMaximumHeight(130); rv.addWidget(self.text)
        self.gallery = Gallery(); rv.addWidget(self.gallery)
        toolbar = QHBoxLayout(); rv.addLayout(toolbar)
        button('移除选中参考图', self.remove, toolbar)
        button('前移', lambda: self.move(-1), toolbar); button('后移', lambda: self.move(1), toolbar)
        button('设为首图', lambda: self.move(first=True), toolbar)
        self.error = QLabel(); self.error.setWordWrap(True); layout.addWidget(self.error)
        self.title_warning = QLabel(); self.title_warning.setWordWrap(True); layout.addWidget(self.title_warning)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText('创建并保存全部任务')
        box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(lambda: self.on_save(self.preview) if self.on_save else self.accept())
        box.rejected.connect(self.reject); layout.addWidget(box)
        self.tasks.currentRowChanged.connect(self.show_entry)
        self.reference.currentIndexChanged.connect(self.change)
        for i in range(len(preview['entries'])): self.tasks.addItem(f'第 {i+1} 篇')
        self.tasks.setCurrentRow(0)

    def entry(self):
        i = self.tasks.currentRow()
        return self.preview['entries'][i] if i >= 0 else None

    def show_entry(self, *args):
        entry = self.entry()
        if entry is None: return
        blocker = QSignalBlocker(self.reference)
        self.reference.setCurrentIndex(self.reference.findData(entry['source_version_id']))
        ref = self.refs.get(entry['source_version_id'])
        self.text.setPlainText((ref['title'] + '\n' + ref['body'] + '\n' + '；'.join(json.loads(ref['warnings']))) if ref else '来源未知，不根据文件名推测。')
        paths = dict(zip(json.loads(ref['images']), ref['paths'])) if ref else {}
        self.gallery.set_images([paths[i] for i in entry['images']])
        from .title_policy import title_hint, count_title, RULE
        warnings=[]
        for i,item in enumerate(self.preview['entries']):
            source=self.refs.get(item['source_version_id']); title=source['title'] if source else ''
            over=count_title(title)>20
            self.tasks.item(i).setText(f'第 {i+1} 篇'+(' · 标题超限' if over else ''))
            if over:warnings.append(str(i+1))
        self.title_warning.setText(title_hint(ref['title'] if ref else '')+'\n'+
            ('第 '+ '、'.join(warnings)+' 篇标题超限，创建后请修改；当前只保存制作草稿，不可直接填写发布。' if warnings else '创建时已检查参考标题，后续编辑会继续实时检查。'))
        self.title_warning.setToolTip(RULE)
        self.title_warning.setStyleSheet('color: #b42318;' if warnings else '')

    def change(self, *args):
        entry = self.entry()
        if entry is None: return
        key = self.reference.currentData(); ref = self.refs.get(key)
        entry['source_version_id'] = key; entry['images'] = json.loads(ref['images']) if ref else []
        self.show_entry()

    def randomize(self):
        choices = [i for i in range(1, self.reference.count()) if i != self.reference.currentIndex()]
        if choices: self.reference.setCurrentIndex(random.choice(choices))

    def remove(self):
        i = self.gallery.currentRow()
        if i >= 0: self.entry()['images'].pop(i); self.show_entry()

    def move(self, step=0, first=False):
        i = self.gallery.currentRow(); j = 0 if first else i+step
        images = self.entry()['images']
        if i >= 0 and 0 <= j < len(images):
            images.insert(j, images.pop(i)); self.show_entry(); self.gallery.setCurrentRow(j)


class ImportImages(SavingDialog):
    def __init__(self, parent, paths, targets):
        super().__init__(parent); self.paths = list(paths); self.targets = targets; self.on_save = None
        self.setWindowTitle('确认成品图片顺序与绑定'); self.resize(800, 600)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('按下方顺序绑定到当前图片位置；数量不一致时可追加新位置，再移除不需要的参考图。'))
        self.mode = QComboBox()
        if len(paths) == len(targets) and targets:
            self.mode.addItem('按顺序替换当前全部图片位置（保留旧版本）', 'replace')
        self.mode.addItem('追加为新的图片位置（来源未知）', 'append'); layout.addWidget(self.mode)
        self.gallery = Gallery(); self.gallery.set_images(paths); layout.addWidget(self.gallery)
        row = QHBoxLayout(); layout.addLayout(row)
        button('前移', lambda: self.move(-1), row); button('后移', lambda: self.move(1), row)
        button('设为首图', lambda: self.move(first=True), row)
        self.error = QLabel(); self.error.setWordWrap(True); layout.addWidget(self.error)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText('确认导入'); box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(lambda: self.on_save() if self.on_save else self.accept())
        box.rejected.connect(self.reject); layout.addWidget(box)

    def move(self, step=0, first=False):
        i = self.gallery.currentRow(); j = 0 if first else i+step
        if i >= 0 and 0 <= j < len(self.paths):
            self.paths.insert(j, self.paths.pop(i)); self.gallery.set_images(self.paths); self.gallery.setCurrentRow(j)


class ImagePreview(QLabel):
    def __init__(self):
        super().__init__('选择图片预览'); self.original = QPixmap(); self.current_path = None
        self.setAlignment(Qt.AlignCenter); self.setMinimumSize(100, 65)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.comparison = None; self.comparing = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.badge = QLabel(self); self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.badge.setStyleSheet('background: #253449; color: white; padding: 4px 8px; border-radius: 4px;')
        self.badge.move(8, 8); self.badge.hide()
    def set_comparison(self, before, after):
        pair = (str(before), str(after))
        if self.comparison and self.comparison[:2] == pair: return
        self.end_compare(); original = QPixmap(pair[0]); result = QPixmap(pair[1])
        if original.isNull() or result.isNull():
            self.display(after); return
        self.comparison = (*pair, original, result)
        self.current_path = pair[1]; self.original = result; self.render()
        self.setToolTip('处理后 · 按住鼠标左键或空格看原图，松开恢复')
    def begin_compare(self):
        if self.comparison and not self.comparing:
            self.comparing = True; self.current_path = self.comparison[0]
            self.original = self.comparison[2]; self.render()
    def end_compare(self):
        if getattr(self, 'comparing', False) and self.comparison:
            self.comparing = False; self.current_path = self.comparison[1]
            self.original = self.comparison[3]; self.render()
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.comparison:
            self.setFocus(); self.begin_compare(); event.accept(); return
        super().mousePressEvent(event)
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton: self.end_compare()
        super().mouseReleaseEvent(event)
    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and not event.isAutoRepeat(): self.begin_compare(); event.accept(); return
        super().keyPressEvent(event)
    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Space and not event.isAutoRepeat(): self.end_compare(); event.accept(); return
        super().keyReleaseEvent(event)
    def event(self, event):
        if event.type() in (QEvent.WindowDeactivate, QEvent.UngrabMouse, QEvent.Hide, QEvent.FocusOut):
            self.end_compare()
        return super().event(event)
    def display(self, path=None):
        self.end_compare(); self.comparison = None; self.setToolTip(''); self.badge.hide()
        normalized = str(path) if path else None
        if normalized == self.current_path: return
        self.current_path = normalized
        self.original = QPixmap(str(path)) if path else QPixmap(); self.render()
    def render(self):
        if self.comparison:
            self.badge.setText('原图' if self.comparing else '处理后 · 按住对比')
            self.badge.adjustSize(); self.badge.show()
        else: self.badge.hide()
        if self.original.isNull(): self.clear(); self.setText('暂无图片'); return
        self.setPixmap(self.original.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
    def resizeEvent(self, event):
        super().resizeEvent(event); self.render()


class ProductionWidget(QWidget):
    def __init__(self, host):
        super().__init__(); self.host = host; self.records = []; self.stats = {}; self.detail = None; self.generation = 0; self.pending_slot = None
        self.active_product = None; self.active_filter = '未发布'
        layout = QVBoxLayout(self); layout.setSpacing(4)
        self.setStyleSheet('QPushButton { padding: 4px 7px; }')
        top = QHBoxLayout(); layout.addLayout(top)
        top.addWidget(QLabel('商品')); self.products = QComboBox(); self.products.setMinimumWidth(180); top.addWidget(self.products, 1)
        button('历史发布数', self.baseline, top); button('新建制作计划', self.new_plan, top)
        self.review_button = QPushButton(self); self.review_button.hide()

        self.summary = QLabel(); self.summary.setWordWrap(True); layout.addWidget(self.summary)
        self.workspace = QSplitter(Qt.Vertical); self.workspace.setMinimumHeight(460); self.workspace.setChildrenCollapsible(False); layout.addWidget(self.workspace, 1)
        self.upper = QSplitter(); self.upper.setChildrenCollapsible(False); self.upper.setMinimumHeight(280); self.workspace.addWidget(self.upper)
        pane = QWidget(); rv = QVBoxLayout(pane); rv.setContentsMargins(0, 0, 6, 0); rv.setSpacing(3)
        self.image_scroll = QScrollArea(); self.image_scroll.setWidgetResizable(True)
        self.image_scroll.setFrameShape(QScrollArea.NoFrame); self.image_scroll.setMinimumWidth(340)
        rv.setSizeConstraint(QLayout.SetMinimumSize)
        self.image_scroll.setWidget(pane); self.upper.addWidget(self.image_scroll)
        self.info = QLabel('选择任务继续制作。'); self.info.setTextFormat(Qt.PlainText); rv.addWidget(self.info)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.large_preview = ImagePreview(); rv.addWidget(self.large_preview, 1)
        self.gallery = Gallery(); self.gallery.setIconSize(QSize(52, 56)); self.gallery.setSpacing(3)
        self.gallery.setMinimumHeight(82); self.gallery.setMaximumHeight(90)
        self.gallery.setWrapping(False); rv.addWidget(self.gallery)
        actions = QHBoxLayout(); rv.addLayout(actions)
        button('导入成品', self.import_images, actions); button('换参考组', self.change_reference, actions); button('替换单张', self.replace_one, actions)
        edits = QHBoxLayout(); rv.addLayout(edits)
        button('前移', lambda: self.move(-1), edits); button('后移', lambda: self.move(1), edits)
        button('首图', lambda: self.move(first=True), edits); button('移除', self.remove, edits)
        button('恢复移除图片', lambda: self.restore_dialog.exec(), edits)
        self.version_dialog = QDialog(self); self.version_dialog.setWindowTitle('图片版本与恢复'); self.version_dialog.resize(650, 170)
        vv = QVBoxLayout(self.version_dialog)
        version_row = QHBoxLayout(); vv.addLayout(version_row)
        self.versions = QComboBox(); version_row.addWidget(self.versions, 1)
        button('预览版本', self.preview_version, version_row); button('设为当前图片', self.adopt, version_row)
        self.restore_dialog = QDialog(self); self.restore_dialog.setWindowTitle('恢复移除的图片')
        restore_layout = QVBoxLayout(self.restore_dialog)
        removed_row = QHBoxLayout(); restore_layout.addLayout(removed_row)
        self.removed = QComboBox(); removed_row.addWidget(self.removed, 1)
        button('预览移除图', self.preview_removed, removed_row); button('恢复图片', self.restore_slot, removed_row)
        button('关闭', self.version_dialog.reject, vv)
        self.saved = StatusHint(); self.saved.setWordWrap(True); rv.addWidget(self.saved)
        self.image_pane = pane
        from .image_processing_ui import ProcessingPanel
        self.processing = ProcessingPanel(self); rv.addWidget(self.processing)
        from .copy_ui import CopyWorkbench
        self.copy = CopyWorkbench(self, host.service, None, [], None, embedded=True)
        self.upper.addWidget(self.copy); self.upper.setSizes([340, 740])
        self.loading_cover = QWidget(self); self.loading_cover.setFocusPolicy(Qt.StrongFocus)
        self.loading_cover.setStyleSheet('background: transparent;'); self.loading_cover.hide()
        self.upper.installEventFilter(self)
        task_pane = QWidget(); task_layout = QVBoxLayout(task_pane); task_layout.setContentsMargins(0, 0, 0, 0); task_layout.setSpacing(2)
        filters = QHBoxLayout(); task_layout.addLayout(filters)
        filters.addWidget(QLabel('任务清单'))
        self.task_filter = QComboBox()
        for label, value in [('未发布', '未发布'), ('已发布', '已发布'), ('本次清单', 'queue'), ('全部', 'all'), ('待核实', '待核实')]: self.task_filter.addItem(label, value)
        filters.addWidget(self.task_filter)
        button('加入本次清单', self.add_to_queue, filters)
        button('移出本次清单', self.remove_from_queue, filters)
        self.queue_hint = StatusHint(); filters.addWidget(self.queue_hint, 1)
        self.task_filter.currentIndexChanged.connect(self.filter_product)
        from .browser_fill_ui import BrowserPanel
        self.browser = BrowserPanel(self); task_layout.addWidget(self.browser)
        queue_row = QHBoxLayout(); task_layout.addLayout(queue_row)
        self.processing.start.setParent(task_pane); queue_row.addWidget(self.processing.start)
        queue_row.addWidget(self.processing.retry)
        queue_row.addWidget(self.processing.configure)
        queue_row.addWidget(self.processing.stop_button)
        self.check_all = QPushButton('全选当前列表'); queue_row.addWidget(self.check_all)
        self.uncheck_all = QPushButton('清空勾选'); queue_row.addWidget(self.uncheck_all)
        self.check_all.clicked.connect(lambda: self.check_tasks(True))
        self.uncheck_all.clicked.connect(lambda: self.check_tasks(False))
        queue_row.addStretch()
        layout.insertWidget(2, self.processing.progress)
        layout.insertWidget(3, self.processing.progress_bar)
        self.tasks = TaskTable(); self.tasks.setMinimumHeight(100); task_layout.addWidget(self.tasks)
        self.workspace.addWidget(task_pane); self.workspace.setSizes([440, 150])
        self.products.currentIndexChanged.connect(self.filter_product)
        self.tasks.itemChanged.connect(lambda _: self.processing.update_checked())
        self.processing.update_checked()
        self.tasks.currentRowChanged.connect(self.show_task); self.gallery.currentRowChanged.connect(self.show_versions)

    def eventFilter(self, watched, event):
        if watched is self.upper and event.type() == QEvent.Resize:
            self.loading_cover.setGeometry(QRect(self.upper.mapTo(self, QPoint(0, 0)), self.upper.size()))
        return super().eventFilter(watched, event)

    def add_to_queue(self):
        if not self.flush_copy(): return
        from .publication_plan import PublicationPlan
        chosen = self.checked_tasks(); keys = [r['id'] for r in chosen]
        if not keys: self.queue_hint.setText('请先勾选任务。'); return
        repeats = [r['id'] for r in chosen if r.get('publication_status') == '已发布']
        if repeats and QMessageBox.question(self, '再次加入', f'其中 {len(repeats)} 篇已经发布过，是否仍加入本次清单？') != QMessageBox.Yes: return
        try:
            count = PublicationPlan(self.host.service).add(self.host.current_track(), keys, repeats)
            self.refresh_review_states(); self.queue_hint.success(f'已加入清单 {count} 篇')
        except Exception as exc: self.queue_hint.setText(str(exc))

    def remove_from_queue(self):
        if not self.flush_copy(): return
        from .publication_plan import PublicationPlan
        PublicationPlan(self.host.service).remove(self.host.current_track(), [r['id'] for r in self.checked_tasks()])
        self.refresh_review_states(); self.filter_product(); self.queue_hint.success('已移出清单')

    def checked_tasks(self):
        return [self.tasks.item(i).data(Qt.UserRole) for i in range(self.tasks.count())
                if self.tasks.item(i).checkState() == Qt.Checked]

    def check_tasks(self, checked):
        with QSignalBlocker(self.tasks):
            for i in range(self.tasks.count()):
                self.tasks.item(i).setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.processing.update_checked()

    def flush_copy(self):
        if not self.copy.flush(): return False
        try:
            if self.copy.track: self.copy.prefs()
        except Exception as exc:
            self.copy.save_status.setText('设置保存失败：'+str(exc)); return False
        return True

    def update_task_title(self, key, title):
        self.refresh_review_states()
        for record in self.records:
            if record['id'] == key: record['copy_title'] = title
        for i in range(self.tasks.count()):
            item = self.tasks.item(i); record = item.data(Qt.UserRole)
            if record['id'] == key:
                record['copy_title'] = title; self.tasks.update_record(i, record)

    def refresh_review_states(self):
        track = self.host.current_track()
        if not track: return
        updated = {r['id']: r for r in self.service.list_drafts(track)}
        for record in self.records:
            if record['id'] in updated: record.update(updated[record['id']])
        for i in range(self.tasks.count()):
            record = self.tasks.item(i).data(Qt.UserRole)
            if record['id'] in updated: self.tasks.update_record(i, updated[record['id']])
        product = self.products.currentData()
        if product:
            self.stats[product] = self.service.statistics(track, product)
        self.render_summary()

    def review_current(self):
        if self.host.future is not None or not self.detail or not self.flush_copy(): return
        from .review import Review
        d = dict(self.detail['draft']); copy_revision = self.copy.current['revision']
        service = Review(self.host.service); product = dict(self.detail['product'])
        def success(_):
            self.refresh_review_states()
            self.saved.success('已收入成稿库')
        def failed(exc):
            self.saved.setText('未入库：'+str(exc))
            self.image_scroll.ensureWidgetVisible(self.saved)
            message = str(exc)
            if '标题' in message: self.copy.editors['title'].setFocus()
            elif '正文' in message: self.copy.editors['body'].setFocus()
            else:
                import re
                match = re.search(r'第 (\d+) 张', message)
                if match: self.gallery.setCurrentRow(int(match.group(1))-1)
        self.host.busy(lambda: service.finish(d['track_id'], d['id'], d['revision'], copy_revision, product),
                       success, failed, controls=self.local_controls()+[self.copy])

    def review_history(self):
        if not self.detail or not self.flush_copy(): return
        from .review import Review
        from .review_ui import ReviewDialog
        d = self.detail['draft']; entries = Review(self.host.service).history(d['track_id'], d['id'])
        if not entries:
            self.saved.setText('当前任务尚无审核记录。'); return
        labels = [f"{i+1}. {display_time(r['created'])} · "+('当前可用' if r['valid'] else '已失效') for i,r in enumerate(entries)]
        label, ok = QInputDialog.getItem(self, '审核记录', '选择要查看的只读快照', labels, editable=False)
        if ok:
            r = entries[labels.index(label)]
            ReviewDialog(self, self.host.service, json.loads(r['snapshot']), history=r).exec()

    @property
    def service(self): return Production(self.host.service)

    def clear_detail(self):
        self.generation += 1; self.detail = None
        if hasattr(self, 'loading_cover'): self.loading_cover.hide()
        self.info.setText('选择任务继续制作。'); self.large_preview.display(); self.gallery.clear(); self.versions.clear(); self.removed.clear(); self.saved.clear()
        self.processing.refresh()

    def clear(self):
        self.copy.clear_view()
        self.records = []; self.stats = {}; self.clear_detail()
        with QSignalBlocker(self.products): self.products.clear()
        with QSignalBlocker(self.tasks): self.tasks.clear()
        self.processing.update_checked()
        self.summary.clear()

    def reload(self, selected=None):
        if not self.flush_copy(): return
        if selected is None: selected = self.copy.key
        track = self.host.current_track(); product = self.products.currentData()
        self.clear()
        if not track: return
        service = self.service
        def load():
            products = self.host.service.list_products(track)
            return products, service.list_drafts(track), {p['id']: service.statistics(track, p['id']) for p in products}, {
                p['id']: self.host.service.paths(p['images']) for p in products}
        def finish(value):
            if track != self.host.current_track(): return
            products, self.records, self.stats, paths = value
            with QSignalBlocker(self.products):
                for p in products:
                    self.products.addItem((p['name'] or '未命名商品')+' · '+p['external_id'], p['id'])
                    if paths[p['id']]: self.products.setItemIcon(self.products.count()-1, QIcon(QPixmap(str(paths[p['id']][0]))))
                i = self.products.findData(product)
                if i >= 0: self.products.setCurrentIndex(i)
            self.filter_product(select=False)
            if selected:
                for i in range(self.tasks.count()):
                    if self.tasks.item(i).data(Qt.UserRole)['id'] == selected: self.tasks.setCurrentRow(i); break
            if self.tasks.currentRow() < 0 and self.tasks.count(): self.tasks.setCurrentRow(0)
        self.host.busy(load, finish)

    def filter_product(self, *args, select=True):
        if not self.flush_copy():
            with QSignalBlocker(self.products): self.products.setCurrentIndex(self.products.findData(self.active_product))
            with QSignalBlocker(self.task_filter): self.task_filter.setCurrentIndex(self.task_filter.findData(self.active_filter))
            return
        selected = self.copy.key
        self.copy.clear_view(); self.clear_detail()
        self.active_product = self.products.currentData(); self.active_filter = self.task_filter.currentData()
        with QSignalBlocker(self.tasks):
            self.tasks.clear()
            key = self.products.currentData(); text = self.host.search.text().strip().casefold()
            for r in self.records:
                mode = self.task_filter.currentData()
                if mode == 'queue' and not r.get('in_queue'): continue
                if mode not in ('queue', 'all') and r.get('publication_status', '未发布') != mode: continue
                if r['product_id'] != key or (text and text not in (r['name']+' '+r['external_id']+' '+r['id']+' '+(r.get('copy_title') or '')).casefold()): continue
                self.tasks.add_record(r)
        self.processing.update_checked()
        self.processing.update_progress()
        self.processing.update_task_states()
        self.render_summary()
        if select and self.tasks.count():
            index = next((i for i in range(self.tasks.count()) if self.tasks.item(i).data(Qt.UserRole)['id'] == selected), 0)
            self.tasks.setCurrentRow(index)

    def render_summary(self):
        s = self.stats.get(self.products.currentData())
        if s:
            published = '未知（历史未录入）' if s['published'] is None else str(s['published'])+' 篇（手动历史基线）'
            records = [r for r in self.records if r['product_id'] == self.products.currentData()]
            unpublished = sum(r.get('publication_status') == '未发布' for r in records)
            posted = sum(r.get('publication_status') == '已发布' for r in records)
            queued = sum(bool(r.get('in_queue')) for r in records)
            self.summary.setText(f'历史发布：{published}　当前任务：未发布 {unpublished} · 已发布 {posted} · 本次清单 {queued}')
            latest = next((r for r in self.records if r['product_id'] == self.products.currentData() and r['mode'] == 'spread'), None)
            if latest:
                target = latest['target']
                suggestion = '未知，请手动指定制作数' if s['published'] is None else str(max(0, target-s['published']-s['making']-s.get('pending', 0)-s['available']))+' 篇'
                self.summary.setText(self.summary.text()+f'　最近目标：{target} 篇；建议补量：{suggestion}')
        else: self.summary.setText('先在商品库添加当前赛道的商品。')

    def baseline(self):
        track = self.host.current_track(); key = self.products.currentData()
        if not key: return
        old = self.stats[key]['published']
        value, ok = QInputDialog.getText(self, '历史已发布篇数', '当前单账号累计成功发布篇数。留空表示未知。', text='' if old is None else str(old))
        if not ok: return
        if value.strip() and (not value.strip().isascii() or not value.strip().isdigit()):
            QMessageBox.warning(self, '无法保存', '请输入非负整数，或留空表示未知。'); return
        count = int(value.strip()) if value.strip() else None
        as_of, ok = QInputDialog.getText(self, '历史统计截至日期', '这份累计数量统计到哪天？格式：YYYY-MM-DD', text=date.today().isoformat())
        if ok: self.host.busy(lambda: self.service.save_baseline(track, key, count, as_of), lambda _: self.reload())

    def new_plan(self):
        track = self.host.current_track(); key = self.products.currentData()
        if not key: return
        dialog = QDialog(self); dialog.setWindowTitle('制作计划 · '+self.products.currentText()); layout = QVBoxLayout(dialog)
        form = QFormLayout(); layout.addLayout(form)
        mode = QComboBox(); mode.addItem('铺品：设置累计发布目标', 'spread'); mode.addItem('怼款：本轮追加制作', 'boost')
        target = QSpinBox(); target.setRange(1, 1000000); target.setValue(5)
        quantity = QSpinBox(); quantity.setRange(1, 1000000); quantity.setValue(1)
        form.addRow('方式', mode); form.addRow('铺品目标', target); form.addRow('本次制作 / 追加篇数', quantity)
        message = QLabel(); message.setWordWrap(True); layout.addWidget(message)
        s = self.stats[key]
        def suggestion():
            target.setEnabled(mode.currentData() == 'spread')
            if mode.currentData() == 'boost': message.setText('按本轮追加数制作，不受当天发布容量限制。'); return
            if s['published'] is None: message.setText(f"历史已发布数未知；已有制作中 {s['making']} 篇。请手动指定本次制作数。"); return
            gap = max(0, target.value()-s['published']); existing = s['making']+s.get('pending', 0)+s['available']; suggested = max(0, gap-existing)
            message.setText(f"距离发布目标差 {gap} 篇；扣除制作中、待审核及可用成稿共 {existing} 篇，建议再制作 {suggested} 篇。可手动调整。")
        mode.currentIndexChanged.connect(suggestion); target.valueChanged.connect(suggestion); suggestion()
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText('预览参考组'); box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(dialog.accept); box.rejected.connect(dialog.reject); layout.addWidget(box)
        if dialog.exec() != QDialog.Accepted: return
        m, t, q = mode.currentData(), target.value(), quantity.value()
        self.host.busy(lambda: self.service.preview(track, key, m, t, q), self.confirm_plan)

    def confirm_plan(self, preview):
        dialog = PlanPreview(self, preview)
        def save(payload):
            dialog.setEnabled(False)
            def success(keys): dialog.setEnabled(True); dialog.accept(); self.reload(keys[0])
            def failed(exc): dialog.setEnabled(True); dialog.error.setText('保存失败：'+str(exc))
            self.host.busy(lambda: self.service.create_plan(payload), success, failed)
        dialog.on_save = save; dialog.exec()

    def show_task(self, *args):
        if not self.flush_copy():
            with QSignalBlocker(self.tasks):
                self.tasks.setCurrentRow(next((i for i in range(self.tasks.count()) if self.tasks.item(i).data(Qt.UserRole)['id'] == self.copy.key), -1))
            return
        item = self.tasks.currentItem()
        if not item: self.clear_detail(); return
        self.generation += 1; generation = self.generation; self.detail = None
        key = item.data(Qt.UserRole)['id']; track = self.host.current_track()
        self.info.setText('正在读取所选任务…')
        self.loading_cover.setGeometry(QRect(self.upper.mapTo(self, QPoint(0, 0)), self.upper.size())); self.loading_cover.show(); self.loading_cover.raise_(); self.loading_cover.setFocus()
        def finish(value):
            item = self.tasks.currentItem()
            if generation != self.generation or track != self.host.current_track() or not item or item.data(Qt.UserRole)['id'] != key:
                if item and self.detail is None: self.show_task()
                return
            detail, copy_state = value
            self.loading_cover.hide()
            if not self.copy.activate(track, key, loaded=(copy_state, detail)): return
            self.render_detail(detail)
        def failed(exc):
            if generation != self.generation: return
            self.clear_detail(); self.copy.clear_view(); self.saved.setText('读取失败：'+str(exc))
        if self.host.future is not None:
            QTimer.singleShot(50, lambda: self.show_task() if generation == self.generation else None)
            return
        service = self.service; copy_service = self.copy.service
        self.host.busy(lambda: (service.detail(track,key), copy_service.get(track,key)), finish, failed, controls=[])

    def render_detail(self, detail):
        """Update this task's media without touching text, candidates or the task list."""
        selected = self.selected_slot()
        selected_id = selected['id'] if selected else self.pending_slot
        self.detail = detail; d = detail['draft']; p = detail['product']; source = detail['source']
        self.info.setToolTip(p['name']+' · 商品 ID：'+p['external_id']+'\n特征：'+(p['features'] or '未填写')+'\n规格：'+(p['specs'] or '未填写')+'\n图片参考：'+(source['title'] if source else '未知'))
        self.info.setText(p['name']+' · 商品 ID：'+p['external_id'])
        active = self.active_slots()
        self.gallery.setUpdatesEnabled(False)
        try:
            with QSignalBlocker(self.gallery):
                existing = {}
                while self.gallery.count():
                    item = self.gallery.takeItem(0); existing[item.data(Qt.UserRole+1)] = item
                for i, slot in enumerate(active):
                    item = existing.pop(slot['id'], None) or QListWidgetItem()
                    path = str(slot['path'])
                    if item.data(Qt.UserRole) != path:
                        pix = QPixmap(path)
                        item.setIcon(QIcon(pix.scaled(180, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation)) if not pix.isNull() else QIcon())
                    item.setData(Qt.UserRole, path); item.setData(Qt.UserRole+1, slot['id']); item.setToolTip(path)
                    item.setText(f"{i+1} · "+('成品图' if slot['adopted_version_id'] else '参考图'))
                    self.gallery.addItem(item)
                self.gallery.setCurrentRow(next((i for i,s in enumerate(active) if s['id'] == selected_id), 0) if active else -1)
        finally: self.gallery.setUpdatesEnabled(True)
        self.removed.clear()
        for slot in detail['slots']:
            if not slot['active']: self.removed.addItem(f"已移除 {slot['id'][:8]} · {len(slot['versions'])} 个成品版本", slot['id'])
        self.show_versions(); self.pending_slot = None
        self.processing.refresh()
        self.saved.success('图片已保存')

    def local_controls(self):
        # Keep the current copy editor and images visible and usable during a save.
        return [self.tasks, self.products, self.host.tracks, self.host.search, self.host.tabs.tabBar(),
                *self.image_pane.findChildren(QPushButton), self.version_dialog,
                self.processing.start, self.processing.retry, self.processing.configure, self.review_button]

    def update_media_record(self, detail):
        key = detail['draft']['id']; slots = [s for s in detail['slots'] if s['active']]
        counts = {'image_count': len(slots), 'result_count': sum(bool(s['adopted_version_id']) for s in slots)}
        for record in self.records:
            if record['id'] == key: record.update(counts)
        for i in range(self.tasks.count()):
            item = self.tasks.item(i); record = item.data(Qt.UserRole)
            if record['id'] == key:
                record.update(counts); self.tasks.update_record(i, record)
        item = self.tasks.currentItem()
        if self.host.current_track() == detail['draft']['track_id'] and item and item.data(Qt.UserRole)['id'] == key:
            self.render_detail(detail)
        self.refresh_review_states()

    def save_media(self, draft, method, args, success=None, failed=None):
        if self.host.future is not None: return False
        track, key, revision = draft['track_id'], draft['id'], draft['revision']
        service = self.service
        def work():
            getattr(service, method)(track, key, revision, *args)
            return service.detail(track, key)
        def finish(detail):
            self.update_media_record(detail)
            if success: success()
        def failure(exc):
            self.saved.setText('图片操作未完成：'+str(exc))
            if failed: failed(exc)
        started = self.host.busy(work, finish, failure, controls=self.local_controls())
        if started: self.saved.setText('正在保存图片…文案可继续编辑')
        return started

    def active_slots(self): return [s for s in self.detail['slots'] if s['active']] if self.detail else []
    def selected_slot(self):
        slots = self.active_slots(); i = self.gallery.currentRow()
        return slots[i] if 0 <= i < len(slots) else None

    def show_versions(self, *args):
        self.versions.clear(); slot = self.selected_slot()
        self.large_preview.display(slot['path'] if slot else None)
        self.processing.sync_selection()
        if not slot: return
        for i, v in enumerate(slot['versions']):
            self.versions.addItem(f"版本 {len(slot['versions'])-i} · {display_time(v['created'])}"+(' · 当前采用' if v['id'] == slot['adopted_version_id'] else ''), v['id'])

    def edit(self, method, *args):
        if not self.detail: return
        self.save_media(dict(self.detail['draft']), method, args)

    def import_images(self):
        if not self.detail: return
        paths, _ = QFileDialog.getOpenFileNames(self, '选择当前任务的 GPT 成品', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if not paths: return
        targets = [s['id'] for s in self.active_slots()]; dialog = ImportImages(self, paths, targets)
        d = dict(self.detail['draft'])
        def save():
            images = [ImageInput(p) for p in dialog.paths]; slots = targets if dialog.mode.currentData() == 'replace' else None
            dialog.setEnabled(False)
            def success(): dialog.setEnabled(True); dialog.accept()
            def failed(exc): dialog.setEnabled(True); dialog.error.setText('导入失败：'+str(exc))
            if not self.save_media(d, 'import_images', (images, slots), success, failed): dialog.setEnabled(True)
        dialog.on_save = save; dialog.exec()

    def replace_one(self):
        slot = self.selected_slot()
        if not slot: return
        path, _ = QFileDialog.getOpenFileName(self, '选择此位置的新成品（旧版本保留）', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if path: self.edit('import_images', [ImageInput(path)], [slot['id']])

    def move(self, step=0, first=False):
        ids = [s['id'] for s in self.active_slots()]; i = self.gallery.currentRow(); j = 0 if first else i+step
        if i >= 0 and 0 <= j < len(ids) and i != j:
            ids.insert(j, ids.pop(i)); self.edit('reorder', ids)

    def remove(self):
        slot = self.selected_slot()
        if slot: self.edit('set_active', slot['id'], False)

    def restore_slot(self):
        key = self.removed.currentData()
        if key: self.edit('set_active', key, True)

    def preview_removed(self):
        if not self.detail: return
        slot = next((s for s in self.detail['slots'] if s['id'] == self.removed.currentData()), None)
        if slot and slot['path']:
            item = QListWidgetItem(); item.setData(Qt.UserRole, str(slot['path'])); self.gallery.enlarge(item)

    def adopt(self):
        slot = self.selected_slot(); version = self.versions.currentData()
        if slot and version: self.edit('adopt', slot['id'], version)

    def preview_version(self):
        slot = self.selected_slot(); i = self.versions.currentIndex()
        if slot and i >= 0:
            item = QListWidgetItem(); item.setData(Qt.UserRole, str(slot['version_paths'][i])); self.gallery.enlarge(item)

    def change_reference(self):
        if not self.detail: return
        d = dict(self.detail['draft'])
        def preview(refs):
            ref = next((r for r in refs if r['id'] == d['source_version_id']), None)
            data = {'entries': [{'source_version_id': d['source_version_id'], 'images': json.loads(ref['images']) if ref else []}], 'references': refs}
            # Historical note versions can differ from the latest references: start without a source until selected.
            if d['source_version_id'] not in {r['id'] for r in refs}: data['entries'][0] = {'source_version_id': None, 'images': []}
            dialog = PlanPreview(self, data); dialog.setWindowTitle('更换参考组 · 旧图片移入可恢复记录')
            def save(payload):
                entry = payload['entries'][0]; dialog.setEnabled(False)
                def success(): dialog.setEnabled(True); dialog.accept()
                def failed(exc): dialog.setEnabled(True); dialog.error.setText('保存失败：'+str(exc))
                if not self.save_media(d, 'change_reference', (entry['source_version_id'], entry['images']), success, failed): dialog.setEnabled(True)
            dialog.on_save = save; dialog.exec()
        self.host.busy(lambda: self.service.references(d['track_id']), preview, controls=self.local_controls())
