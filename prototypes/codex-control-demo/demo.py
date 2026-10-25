"""Minimal button-driven desktop proof; no production application imports."""
import argparse
import json
import os
from pathlib import Path
import time

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QFont, QFontDatabase, QPixmap
from PySide6.QtWidgets import (QApplication, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
    QVBoxLayout, QWidget)

from controller import Controller, write

DEFAULT_FEEDBACK = '保留准确商品描述，语气更自然口语化；正文分为两小段，最后以“日常搭配参考。”结尾。标题简洁，不新增材质、价格或功效。'
LABELS = dict(title='标题', body='正文', topics='标签')
STATUS = dict(ready='尚未请求', running='Codex 处理中', copy_done='文案已返回，等待反馈',
              rewrite_done='重写已返回，可确认并开始图片', complete='三轮验证完成',
              failed='本轮失败，已停止', stopped='已停止，不重试', timeout='已超时，不重试',
              interrupted='上次运行中断', failed_to_start='无法启动 Codex')

_fonts_loaded = False


def load_fonts():
    global _fonts_loaded
    if not _fonts_loaded:
        directory = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        for name in ('msyh.ttc', 'msyhbd.ttc'):
            font = directory / name
            if font.is_file():
                QFontDatabase.addApplicationFont(str(font))
        QApplication.instance().setFont(QFont('Microsoft YaHei', 10))
        _fonts_loaded = True


class Demo(QMainWindow):
    def __init__(self, package, command_override=None):
        super().__init__()
        load_fonts()
        self.root = Path(package).resolve()
        self.lock = QLockFile(str(self.root / 'demo.lock'))
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            raise ValueError('此任务包已有一个 Demo 打开，不能同时发起请求。')
        self.controller = Controller(self.root, self, command_override)
        self.setWindowTitle('Codex 软件控制最小验证 · 独立样本 · 最多三轮')
        self.resize(1180, 820)
        self.setMinimumSize(1000, 720)
        self.pending_close = False
        self.rendered_candidate = None
        content = QWidget()
        self.setCentralWidget(content)
        layout = QVBoxLayout(content)
        heading = QLabel('Codex 连续处理验证')
        heading.setStyleSheet('font-size:22px; font-weight:600')
        layout.addWidget(heading)
        detail = QLabel(self.controller.sample['product']['name'] + '\n2 张商品主图 + 1 张目标原图 · 文案 → 反馈重写 → 确认后出图')
        detail.setWordWrap(True)
        layout.addWidget(detail)
        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter, 1)
        text_panel = QWidget()
        text_layout = QVBoxLayout(text_panel)
        splitter.addWidget(text_panel)
        self.current = {}
        self.candidate = {}
        for title, editors, values, editable in (
                ('当前文案（隔离副本）', self.current, self.controller.sample['original'], False),
                ('Codex 返回文案（可在确认前修改）', self.candidate, {}, True)):
            text_layout.addWidget(QLabel(title))
            form = QFormLayout()
            text_layout.addLayout(form, 1)
            for field in LABELS:
                editor = QPlainTextEdit(values.get(field, ''))
                editor.setReadOnly(not editable)
                editor.setMinimumHeight(38)
                editor.setMaximumHeight(110 if field == 'body' else 55)
                editor.setAccessibleName(title + LABELS[field])
                form.addRow(LABELS[field], editor)
                editors[field] = editor
        image_panel = QWidget()
        image_layout = QVBoxLayout(image_panel)
        splitter.addWidget(image_panel)
        self.source_image = self.image_box('原始目标图', image_layout)
        self.output_image = self.image_box('返回图片（确认文案后才生成）', image_layout)
        source = next(i for i in self.controller.sample['images'] if i['role'] == 'target-1')
        self.load_image(self.source_image, self.root / source['path'])
        splitter.setSizes([650, 480])
        layout.addWidget(QLabel('修改意见（用于第二轮反馈重写）'))
        self.feedback = QLineEdit(self.controller.state.get('feedback', DEFAULT_FEEDBACK))
        self.feedback.setAccessibleName('文案修改意见')
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.generate = QPushButton('生成文案')
        self.rewrite = QPushButton('按反馈重写')
        self.image = QPushButton('确认文案并生成图片')
        self.stop_button = QPushButton('停止')
        for button in (self.generate, self.rewrite, self.image, self.stop_button):
            button.setMinimumHeight(38)
            actions.addWidget(button)
        self.generate.clicked.connect(lambda: self.invoke('copy'))
        self.rewrite.clicked.connect(lambda: self.invoke('rewrite'))
        self.image.clicked.connect(lambda: self.invoke('image'))
        self.stop_button.clicked.connect(lambda: self.controller.stop())
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.session = QLabel()
        self.session.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.session)
        hint = QLabel('三轮请求、一次出图；失败或停止后不重试。正式应用和正式资料不写入。\n任务与证据目录：' + str(self.root))
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#526075')
        layout.addWidget(hint)
        self.setStyleSheet('QWidget { font-family:"Microsoft YaHei UI"; font-size:13px; } QPlainTextEdit,QLineEdit { padding:5px; }')
        self.controller.changed.connect(self.refresh)
        self.controller.completed.connect(self.on_completed)
        self.refresh()

    def image_box(self, title, layout):
        layout.addWidget(QLabel(title))
        view = QLabel('尚无图片')
        view.setAlignment(Qt.AlignCenter)
        view.setMinimumSize(260, 190)
        view.setStyleSheet('background:#eef1f6; border:1px solid #d8dee9;')
        layout.addWidget(view, 1)
        return view

    def load_image(self, label, path):
        pixmap = QPixmap(str(path))
        label.setPixmap(pixmap.scaled(420, 245, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def candidate_values(self):
        return {field: editor.toPlainText() for field, editor in self.candidate.items()}

    def invoke(self, stage):
        try:
            if stage != 'copy':
                self.controller.state['feedback'] = self.feedback.text()
            action = dict(stage=stage, source='QPushButton.clicked', clicked_epoch=time.time(),
                          candidate=self.candidate_values() if stage != 'copy' else None,
                          feedback=self.feedback.text() if stage == 'rewrite' else '')
            with (self.root / 'ui-actions.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(action, ensure_ascii=False) + '\n')
            self.controller.start(stage, self.feedback.text(), self.candidate_values() if stage != 'copy' else None)
        except Exception as error:
            self.status.setText('未发起请求：' + str(error))

    def refresh(self):
        state = self.controller.state
        candidate = state.get('candidate_draft') or state.get('candidate')
        signature = json.dumps(candidate, ensure_ascii=False)
        if candidate and signature != self.rendered_candidate:
            for field, editor in self.candidate.items():
                editor.setPlainText(candidate[field])
            self.rendered_candidate = signature
        status = state['status']
        running = self.controller.process is not None
        self.generate.setEnabled(status == 'ready' and not running)
        self.rewrite.setEnabled(status == 'copy_done' and not running)
        self.image.setEnabled(status == 'rewrite_done' and not running)
        self.stop_button.setEnabled(running)
        self.feedback.setEnabled(not running)
        for editor in self.candidate.values():
            editor.setReadOnly(running or status not in ('copy_done', 'rewrite_done'))
        message = STATUS.get(status, status) + ' · 已使用 %d / 3 轮' % len(state['rounds'])
        if running:
            message += ' · 本轮 %.0f / %d 秒' % (time.monotonic() - self.controller.started_clock, self.controller.limit)
        if state.get('error'):
            message += '\n' + state['error']
        self.status.setText(message)
        self.session.setText('会话：' + (state['session_id'] or '尚未创建'))
        if state.get('image'):
            self.load_image(self.output_image, state['image']['path'])

    def on_completed(self, result):
        self.refresh()
        if self.pending_close:
            self.close()

    def closeEvent(self, event):
        if self.controller.process:
            self.pending_close = True
            event.ignore()
            self.controller.stop()
            return
        if self.controller.state['status'] in ('copy_done', 'rewrite_done'):
            self.controller.state['candidate_draft'] = self.candidate_values()
            self.controller.state['feedback'] = self.feedback.text()
            self.controller.save()
        self.lock.unlock()
        event.accept()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--package', required=True)
    args = parser.parse_args()
    app = QApplication([])
    try:
        window = Demo(args.package)
    except Exception as error:
        QMessageBox.critical(None, 'Demo 未启动', str(error))
        return 1
    window.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
