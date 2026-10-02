"""Read-only candidate comparison: never a second editing workspace."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPlainTextEdit,
                              QScrollArea, QWidget)
from .library_ui import Gallery, button
from .material_sampling import MaterialSampling, LABELS, KINDS
from .topics import Topics
from .topic_ui import TopicRange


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
        scroll=QScrollArea();scroll.setWidgetResizable(True);layout.addWidget(scroll,1)
        content=QWidget();columns=QHBoxLayout(content);scroll.setWidget(content)
        self.columns=[]
        for title in ('当前内容','候选内容'):
            pane=QWidget();col=QVBoxLayout(pane);columns.addWidget(pane,1);col.addWidget(QLabel(title))
            editors={}
            for field in KINDS[kind]:
                col.addWidget(QLabel({'title':'标题','body':'正文','images':'图片','topics':'话题'}[field]))
                editor=Gallery() if field=='images' else QPlainTextEdit()
                if field=='images':editor.setMinimumHeight(145);editor.setMaximumHeight(190)
                else:
                    editor.setReadOnly(True);editor.setMinimumHeight(60 if field!='body' else 130)
                    if field!='body':editor.setMaximumHeight(85)
                col.addWidget(editor,1 if field=='body' else 0);editors[field]=editor
            col.addStretch();self.columns.append(editors)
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
