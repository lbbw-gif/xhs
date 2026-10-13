"""Small manual creation form, using the existing editing workspace afterward."""
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QFormLayout,QLineEdit,QPlainTextEdit,
    QPushButton,QFileDialog,QLabel,QDialogButtonBox)


class NewNoteDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle('新建手动笔记 · 不挂商品');self.resize(680,560)
        self.paths=[]
        layout=QVBoxLayout(self);form=QFormLayout();layout.addLayout(form)
        self.title=QLineEdit();self.body=QPlainTextEdit();self.topics=QLineEdit()
        form.addRow('标题（最多 20 字）',self.title);form.addRow('正文',self.body);form.addRow('话题（逗号分隔）',self.topics)
        button=QPushButton('选择参考图片');button.clicked.connect(self.choose);layout.addWidget(button)
        self.images=QLabel('至少选择一张图片，按选择顺序创建图片位置。');self.images.setWordWrap(True);layout.addWidget(self.images)
        hint=QLabel('创建后可继续编辑文案，在图片制作中填写要求并复制 Codex 指令；采用成品后去暗水印，再确认发布。');hint.setWordWrap(True);layout.addWidget(hint)
        self.error=QLabel();self.error.setWordWrap(True);layout.addWidget(self.error)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('创建笔记')
        buttons.accepted.connect(self.validate);buttons.rejected.connect(self.reject);layout.addWidget(buttons)

    def choose(self):
        paths,_=QFileDialog.getOpenFileNames(self,'选择参考图片','','图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if paths:self.paths=paths;self.images.setText('\n'.join(f'{i+1}. {p}' for i,p in enumerate(paths)))

    def values(self):return self.title.text(),self.body.toPlainText(),self.topics.text(),list(self.paths)

    def validate(self):
        from .title_policy import count_title
        if not self.title.text().strip() or not self.body.toPlainText().strip():self.error.setText('请填写标题和正文。');return
        if count_title(self.title.text())>20:self.error.setText('标题不能超过 20 字。');return
        if not self.paths:self.error.setText('请选择至少一张参考图。');return
        self.accept()
