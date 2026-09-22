"""2A plan preview and manual image editing, using the library's serialized worker."""
import json
import random
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QSpinBox, QFormLayout, QDialog, QDialogButtonBox, QListWidget, QListWidgetItem,
    QSplitter, QFileDialog, QMessageBox, QPlainTextEdit, QInputDialog)

from .library_ui import Gallery, button
from .importers import ImageInput
from .production import Production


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


class ProductionWidget(QWidget):
    def __init__(self, host):
        super().__init__(); self.host = host; self.records = []; self.stats = {}; self.detail = None; self.generation = 0; self.pending_slot = None
        layout = QVBoxLayout(self)
        top = QHBoxLayout(); layout.addLayout(top)
        top.addWidget(QLabel('商品')); self.products = QComboBox(); self.products.setMinimumWidth(230); top.addWidget(self.products, 1)
        button('历史发布数', self.baseline, top); button('新建制作计划', self.new_plan, top)
        button('图文编排', self.open_workbench, top)
        self.summary = QLabel(); self.summary.setWordWrap(True); layout.addWidget(self.summary)
        hint = QLabel('选择任务后点击“图文编排”。当前尚未开放安排和审核，图片与文案完成后仍计入制作中。')
        hint.setWordWrap(True); layout.addWidget(hint)
        split = QSplitter(); layout.addWidget(split, 1)
        self.tasks = QListWidget(); split.addWidget(self.tasks)
        pane = QWidget(); rv = QVBoxLayout(pane)
        rv.setContentsMargins(6, 0, 6, 0); rv.setSpacing(4)
        pane.setStyleSheet('QPushButton { padding: 5px 8px; }')
        split.addWidget(pane); split.setSizes([290, 750])
        self.info = QLabel('选择任务继续制作。'); self.info.setWordWrap(True); self.info.setTextFormat(Qt.PlainText); rv.addWidget(self.info)
        actions = QHBoxLayout(); rv.addLayout(actions)
        button('导入 GPT 成品', self.import_images, actions); button('更换参考组', self.change_reference, actions)
        self.gallery = Gallery(); self.gallery.setMinimumHeight(64)
        self.gallery.setToolTip('双击图片放大；参考图表示此位置尚未导入成品。')
        rv.addWidget(self.gallery, 1)
        edits = QHBoxLayout(); rv.addLayout(edits)
        button('替换单张', self.replace_one, edits); button('前移', lambda: self.move(-1), edits)
        button('后移', lambda: self.move(1), edits); button('设为首图', lambda: self.move(first=True), edits)
        button('移除', self.remove, edits)
        version_row = QHBoxLayout(); rv.addLayout(version_row)
        self.versions = QComboBox(); version_row.addWidget(self.versions, 1)
        button('预览版本', self.preview_version, version_row); button('采用此版本', self.adopt, version_row)
        removed_row = QHBoxLayout(); rv.addLayout(removed_row)
        self.removed = QComboBox(); removed_row.addWidget(self.removed, 1)
        button('预览移除图', self.preview_removed, removed_row); button('恢复图片', self.restore_slot, removed_row)
        self.saved = QLabel(); self.saved.setWordWrap(True); rv.addWidget(self.saved)
        self.products.currentIndexChanged.connect(self.filter_product)
        self.tasks.currentRowChanged.connect(self.show_task); self.gallery.currentRowChanged.connect(self.show_versions)
        self.tasks.itemDoubleClicked.connect(self.open_workbench)

    def open_workbench(self, *args):
        if not self.detail or self.host.future is not None: return
        from .copy_ui import CopyWorkbench
        keys = [self.tasks.item(i).data(Qt.UserRole)['id'] for i in range(self.tasks.count())]
        dialog = CopyWorkbench(self, self.host.service, self.host.current_track(), keys, self.detail['draft']['id'])
        dialog.exec()

    @property
    def service(self): return Production(self.host.service)

    def clear_detail(self):
        self.generation += 1; self.detail = None
        self.info.setText('选择任务继续制作。'); self.gallery.clear(); self.versions.clear(); self.removed.clear(); self.saved.clear()

    def clear(self):
        self.records = []; self.stats = {}; self.clear_detail()
        with QSignalBlocker(self.products): self.products.clear()
        with QSignalBlocker(self.tasks): self.tasks.clear()
        self.summary.clear()

    def reload(self, selected=None):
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
            self.filter_product()
            if selected:
                for i in range(self.tasks.count()):
                    if self.tasks.item(i).data(Qt.UserRole)['id'] == selected: self.tasks.setCurrentRow(i); break
        self.host.busy(load, finish)

    def filter_product(self, *args):
        self.clear_detail()
        with QSignalBlocker(self.tasks):
            self.tasks.clear()
            key = self.products.currentData(); text = self.host.search.text().strip().casefold()
            for r in self.records:
                if r['product_id'] != key or (text and text not in (r['name']+' '+r['external_id']+' '+r['id']).casefold()): continue
                mode = '铺品' if r['mode'] == 'spread' else '怼款'
                label = f"{mode} · {r['id'][:8]} · {display_time(r['created'])[:10]}\n成品图 {r['result_count']}/{r['image_count']} · 制作中"
                item = QListWidgetItem(label); item.setData(Qt.UserRole, r); self.tasks.addItem(item)
        s = self.stats.get(self.products.currentData())
        if s:
            published = '未知（历史未录入）' if s['published'] is None else str(s['published'])+' 篇（手动历史基线）'
            self.summary.setText(f"已发布：{published}　已安排：{s['scheduled']}　可用成稿：{s['available']}　制作中：{s['making']}")
            latest = next((r for r in self.records if r['product_id'] == self.products.currentData() and r['mode'] == 'spread'), None)
            if latest:
                target = latest['target']
                suggestion = '未知，请手动指定制作数' if s['published'] is None else str(max(0, target-s['published']-s['making']))+' 篇'
                self.summary.setText(self.summary.text()+f'\n最近铺品目标：{target} 篇；建议补量：{suggestion}')
        else: self.summary.setText('先在商品库添加当前赛道的商品。')

    def baseline(self):
        track = self.host.current_track(); key = self.products.currentData()
        if not key: return
        old = self.stats[key]['published']
        value, ok = QInputDialog.getText(self, '历史已发布篇数', '多个账号累计成功发布篇数。留空表示未知。', text='' if old is None else str(old))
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
            gap = max(0, target.value()-s['published']); suggested = max(0, gap-s['making'])
            message.setText(f"距离发布目标差 {gap} 篇；扣除制作中 {s['making']} 篇，建议再制作 {suggested} 篇。可手动调整。")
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
        self.clear_detail(); item = self.tasks.currentItem()
        if not item: return
        key = item.data(Qt.UserRole)['id']; track = self.host.current_track(); generation = self.generation
        def finish(detail):
            item = self.tasks.currentItem()
            if generation != self.generation or track != self.host.current_track() or not item or item.data(Qt.UserRole)['id'] != key: return
            self.detail = detail; d = detail['draft']; p = detail['product']; source = detail['source']
            record = item.data(Qt.UserRole)
            plan_text = f"铺品目标 {record['target']} 篇" if record['mode'] == 'spread' else '怼款追加'
            self.info.setText(f"{p['name']} · 商品 ID：{p['external_id']}\n{plan_text} · 本轮创建 {record['quantity']} 篇\n参考：{source['title'] if source else '来源未知（直接导入）'}")
            active = self.active_slots(); self.gallery.set_images([s['path'] for s in active])
            for i, slot in enumerate(active): self.gallery.item(i).setText(f"{i+1} · "+('成品图' if slot['adopted_version_id'] else '参考图'))
            for slot in detail['slots']:
                if not slot['active']: self.removed.addItem(f"已移除 {slot['id'][:8]} · {len(slot['versions'])} 个成品版本", slot['id'])
            self.saved.setText(f"已保存 · 任务版本 {d['revision']} · 保留 {len(detail['revisions'])} 次变更记录")
            if active: self.gallery.setCurrentRow(next((i for i,s in enumerate(active) if s['id'] == self.pending_slot), 0))
            self.pending_slot = None
        self.host.busy(lambda: self.service.detail(track, key), finish)

    def active_slots(self): return [s for s in self.detail['slots'] if s['active']] if self.detail else []
    def selected_slot(self):
        slots = self.active_slots(); i = self.gallery.currentRow()
        return slots[i] if 0 <= i < len(slots) else None

    def show_versions(self, *args):
        self.versions.clear(); slot = self.selected_slot()
        if not slot: return
        for i, v in enumerate(slot['versions']):
            self.versions.addItem(f"版本 {len(slot['versions'])-i} · {display_time(v['created'])}"+(' · 当前采用' if v['id'] == slot['adopted_version_id'] else ''), v['id'])

    def edit(self, method, *args):
        if not self.detail: return
        d = self.detail['draft']; track, key, revision = d['track_id'], d['id'], d['revision']
        slot = self.selected_slot(); self.pending_slot = slot['id'] if slot else None
        self.saved.setText('正在保存…')
        def failed(exc): self.saved.setText('保存失败：'+str(exc))
        self.host.busy(lambda: getattr(self.service, method)(track, key, revision, *args), lambda _: self.reload(key), failed)

    def import_images(self):
        if not self.detail: return
        paths, _ = QFileDialog.getOpenFileNames(self, '选择当前任务的 GPT 成品', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if not paths: return
        targets = [s['id'] for s in self.active_slots()]; dialog = ImportImages(self, paths, targets)
        d = dict(self.detail['draft'])
        def save():
            images = [ImageInput(p) for p in dialog.paths]; slots = targets if dialog.mode.currentData() == 'replace' else None
            dialog.setEnabled(False)
            def success(_): dialog.setEnabled(True); dialog.accept(); self.reload(d['id'])
            def failed(exc): dialog.setEnabled(True); dialog.error.setText('导入失败：'+str(exc))
            self.host.busy(lambda: self.service.import_images(d['track_id'], d['id'], d['revision'], images, slots), success, failed)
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
                def success(_): dialog.setEnabled(True); dialog.accept(); self.reload(d['id'])
                def failed(exc): dialog.setEnabled(True); dialog.error.setText('保存失败：'+str(exc))
                self.host.busy(lambda: self.service.change_reference(d['track_id'], d['id'], d['revision'], entry['source_version_id'], entry['images']), success, failed)
            dialog.on_save = save; dialog.exec()
        self.host.busy(lambda: self.service.references(d['track_id']), preview)
