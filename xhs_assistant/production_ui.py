"""2A plan preview and manual image editing, using the library's serialized worker."""
from .status_hint import StatusHint
import json
import random
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker, QSize, QTimer, QEvent, QPoint, QRect
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QSpinBox, QLineEdit, QFormLayout, QDialog, QDialogButtonBox, QListWidget, QListWidgetItem,
    QSplitter, QScrollArea, QLayout, QFileDialog, QMessageBox, QPlainTextEdit, QInputDialog, QSizePolicy, QPushButton)

from .library_ui import Gallery, button
from .importers import ImageInput
from .production import Production
from .task_table import TaskTable
from .topics import Topics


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
        self.media_only = 'track' not in preview
        self.refs = {r['id']: r for r in preview['references']}
        self.on_save = None
        self.setWindowTitle('创建前预览：逐篇选择参考组'); self.resize(1100, 800)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"本次 {len(preview['entries'])} 篇；参考组可重复使用。图片只作参考，导入成品后仍需后续审核。"))
        split = QSplitter(); layout.addWidget(split,1)
        self.tasks = QListWidget(); split.addWidget(self.tasks)
        right = QWidget(); rv = QVBoxLayout(right); split.addWidget(right); split.setSizes([220, 730])
        self.reference = QComboBox(self); self.reference.addItem('无来源（直接导入已有成品）', None)
        for ref in preview['references']:
            self.reference.addItem((ref['title'] or '无标题') + ' · ' + ref['id'][:6], ref['id'])
        if self.media_only:
            rv.addWidget(QLabel('图片参考来源'));rv.addWidget(self.reference)
        else:self.reference.hide()
        actions=QHBoxLayout();rv.addLayout(actions)
        button('整篇换参考' if not self.media_only else '换参考图片组', self.randomize, actions)
        if not self.media_only:button('混合随机',lambda:self.random_fields(['title','body','images','topics']),actions)
        if not self.media_only:
            fields=actions
            for f,label in [('title','换标题'),('body','换正文'),('images','换图片'),('topics','换话题')]:
                button(label,lambda checked=False,key=f:self.random_fields([key]),fields)
            from .topic_ui import TopicRange
            fields.addWidget(QLabel('话题数量'));self.topic_quantity=TopicRange()
            self.topic_quantity.setValue(preview.get('topic_quantity',5));fields.addWidget(self.topic_quantity)
        actions.addStretch()
        rv.addWidget(QLabel('标题'))
        self.title_preview=QLineEdit();self.title_preview.setReadOnly(True);self.title_preview.setAccessibleName('当前预览标题');rv.addWidget(self.title_preview)
        from .topic_ui import TopicEditor
        rv.addWidget(QLabel('话题（点击 × 移除，点击 ＋ 添加）'))
        self.topic_tags=TopicEditor(inline_add=True);self.topic_tags.setReadOnly(self.media_only)
        self.topic_tags.set_suggestions([t['name'] for t in preview.get('topic_pool',[])])
        self.topic_tags.textChanged.connect(self.edit_topics);rv.addWidget(self.topic_tags)
        rv.addWidget(QLabel('正文'))
        self.content_split=QSplitter(Qt.Vertical);self.content_split.setChildrenCollapsible(False);rv.addWidget(self.content_split,1)
        self.text=QPlainTextEdit();self.text.setReadOnly(True);self.text.setMinimumHeight(220)
        self.content_split.addWidget(self.text)
        image_area=QWidget();image_layout=QVBoxLayout(image_area);image_layout.setContentsMargins(0,0,0,0)
        self.gallery=Gallery();self.gallery.setMinimumHeight(140);image_layout.addWidget(self.gallery,1)
        toolbar=QHBoxLayout();image_layout.addLayout(toolbar)
        self.content_split.addWidget(image_area);self.content_split.setSizes([330,240])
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

    def edit_topics(self):
        entry=self.entry()
        if self.media_only or entry is None:return
        from .topics import parse_topics
        entry['values']['topics']=', '.join(parse_topics(self.topic_tags.toPlainText()))
        entry['sources']['topics']={'manual':True}

    def seed_entry(self, entry):
        from .topics import clean_body,parse_topics
        from .field_sampling import allowed
        ref=self.refs.get(entry['source_version_id'])
        entry['values']={f:ref[f] if ref else '' for f in ('title','body','topics')}
        if ref:
            entry['values']['body']=clean_body(ref['body'])
            entry['values']['topics']=', '.join(parse_topics(ref['topics']))
        entry['sources']={f:ref['id'] if ref else None for f in ('title','body','topics')}
        for field in ('title','body'):
            if ref and not allowed(ref,field):
                entry['values'][field]='';entry['sources'][field]=None
        self.sampling_tokens(entry)

    def sampling_tokens(self,entry):
        from .field_sampling import tokens
        chosen={}
        for field in ('title','body'):
            source=entry['sources'].get(field) or entry['source_version_id']
            if source in self.refs:chosen[field]=self.refs[source]
        entry['sampling_tokens']=tokens(chosen)

    def random_fields(self, fields):
        from .sampling import choose_sources
        from .topics import clean_body,parse_topics
        import copy
        entry=self.entry()
        if not entry:return
        try:
            updated=copy.deepcopy(entry)
            if 'values' not in updated:self.seed_entry(updated)
            previous={**updated['sources'],'images':updated['source_version_id']}
            references=list(self.refs.values())
            references=[r for r in references if 'images' not in fields or r.get('paths') or any(f in fields for f in ('title','body'))]
            chosen=choose_sources(references,[f for f in fields if f!='topics'],previous)
            if len(fields)==1 and fields[0] in chosen and chosen[fields[0]]['id']==previous.get(fields[0]):
                self.error.setText('当前只有这一份可用参考，本次未更换。');return
            for f,r in chosen.items():
                if f=='images':updated['source_version_id']=r['id'];updated['images']=json.loads(r['images'])
                else:updated['values'][f]=clean_body(r[f]) if f=='body' else r[f];updated['sources'][f]=r['id']
            message='已更新预览，点击创建并保存后生效。'
            if 'topics' in fields:
                pool=self.preview.get('topic_pool',[]);number=random.randint(*Topics.bounds(self.topic_quantity.value()))
                if not pool:raise ValueError('当前赛道没有可用话题，请到话题库添加。')
                items=random.sample(pool,min(number,len(pool)))
                old=set(parse_topics(updated['values']['topics']))
                if {t['name'] for t in items}==old and len(items)<len(pool):
                    alternatives=[t for t in pool if t['name'] not in old]
                    if alternatives:items[-1]=random.choice(alternatives)
                updated['values']['topics']=', '.join(t['name'] for t in items)
                updated['sources']['topics']={'items':items,'requested':number,'available':len(pool)}
                self.preview['topic_quantity']=self.topic_quantity.value()
                message+=f' 话题池 {len(pool)} 个，本次 {len(items)} 个。'
                if {t['name'] for t in items}==old and len(items)==len(pool):message+=' 已包含全部可用话题，无法再换新组合。'
            self.sampling_tokens(updated)
            entry.clear();entry.update(updated);self.show_entry();self.error.setText(message)
        except Exception as exc:self.error.setText(str(exc))

    def entry(self):
        i = self.tasks.currentRow()
        return self.preview['entries'][i] if i >= 0 else None

    def show_entry(self, *args):
        entry = self.entry()
        if entry is None: return
        blocker = QSignalBlocker(self.reference)
        self.reference.setCurrentIndex(self.reference.findData(entry['source_version_id']))
        ref = self.refs.get(entry['source_version_id'])
        if 'values' not in entry:self.seed_entry(entry)
        values=entry['values']
        self.title_preview.setText(values['title']);self.title_preview.setToolTip(values['title'])
        self.text.setPlainText(values['body'])
        with QSignalBlocker(self.topic_tags):self.topic_tags.setPlainText(values['topics'])
        paths = dict(zip(json.loads(ref['images']), ref['paths'])) if ref else {}
        self.gallery.set_images([paths[i] for i in entry['images']])
        from .title_policy import title_hint, count_title, RULE
        warnings=[]
        for i,item in enumerate(self.preview['entries']):
            if 'values' not in item:self.seed_entry(item)
            title=item['values']['title']
            over=count_title(title)>20
            self.tasks.item(i).setText(f'第 {i+1} 篇'+(' · 标题超限' if over else ''))
            if over:warnings.append(str(i+1))
        self.title_warning.setText(title_hint(values['title'])+'\n'+
            ('第 '+ '、'.join(warnings)+' 篇标题超限，创建后请修改；当前只保存制作草稿，不可直接填写发布。' if warnings else '创建时已检查参考标题，后续编辑会继续实时检查。'))
        self.title_warning.setToolTip(RULE)
        self.title_warning.setStyleSheet('color: #b42318;' if warnings else '')

    def change(self, *args):
        entry = self.entry()
        if entry is None: return
        key = self.reference.currentData(); ref = self.refs.get(key)
        entry['source_version_id'] = key; entry['images'] = json.loads(ref['images']) if ref else []
        self.seed_entry(entry)
        self.show_entry()

    def randomize(self):
        choices = [i for i in range(1, self.reference.count()) if i != self.reference.currentIndex()]
        if choices: self.reference.setCurrentIndex(random.choice(choices))
        else:self.error.setText('没有其他可用参考，本次未更换。')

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
        self.active_product = None; self.active_filter = '制作中'; self.active_queue_only = False
        from .production_layout import build_workspace
        build_workspace(self)
        self.pipeline_refresh_timer = QTimer(self, singleShot=True, interval=50)
        self.pipeline_refresh_timer.timeout.connect(self.refresh_pipeline_cards)
        self.pipeline_dirty_drafts = set()

    def adapt_workspace(self):
        if hasattr(self, 'content_flow'):
            self.content_flow.adapt()
            return
        if not hasattr(self, 'editor_scroll'): return
        narrow = self.editor_scroll.viewport().width() < 960
        orientation = Qt.Vertical if narrow else Qt.Horizontal
        changed = self.upper.orientation() != orientation
        self.upper.setOrientation(orientation)
        image_height=max(620,self.image_pane.minimumSizeHint().height()+8)
        self.image_scroll.setMinimumHeight(image_height if narrow else 0)
        self.copy.setMinimumHeight(520 if narrow else 0)
        self.upper.setMinimumHeight(image_height+528 if narrow else image_height)
        if changed:self.upper.setSizes([image_height, 520] if narrow else [520, 760])
        self.loading_cover.setGeometry(QRect(self.workspaces.mapTo(self,QPoint(0,0)),self.workspaces.size()))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            if watched is self.editor_scroll.viewport(): self.adapt_workspace()
            elif watched is self.upper:
                self.loading_cover.setGeometry(QRect(self.workspaces.mapTo(self,QPoint(0,0)),self.workspaces.size()))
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
        try:
            PublicationPlan(self.host.service).remove(self.host.current_track(), [r['id'] for r in self.checked_tasks()])
        except ValueError as exc:
            self.queue_hint.setText(str(exc)); return
        self.refresh_review_states(); self.filter_product(); self.queue_hint.success('已移出清单')

    def checked_tasks(self):
        return [self.tasks.item(i).data(Qt.UserRole) for i in range(self.tasks.count())
                if self.tasks.item(i).checkState() == Qt.Checked]

    def delete_checked_tasks(self):
        self.delete_tasks(self.checked_tasks())

    def delete_tasks(self, records):
        if self.host.future is not None:return
        if self.processing.running or self.browser.running or not self.copy.can_leave():
            self.queue_hint.setText('请等待图片处理、AI 请求或浏览器填写结束后再删除任务。');return
        if not records:
            self.queue_hint.setText('请先勾选要删除的任务。');return
        if not self.flush_copy():return
        track=self.host.current_track();keys=[r['id'] for r in records]
        prompt=QMessageBox(self);prompt.setWindowTitle('删除任务');prompt.setIcon(QMessageBox.Warning)
        prompt.setTextFormat(Qt.PlainText)
        prompt.setText(f'确定删除 {len(keys)} 个本地任务？\n\n'+
                       '\n'.join((r.get('copy_title') or '未填写标题')+' · '+r['id'][:8] for r in records[:8])+
                       ('\n其余任务见详细信息。' if len(records)>8 else '')+
                       '\n\n将删除本地笔记及其发布历史，并移出本次清单。'
                       '\n同时清理仅供本批笔记使用的最终确认成稿图及应用内对应的安卓 Live。'
                       '\n对标原图、商品参考图和已分发到手机同步目录的文件保留。此操作无法直接撤销。'
                       '\n小红书上的帖子会保留。待核实、正在处理或被未结束发布计划占用的任务不能删除。')
        prompt.setDetailedText('\n'.join(r['id']+' · '+(r.get('copy_title') or '未填写标题') for r in records))
        yes=prompt.addButton('删除任务',QMessageBox.AcceptRole)
        cancel=prompt.addButton('取消',QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel);prompt.setEscapeButton(cancel);prompt.exec()
        if prompt.clickedButton()!=yes:return
        def success(result):
            count, removed, failed = result
            self.clear();self.reload()
            self.queue_hint.success(f'已删除 {count} 个任务，清理 {removed} 个成稿图片文件。')
            if failed:
                QMessageBox.warning(self, '部分成稿图片未能删除', '\n'.join(failed))
        self.host.busy(lambda:self.service.delete_tasks(track,keys,report_images=True),success,operation='删除任务')

    def check_tasks(self, checked):
        with QSignalBlocker(self.tasks):
            for i in range(self.tasks.count()):
                self.tasks.item(i).setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.processing.update_checked()
        if hasattr(self, "content_flow"): self.content_flow.refresh()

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

    def refresh_review_states(self, *, follow_current=True):
        track = self.host.current_track()
        if not track: return
        updated = {r['id']: r for r in self.service.list_drafts(track)}
        stages = self.content_flow.panel.review_stages(updated.values()) if hasattr(self, 'content_flow') else {}
        for record in self.records:
            if record['id'] in updated: record.update(updated[record['id']])
        for i in range(self.tasks.count()):
            record = self.tasks.item(i).data(Qt.UserRole)
            if record['id'] in updated: self.tasks.update_record(i, self.pipeline_record(
                updated[record['id']], stages.get(record['id'], {})))
        product = self.products.currentData()
        if product:
            self.stats[product] = self.service.statistics(track, product)
        self.render_summary()
        if hasattr(self, "content_flow"): self.content_flow.refresh()
        if follow_current:self.sync_task_categories()

    def matches_task_filter(self, record):
        mode = self.task_filter.currentData()
        return (mode == 'all' or record.get('task_category') == mode) and (not self.queue_only.isChecked() or record.get('in_queue'))

    def visible_task_records(self, subset=None):
        product = self.products.currentData()
        text = self.search.text().strip().casefold()
        records = [r for r in (self.records if subset is None else subset)
                if r['product_id'] == product and self.matches_task_filter(r)
                and (not text or text in (r['name']+' '+r['external_id']+' '+r['id']+' '+(r.get('copy_title') or '')).casefold())]
        flow = getattr(self, 'content_flow', None)
        stages = flow.panel.review_stages(records) if flow else {}
        return [self.pipeline_record(row, stages.get(row['id'], {})) for row in records]

    def pipeline_record(self, record, stage):
        flow = getattr(self, 'content_flow', None)
        if flow is None:
            return record
        category = record['task_category']
        ai = flow.panel.bulk.state_for(record['id']) or {}
        local = flow.local_queue.state_for(record['id']) or {}
        a, b = ai.get('state'), local.get('state')
        badge, progress = None, ''
        if b == 'needs_location':
            badge, progress = ('待选地址', 'danger'), local['error']
        elif a == 'running':
            badge = ('AI 生成中', 'teal')
        elif b in ('cleaning', 'live_generating', 'confirming'):
            badge = ({'cleaning': '去水印中', 'live_generating': 'Live 生成中', 'confirming': '成稿确认'}[b], 'blue')
        elif a in ('queued', 'waiting') and ai['priority'] == 0:
            badge = ('重做排队', 'coral')
        elif a in ('queued', 'waiting') or b in ('queued', 'waiting'):
            badge = ('AI 排队中' if a in ('queued', 'waiting') else '待后处理', 'slate')
        elif category == '待发布':
            badge = ('待分发', 'green')
        elif category == '制作中':
            if stage.get('reviewable'):
                badge, progress = ('待审核', 'amber'), '候选已齐 · 点开速审'
            elif b == 'failed':
                badge, progress = ('后处理失败', 'danger'), local['error']
            elif a == 'failed' and not (record.get('copy_confirmed') and record.get('images_confirmed')):
                badge, progress = ('生成失败', 'danger'), ai['error']
            elif stage.get('marked'):
                badge, progress = ('已标重做', 'coral'), f"{stage['marked']} 张已标重做"
        if a in ('running', 'queued', 'waiting') and not progress:
            progress = f"完成 {ai['done']} / {len(ai['rounds'])} 轮"
        return dict(record, pipeline_badge=badge, pipeline_progress=progress)

    def schedule_pipeline_refresh(self, draft_ids):
        if draft_ids:
            self.pipeline_dirty_drafts.update(draft_ids)
            self.pipeline_refresh_timer.start()

    def take_pipeline_updates(self):
        dirty = self.pipeline_dirty_drafts
        self.pipeline_dirty_drafts = set()
        track = self.host.current_track()
        affected = [row for row in self.records if row['id'] in dirty] if track and dirty else []
        updated = {row['id']: row for row in self.service.list_drafts(
            track, draft_ids=[record['id'] for record in affected])} if affected else {}
        category_changed = False
        for record in affected:
            key = record['id']
            if key in updated:
                category_changed |= record['task_category'] != updated[key]['task_category']
                record.update(updated[key])
        missing = {record['id'] for record in affected} - updated.keys()
        if missing:
            self.records = [record for record in self.records if record['id'] not in missing]
        return updated, missing, category_changed or bool(missing)

    def refresh_pipeline_cards(self):
        self.pipeline_refresh_timer.stop()
        updated, missing, category_changed = self.take_pipeline_updates()
        if not updated and not missing:
            return
        track = self.host.current_track()
        current = updated.get(self.copy.key)
        selected = self.tasks.currentItem()
        mode = self.task_filter.currentData()
        defer_current = False
        if (current and selected and selected.data(Qt.UserRole)['id'] == current['id']
                and mode != 'all' and current['task_category'] != mode):
            if self.copy.dirty and not self.flush_copy():
                defer_current = True
                self.pipeline_dirty_drafts.add(current['id'])
            else:
                self.sync_task_categories()
        wanted = {row['id']: row for row in self.visible_task_records(updated.values())}
        old_count = self.tasks.count()
        removed_current = False
        with QSignalBlocker(self.tasks):
            for index in range(self.tasks.count()-1, -1, -1):
                key = self.tasks.item(index).data(Qt.UserRole)['id']
                if key not in updated and key not in missing:
                    continue
                if defer_current and current and key == current['id']:
                    continue
                row = wanted.pop(key, None)
                if row is not None:
                    self.tasks.update_record(index, row)
                else:
                    if key == self.copy.key:
                        removed_current = True
                    self.tasks.removeRow(index)
            if wanted:
                order = {row['id']: index for index, row in enumerate(self.records)}
                for key in sorted(wanted, key=order.__getitem__):
                    index = next((i for i in range(self.tasks.count())
                                  if order.get(self.tasks.item(i).data(Qt.UserRole)['id'], -1) > order[key]), self.tasks.count())
                    self.tasks.add_record(wanted[key], index=index)
        if removed_current:
            if self.tasks.count():
                self.tasks.setCurrentRow(0)
            else:
                self.copy.clear_view()
                self.clear_detail()
        processing = self.processing
        processing.update_checked()
        slot = self.selected_slot()
        processing.retry.setEnabled(not processing.engine_busy and bool(slot and slot['adopted_version_id']))
        if category_changed:
            product = self.products.currentData()
            if product:
                self.stats[product] = self.service.statistics(track, product)
        if category_changed or old_count != self.tasks.count():
            self.render_summary()

    def select_pipeline_note(self, track, key):
        if self.host.future is not None or not self.host.navigate('任务编排') or not self.flush_copy():
            return
        if track != self.host.current_track():
            index = self.host.tracks.findData(track)
            if index >= 0:
                with QSignalBlocker(self.host.tracks):
                    self.host.tracks.setCurrentIndex(index)
                self.host.refresh(pipeline_note=key)
            return
        self.select_pipeline_row(key)

    def select_pipeline_row(self, key):
        if self.pipeline_refresh_timer.isActive():
            self.refresh_pipeline_cards()
        record = next((row for row in self.records if row['id'] == key), None)
        if record is None:
            return False
        if not any(self.tasks.item(i).data(Qt.UserRole)['id'] == key for i in range(self.tasks.count())):
            with QSignalBlocker(self.products), QSignalBlocker(self.task_filter), QSignalBlocker(self.queue_only), QSignalBlocker(self.search):
                product_index = self.products.findData(record['product_id'])
                if product_index >= 0:
                    self.products.setCurrentIndex(product_index)
                filter_index = self.task_filter.findData(record['task_category'])
                if filter_index < 0:
                    filter_index = self.task_filter.findData('all')
                if filter_index >= 0:
                    self.task_filter.setCurrentIndex(filter_index)
                self.queue_only.setChecked(False)
                self.search.clear()
            self.filter_product(select=False)
        for index in range(self.tasks.count()):
            if self.tasks.item(index).data(Qt.UserRole)['id'] == key:
                self.tasks.setCurrentRow(index)
                return True
        return False

    def sync_task_categories(self):
        # Keep working through the current list when a confirmation or dispatch moves a note.
        if (self.task_filter.currentData() != self.active_filter or self.products.currentData() != self.active_product
                or self.queue_only.isChecked() != self.active_queue_only): return
        current = next((r for r in self.records if r['id'] == self.copy.key), None)
        old = self.tasks.currentItem()
        old_record = old.data(Qt.UserRole) if old else None
        wanted = self.visible_task_records()
        mode = self.task_filter.currentData()
        destination = current['task_category'] if current else None
        keep_working = bool(wanted) and (
            (mode == '制作中' and destination in ('待发布', '已分发'))
            or (mode == '待发布' and destination == '已分发')
        )
        if (current and old_record and mode != 'all' and current['task_category'] != mode
                and not keep_working):
            with QSignalBlocker(self.task_filter):
                self.task_filter.setCurrentIndex(self.task_filter.findData(current['task_category']))
            self.active_filter = current['task_category']
            wanted = self.visible_task_records()
        if [r['id'] for r in wanted] == [self.tasks.item(i).data(Qt.UserRole)['id'] for i in range(self.tasks.count())]: return
        checked = {r['id'] for r in self.checked_tasks()}
        with QSignalBlocker(self.tasks):
            self.tasks.clear()
            for record in wanted:
                self.tasks.add_record(record)
                if record['id'] in checked: self.tasks.item(self.tasks.count()-1).setCheckState(Qt.Checked)
            index = next((i for i,r in enumerate(wanted) if r['id'] == self.copy.key), -1)
            self.tasks.setCurrentRow(index)
        if index < 0:
            if self.tasks.count(): self.tasks.setCurrentRow(0)
            else: self.copy.clear_view(); self.clear_detail()
        self.processing.update_task_states(); self.render_summary()
        if hasattr(self, 'content_flow'): self.content_flow.refresh()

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
        if hasattr(self, "content_flow"): self.content_flow.refresh()
        self.skill_workspace.activate(None)
        self.resample_button.setEnabled(False)
        if hasattr(self, 'loading_cover'): self.loading_cover.hide()
        self.info.setText('选择任务继续制作。'); self.large_preview.display(); self.gallery.clear(); self.versions.clear(); self.removed.clear(); self.saved.clear()
        self.processing.refresh()
        if hasattr(self, "content_flow"): self.content_flow.refresh()

    def clear(self):
        self.pipeline_refresh_timer.stop()
        self.pipeline_dirty_drafts.clear()
        self.copy.clear_view()
        self.records = []; self.stats = {}; self.clear_detail()
        with QSignalBlocker(self.products): self.products.clear()
        with QSignalBlocker(self.tasks): self.tasks.clear()
        self.processing.update_checked()
        self.summary.clear()
        self.empty_tasks.show()

    def reload(self, selected=None, *, product_id=None, pipeline_note=None):
        if not self.flush_copy(): return
        if selected is None: selected = self.copy.key
        track = self.host.current_track(); product = product_id or self.products.currentData()
        self.clear()
        if not track: return
        service = self.service
        def load():
            from . import manual_notes
            if manual_notes.ENABLED: manual_notes.ensure_collection(self.host.service,track)
            products = self.host.service.list_products(track)
            if manual_notes.ENABLED: products=[p for p in products if p['id']=='manual-notes:'+track]
            return products, service.list_drafts(track), {p['id']: service.statistics(track, p['id']) for p in products}, {
                p['id']: self.host.service.product_preview_paths(p) for p in products}, self.host.service.db.get('last_content_product:'+track)
        def finish(value):
            if track != self.host.current_track(): return
            products, self.records, self.stats, paths, remembered = value
            with QSignalBlocker(self.products):
                for p in products:
                    self.products.addItem((p['name'] or '未命名商品')+' · '+p['external_id'], p['id'])
                    from .product_widgets import PRODUCT_ROLE
                    self.products.setItemData(self.products.count()-1, dict(name=p['name'],external_id=p['external_id'],paths=[str(path) for path in paths[p['id']]]), PRODUCT_ROLE)
                    self.products.setItemData(self.products.count()-1, p['name']+'\nID：'+p['external_id'], Qt.ToolTipRole)
                i = self.products.findData(product)
                if i < 0: i = self.products.findData(remembered)
                if i >= 0: self.products.setCurrentIndex(i)
            self.host.plan_form.sync()
            if pipeline_note and self.select_pipeline_row(pipeline_note):
                return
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
            with QSignalBlocker(self.queue_only): self.queue_only.setChecked(self.active_queue_only)
            return
        if self.pipeline_refresh_timer.isActive():
            self.pipeline_refresh_timer.stop()
            self.take_pipeline_updates()
        track=self.host.current_track();product=self.products.currentData()
        if track and product:
            try:
                preference='last_content_product:'+track
                if self.host.service.db.get(preference)!=product:self.host.service.db.set(preference,product)
            except Exception as exc:
                with QSignalBlocker(self.products):self.products.setCurrentIndex(self.products.findData(self.active_product))
                self.saved.setText('商品选择未保存：'+str(exc));return
        selected = self.copy.key
        self.copy.clear_view(); self.clear_detail()
        self.active_product = self.products.currentData(); self.active_filter = self.task_filter.currentData()
        self.active_queue_only = self.queue_only.isChecked()
        with QSignalBlocker(self.tasks):
            self.tasks.clear()
            for r in self.visible_task_records():
                self.tasks.add_record(r)
        self.processing.update_checked()
        self.processing.update_progress()
        self.processing.update_task_states()
        self.render_summary()
        if select and self.tasks.count():
            index = next((i for i in range(self.tasks.count()) if self.tasks.item(i).data(Qt.UserRole)['id'] == selected), 0)
            self.tasks.setCurrentRow(index)

    def render_summary(self):
        self.empty_tasks.setVisible(self.tasks.count() == 0)
        self.empty_tasks.setText('没有符合搜索条件的任务。\n可清空右上角的搜索词。' if self.search.text().strip()
                                 else '当前筛选下暂无笔记。\n可切换分类、取消“仅看本次清单”，或新建笔记。')
        s = self.stats.get(self.products.currentData())
        if s:
            published = (f"已采集 {s['collected']} 篇，补采未完成" if s['published'] is None
                         else f"{s['published']} 篇（截至 {s['through']}）")
            records = [r for r in self.records if r['product_id'] == self.products.currentData()]
            queued = sum(bool(r.get('in_queue')) for r in records)
            from .task_status import TASK_FILTERS
            counts = ' · '.join(f"{label} {sum(r.get('task_category') == value for r in records)}"
                                for label, value in TASK_FILTERS if value != 'all')
            self.summary.setText(f'历史发布：{published}　当前任务：{counts}　｜　本次清单 {queued}')
        else: self.summary.setText('先在商品库添加当前赛道的商品。')

    def new_plan(self):
        if self.host.future is not None or not self.flush_copy():return
        from . import manual_notes
        if manual_notes.ENABLED:
            from .manual_notes_ui import NewNoteDialog
            track=self.host.current_track()
            if not track:
                self.host.status.setText('请先新建或选择赛道。');return
            dialog=NewNoteDialog(self)
            if dialog.exec()!=QDialog.Accepted:return
            title,body,topics,paths=dialog.values()
            self.host.busy(lambda:manual_notes.create_note(self.host.service,track,title,body,topics,paths),
                           lambda key:self.creation_finished([key]))
            return
        if not self.products.currentData():
            self.host.status.setText('请先在任务编排中选择商品，再新建笔记。');return
        self.host.plan_form.sync()
        self.host.plan_form.result.setText('创建后直接进入任务编排，逐篇编辑或重新取材。')
        self.host.plan_form.exec()

    def creation_finished(self, keys, *, product_id=None):
        with QSignalBlocker(self.search), QSignalBlocker(self.task_filter):
            self.search.clear()
            self.task_filter.setCurrentIndex(self.task_filter.findData('制作中'))
        with QSignalBlocker(self.queue_only): self.queue_only.setChecked(False)
        self.active_filter='制作中'; self.active_queue_only=False
        self.reload(keys[0], product_id=product_id)

    def resample(self, kind):
        if self.host.future is not None or not self.detail or not self.flush_copy():return
        if self.copy.fill_locked or self.processing.running:
            self.saved.setText('请等待当前图片处理或填写结束后再重新取材。');return
        from .material_ui import MaterialDialog
        dialog=MaterialDialog(self,kind)
        dialog.exec()

    def show_task(self, *args):
        if not self.flush_copy():
            with QSignalBlocker(self.tasks):
                self.tasks.setCurrentRow(next((i for i in range(self.tasks.count()) if self.tasks.item(i).data(Qt.UserRole)['id'] == self.copy.key), -1))
            return
        item = self.tasks.currentItem()
        if not item: self.clear_detail(); return
        self.generation += 1; generation = self.generation; self.detail = None
        if hasattr(self, "content_flow"): self.content_flow.refresh()
        self.skill_workspace.activate(None)
        self.resample_button.setEnabled(False)
        key = item.data(Qt.UserRole)['id']; track = self.host.current_track()
        self.info.setText('正在读取所选任务…')
        self.loading_cover.setGeometry(QRect(self.workspaces.mapTo(self, QPoint(0, 0)), self.workspaces.size())); self.loading_cover.show(); self.loading_cover.raise_(); self.loading_cover.setFocus()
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
        self.resample_button.setEnabled(True)
        selected = self.selected_slot()
        selected_id = selected['id'] if selected else self.pending_slot
        self.detail = detail; d = detail['draft']; p = detail['product']; source = detail['source']
        self.skill_workspace.activate(detail)
        self.info.setToolTip(p['name']+' · 商品 ID：'+p['external_id']+'\n特征：'+(p['features'] or '未填写')+'\n规格：'+(p['specs'] or '未填写')+'\n图片参考：'+(source['title'] if source else '未知'))
        self.info.setText(p['name']+' · 商品 ID：'+p['external_id'])
        from . import manual_notes
        if manual_notes.ENABLED:
            self.info.setText('手动笔记 · 不挂商品');self.info.setToolTip('当前笔记的参考图及图片版本')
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
        if hasattr(self, 'content_flow'): self.content_flow.refresh()

    def local_controls(self):
        # Keep the current copy editor and images visible and usable during a save.
        return [self.tasks, self.products, self.host.tracks, self.search, *self.host.navigation.controls,
                *self.image_pane.findChildren(QPushButton),
                *self.image_file_tools.findChildren(QPushButton), *self.image_order_tools.findChildren(QPushButton),
                self.version_dialog, self.restore_dialog, self.skill_workspace,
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
        self.skill_workspace.select_slot(slot['id'] if slot else None)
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

    def reorder_images(self, context, ordered_ids, moved_slot):
        if not self.detail or self.host.future is not None or self.copy.fill_locked or self.processing.running:return
        draft=self.detail['draft']
        if context!=(draft['track_id'],draft['id'],draft['revision']):
            self.saved.setText('图片或任务已变化，请重新拖动排序。');return
        ids=[s['id'] for s in self.active_slots()]
        if len(ids)!=len(ordered_ids) or set(ids)!=set(ordered_ids) or moved_slot not in ids:return
        if ids==ordered_ids:return
        self.gallery.setCurrentRow(ids.index(moved_slot))
        self.save_media(dict(draft),'reorder',(list(ordered_ids),))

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
        self.resample('images')
