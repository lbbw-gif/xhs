"""Read-only candidate comparison: never a second editing workspace."""
from math import ceil
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPlainTextEdit,
                              QScrollArea, QWidget)
from .library_ui import Gallery, button
from .material_sampling import MaterialSampling, LABELS, KINDS
from .topics import Topics
from .topic_ui import TopicRange


class ComparisonGallery(Gallery):
    """Full-image thumbnails that use the available comparison pane."""
    def __init__(self):
        super().__init__()
        self.setMinimumSize(180,220)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setResizeMode(self.ResizeMode.Adjust)
        self.setMovement(self.Movement.Static)
        self.setSpacing(6)

    def set_images(self, paths):
        super().set_images(paths)
        for i in range(self.count()):
            item=self.item(i)
            item.setIcon(QIcon(item.data(Qt.UserRole)))
            item.setText(f'第 {i+1} 张')
        self.fit_grid()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit_grid()

    def fit_grid(self):
        width=max(150,self.viewport().width()-16)
        columns=max(1,width//220)
        cell=width//columns-12
        rows=max(1,ceil(self.count()/columns))
        height=max(180,min(330,(self.viewport().height()-16)//rows-12))
        self.setGridSize(QSize(cell,height))
        self.setIconSize(QSize(max(100,cell-20),height-36))


class MaterialDialog(QDialog):
    def __init__(self, ui, kind):
        super().__init__(ui)
        self.ui=ui;self.service=MaterialSampling(ui.service);self.kind=kind
        self.track=ui.host.current_track();self.key=ui.copy.key;self.candidate=None;self.saving=False
        self.setWindowTitle('重新随机 · '+LABELS[kind]);self.resize(1060,740)
        layout=QVBoxLayout(self)
        target=QLabel(f'仅当前笔记：{ui.copy.current["title"] or "未命名"} · {self.key[:8]}\n左侧任务勾选不会扩大范围。采用前不修改草稿；旧图片和文案历史保留。')
        target.setTextFormat(Qt.PlainText);target.setWordWrap(True);layout.addWidget(target)
        controls=QHBoxLayout();layout.addLayout(controls)
        self.quantity=TopicRange();self.quantity.setValue(Topics(ui.host.service).quantity_range(self.track))
        label=QLabel('话题数量');controls.addWidget(label);controls.addWidget(self.quantity)
        label.setVisible('topics' in KINDS[kind]);self.quantity.setVisible('topics' in KINDS[kind])
        self.reroll=button('再换一次',self.roll,controls);controls.addStretch()
        images_only=kind=='images'
        content=QWidget();columns=QHBoxLayout(content)
        if images_only:
            layout.addWidget(content,1)
            columns.setContentsMargins(0,8,0,8);columns.setSpacing(16)
        else:
            scroll=QScrollArea();scroll.setWidgetResizable(True);layout.addWidget(scroll,1);scroll.setWidget(content)
        self.columns=[]
        for title in (('当前图片','候选图片') if images_only else ('当前内容','候选内容')):
            pane=QWidget();col=QVBoxLayout(pane);columns.addWidget(pane,1);col.addWidget(QLabel(title))
            editors={}
            for field in KINDS[kind]:
                col.addWidget(QLabel('完整显示 · 双击放大' if images_only else {'title':'标题','body':'正文','images':'图片','topics':'话题'}[field]))
                editor=(ComparisonGallery() if images_only else Gallery()) if field=='images' else QPlainTextEdit()
                if field=='images' and not images_only:editor.setMinimumHeight(145);editor.setMaximumHeight(190)
                elif field=='images':pass
                else:
                    editor.setReadOnly(True);editor.setMinimumHeight(60 if field!='body' else 130)
                    if field!='body':editor.setMaximumHeight(85)
                col.addWidget(editor,1 if field=='body' or images_only else 0);editors[field]=editor
            if not images_only:col.addStretch()
            self.columns.append(editors)
        self.hint=QLabel();self.hint.setWordWrap(True);self.hint.setTextFormat(Qt.PlainText);layout.addWidget(self.hint)
        actions=QHBoxLayout();layout.addLayout(actions);actions.addStretch()
        self.adopt_button=button('采用到当前笔记',self.adopt,actions);button('取消',self.reject,actions)
        self.quantity.valueChanged.connect(self.quantity_changed)
        self.roll()

    def quantity_changed(self):
        self.adopt_button.setEnabled(False);self.hint.setText('话题数量已修改，请点击“再换一次”生成候选。')

    def roll(self):
        try:
            candidate=self.service.candidate(self.track,self.key,self.kind,self.quantity.value(),self.candidate)
            for editors,values in zip(self.columns,(candidate['before'],candidate['values'])):
                for f,editor in editors.items():
                    if f=='images':
                        paths=values.get(f,[]) if values is candidate['before'] else self.ui.host.service.paths(values.get(f,[]))
                        editor.set_images(paths)
                    else:editor.setPlainText(values.get(f,'（保留当前内容）'))
            self.candidate=candidate;self.candidate_range=self.quantity.value();self.adopt_button.setEnabled(True)
            self.hint.setText('将替换：'+'、'.join({'title':'标题','body':'正文','images':'图片','topics':'话题'}[f] for f in candidate['values'])+'。 '+' '.join(candidate['hints']))
        except Exception as exc:
            self.candidate=None;self.adopt_button.setEnabled(False);self.hint.setText(str(exc))

    def adopt(self):
        if not self.candidate or self.saving:return
        candidate=self.candidate
        if self.candidate_range!=self.quantity.value():self.quantity_changed();return
        self.saving=True;self.setEnabled(False)
        def success(_):
            self.saving=False;self.setEnabled(True);self.accept()
            if 'images' in candidate['values']:
                self.ui.pending_slot = None
                self.ui.gallery.setCurrentRow(-1)
            self.ui.show_task()
        def failed(exc):
            self.saving=False;self.setEnabled(True);self.adopt_button.setEnabled(False);self.hint.setText(str(exc))
        if not self.ui.host.busy(lambda:self.service.adopt(self.track,self.key,candidate),success,failed):
            self.saving=False;self.setEnabled(True)

    def reject(self):
        if not self.saving:super().reject()

    def closeEvent(self,event):
        if self.saving:event.ignore()
        else:super().closeEvent(event)
