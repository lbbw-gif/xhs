from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QFrame, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from . import __version__
from .storage import Runtime, data_root, write_json


class MainWindow(QMainWindow):
    def __init__(self, runtime: Runtime):
        super().__init__()
        self.runtime = runtime
        self.setWindowTitle(f"小红书助手 · 开发验证版 {__version__}")
        self.resize(940, 650)
        self.setMinimumSize(700, 500)
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(40, 36, 40, 36)
        layout.setSpacing(18)
        title = QLabel("小红书助手")
        title.setObjectName("title")
        layout.addWidget(title)
        layout.addWidget(QLabel("第 0 阶段 · 本地工程验证"))
        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(24, 22, 24, 22)
        info = QLabel("基础工程已启动\n\n本版验证数据保存、独立运行与构建交付。\n商品库、笔记库、二创和发布将在后续阶段实现。")
        info.setWordWrap(True)
        card_layout.addWidget(info)
        self.status = QLabel("正在检查本地数据…")
        self.status.setWordWrap(True)
        card_layout.addWidget(self.status)
        path_label = QLabel("当前数据目录\n" + str(runtime.root))
        path_label.setWordWrap(True)
        card_layout.addWidget(path_label)
        layout.addWidget(card)
        self.check_button = QPushButton("检查本地数据")
        self.check_button.clicked.connect(self.check)
        layout.addWidget(self.check_button)
        open_button = QPushButton("打开数据目录")
        open_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(runtime.root))))
        layout.addWidget(open_button)
        layout.addStretch()
        layout.addWidget(QLabel("此版本不会调用 AI、打开浏览器或发布笔记。"))
        self.setCentralWidget(root)
        self.setStyleSheet("""
            QMainWindow { background: #f7f7f6; }
            QWidget { font-family: 'Microsoft YaHei UI'; font-size: 14px; color: #292929; }
            QLabel#title { font-size: 30px; font-weight: 600; }
            QFrame#card { background: white; border: 1px solid #dededb; border-radius: 12px; }
            QPushButton { padding: 12px; border: 1px solid #cececa; border-radius: 7px; background: white; }
            QPushButton:hover { background: #ededeb; }
        """)
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.poll)
        self.future = None
        self.last_health = None
        self.check()

    def check(self):
        if self.future is not None:
            return
        self.check_button.setEnabled(False)
        self.status.setText("正在检查本地数据…")
        self.future = self.runtime.db.health()
        self.timer.start()

    def poll(self):
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        try:
            self.last_health = self.future.result()
            if self.last_health["integrity"] != "ok":
                raise RuntimeError("数据库完整性检查未通过")
            self.status.setText("本地数据检查通过 · 草稿和任务将保存到此目录")
        except Exception as exc:
            self.status.setText("检查失败：" + str(exc))
            self.runtime.logger.exception("Health check failed")
        finally:
            self.future = None
            self.check_button.setEnabled(True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="小红书助手 M0")
    parser.add_argument("--data-dir", type=Path, help="独立数据目录，默认程序旁 data")
    parser.add_argument("--self-test", type=Path, help="仅在全新目录内执行隔离启动检查")
    args = parser.parse_args(argv)
    if args.self_test and args.data_dir:
        parser.error("--self-test 不可与 --data-dir 同时使用")
    if args.self_test and args.self_test.exists():
        parser.error("自检目录必须尚不存在，避免使用已有用户数据")
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("小红书助手")
    runtime = None
    try:
        root = data_root(args.self_test / "data" if args.self_test else args.data_dir)
        runtime = Runtime(root)
        window = MainWindow(runtime)
        window.show()
        if args.self_test:
            elapsed = {"ticks": 0}
            def finish_test():
                elapsed["ticks"] += 1
                if window.last_health is None and elapsed["ticks"] < 50:
                    QTimer.singleShot(100, finish_test)
                    return
                health = window.last_health or {}
                screenshot_ok = window.grab().save(str(args.self_test / "window.png"))
                passed = health.get("integrity") == "ok" and screenshot_ok
                write_json(args.self_test / "self-test.json", {
                    "passed": passed, "version": __version__, "health": health,
                    "data_dir": str(root), "screenshot_saved": screenshot_ok,
                    "boundary": "只证明基础启动与本地保存，不验证业务、外部 API 或真实发布",
                })
                window.close()
                app.exit(0 if passed else 1)
            QTimer.singleShot(200, finish_test)
        return app.exec()
    except Exception as exc:
        if args.self_test:
            write_json(args.self_test / "self-test.json", {"passed": False, "error": str(exc)})
        else:
            QMessageBox.critical(None, "无法启动小红书助手", str(exc))
        return 1
    finally:
        if runtime is not None:
            runtime.close()
