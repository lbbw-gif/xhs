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
    def __init__(self, runtime):
        super().__init__()
        from .library_ui import LibraryWidget
        self.setWindowTitle(f"小红书助手 · 图文编排版 {__version__}")
        self.resize(1180, 800)
        self.setMinimumSize(940, 760)
        self.library = LibraryWidget(runtime)
        self.setCentralWidget(self.library)
        self.setStyleSheet("""
            QMainWindow { background: #f6f7f9; }
            QWidget { font-family: 'Microsoft YaHei UI'; font-size: 14px; color: #253449; }
            QPushButton { padding: 8px 12px; border: 1px solid #cbd5e1; border-radius: 5px; background: white; }
            QPushButton:hover { background: #e8f0fa; }
            QPushButton:disabled { color: #94a3b8; }
            QLineEdit,QComboBox { padding: 6px; }
            QListWidget,QPlainTextEdit { background: white; border: 1px solid #dce2e9; }
            QTabBar::tab { padding: 12px 25px; }
            QTabBar::tab:selected { background: #dceafd; }
        """)
        self.last_health = runtime.db.health().result()

    def closeEvent(self, event):
        if self.library.production.browser.running:
            self.library.status.setText('浏览器正在操作，请先停止并等待结束后关闭。')
            event.ignore(); return
        if self.library.production.processing.running:
            self.library.status.setText('图片正在处理，请等待本批完成后关闭。')
            event.ignore(); return
        if not self.library.production.copy.can_leave():
            self.library.status.setText('暂未关闭：请处理制作页的保存提示，或等待当前 AI 请求结束。')
            event.ignore(); return
        if self.library.future is not None:
            QMessageBox.information(self, "正在处理", "请等当前导入、保存或备份完成后再关闭。")
            event.ignore()
        else:
            event.accept()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="小红书助手 资料库")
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
    window = None
    try:
        selected = args.data_dir
        if not args.self_test and selected is None:
            import json
            from .storage import program_dir
            settings = program_dir() / 'settings.json'
            if settings.exists(): selected = Path(json.loads(settings.read_text(encoding='utf-8'))['data_dir'])
        root = data_root(args.self_test / "data" if args.self_test else selected)
        runtime = Runtime(root)
        window = MainWindow(runtime)
        window.showMaximized()
        if args.self_test:
            # Exercise the bundled Playwright driver without opening a browser or
            # accessing any account, so a missing Node/driver cannot ship unnoticed.
            from playwright.sync_api import sync_playwright
            with sync_playwright() as driver:
                browser_driver_ready = driver.chromium.name == 'chromium'
            from .pinyin_input import dictionary
            pinyin_ready = dictionary().choose('lin', '林') == '林'
            dictionary().plan('耳饰👩🏻‍💻 (｡･ω･｡)ﾉ♡\n925银针')
            elapsed = {"ticks": 0}
            def finish_test():
                elapsed["ticks"] += 1
                if (window.last_health is None or window.library.future is not None) and elapsed["ticks"] < 50:
                    QTimer.singleShot(100, finish_test)
                    return
                health = window.last_health or {}
                screenshot_ok = window.grab().save(str(args.self_test / "window.png"))
                passed = health.get("integrity") == "ok" and screenshot_ok and window.isMaximized() and browser_driver_ready and pinyin_ready
                write_json(args.self_test / "self-test.json", {
                    "passed": passed, "version": __version__, "health": health,
                    "data_dir": str(root), "screenshot_saved": screenshot_ok,
                    "maximized": window.isMaximized(),
                    "browser_driver_ready": browser_driver_ready,
                    "pinyin_dictionary_ready": pinyin_ready,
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
        if window is not None:
            window.library.close_service()
        elif runtime is not None:
            runtime.close()
