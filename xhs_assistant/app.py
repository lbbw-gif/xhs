from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QFrame, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget, QSizePolicy)

from . import __version__
from .storage import Runtime, data_root, write_json

_fonts_ready=False


def prepare_fonts():
    global _fonts_ready
    if _fonts_ready:return
    from PySide6.QtGui import QFontDatabase
    for name in ('msyh.ttc','msyhbd.ttc'):
        path=Path('C:/Windows/Fonts')/name
        if path.is_file():QFontDatabase.addApplicationFont(str(path))
    _fonts_ready=True


class MainWindow(QMainWindow):
    def __init__(self, runtime):
        super().__init__()
        prepare_fonts()
        from .library_ui import LibraryWidget
        from . import manual_notes
        self.setWindowTitle(f"小红书助手{' · 手动笔记版（不挂商品）' if manual_notes.ENABLED else ''} {__version__}")
        self.resize(1440, 900)
        self.setMinimumSize(1180, 800)
        self.library = LibraryWidget(runtime)
        self.setCentralWidget(self.library)
        from .navigation_ui import STYLE
        self.setStyleSheet(STYLE)
        for button in self.findChildren(QPushButton):
            button.setSizePolicy(QSizePolicy.Expanding if button.objectName()=='flowStep' else QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.last_health = runtime.db.health().result()

    def closeEvent(self, event):
        flow=self.library.production.content_flow
        if self.library.production.browser.running:
            self.library.status.setText('浏览器正在操作，请先停止并等待结束后关闭。')
            event.ignore(); return
        if hasattr(self.library, 'qianfan_ads') and self.library.qianfan_ads.running:
            self.library.status.setText('千帆推广计划正在搭建，请先点击停止后再关闭。')
            event.ignore(); return
        if hasattr(self.library, 'peer_collection') and self.library.peer_collection.running:
            self.library.status.setText('批量采集正在进行，请先点击停止后再关闭。')
            event.ignore(); return
        if self.library.production.processing.running:
            self.library.status.setText('图片正在处理，请等待本批完成后关闭。')
            event.ignore(); return
        queue = flow.local_queue
        if not queue.suspend_dispatch():
            message = '本地后处理正在进行，请先点击暂停并等待当前项完成后关闭'
            self.library.status.setText(message)
            flow.message.setText(message)
            event.ignore(); return
        try:
            if not self.library.production.copy.can_leave():
                self.library.status.setText('暂未关闭：请处理制作页的保存提示，或等待当前 AI 请求结束。')
                event.ignore(); return
            if self.library.future is not None:
                QMessageBox.information(self, "正在处理", "请等当前导入、保存或备份完成后再关闭。")
                event.ignore(); return
            if not self.library.plan_workspace.can_leave():
                event.ignore(); return
            self.library.production.pipeline_refresh_timer.stop()
            queue.shutdown()
            flow.panel.shutdown()
            event.accept()
        finally:
            if not queue.closing:
                queue.restore_dispatch()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="小红书助手 资料库")
    parser.add_argument("--data-dir", type=Path, help="指定独立数据目录（本次不读取或修改目录记忆）；默认使用上次选择")
    parser.add_argument("--self-test", type=Path, help="仅在全新目录内执行隔离启动检查")
    parser.add_argument("--self-test-live", action="store_true", help="在隔离自检中实际生成安卓实况")
    parser.add_argument("--initial-data-dir", type=Path, help="源码快捷方式首次使用的资料目录")
    args = parser.parse_args(argv)
    if args.self_test_live and not args.self_test:
        parser.error("--self-test-live 需要 --self-test 指定全新目录")
    if args.self_test:
        import os
        os.environ['XHS_OFFLINE_SERVICES'] = '1'
    if args.self_test and args.data_dir:
        parser.error("--self-test 不可与 --data-dir 同时使用")
    if args.self_test and args.self_test.exists():
        parser.error("自检目录必须尚不存在，避免使用已有用户数据")
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("小红书助手")
    runtime = None
    window = None
    try:
        from .storage import program_dir
        from .startup import select_data_directory
        root, settings_path = select_data_directory(
            program_dir(), frozen=getattr(sys, 'frozen', False),
            explicit=args.data_dir, self_test=args.self_test, initial=args.initial_data_dir)
        runtime = Runtime(root, settings_path=settings_path)
        from . import manual_notes
        if manual_notes.ENABLED:
            from .library import Library
            service=Library(runtime)
            if not service.query('SELECT id FROM tracks'):
                service.save_track('手动笔记')
        window = MainWindow(runtime)
        window.showMaximized()
        if args.self_test:
            from .ai_client import DEFAULT_CONFIG
            from .ai_worker import ProcessChatClient
            ai_worker_error = ''
            try:
                ai_worker_ready = ProcessChatClient({**DEFAULT_CONFIG, 'api_key': 'synthetic-self-test', 'timeout': 10}).probe() == 'ready'
            except Exception as exc:
                ai_worker_ready = False
                ai_worker_error = str(exc)
            from .media_network import run_network
            media_worker_error = ''
            try:
                media_worker_ready = run_network('probe',{},10) == 'ready'
            except Exception as exc:
                media_worker_ready = False
                media_worker_error = str(exc)
            from .caopanshou_core import BLOCKED_REASON
            from .caopanshou_core.entry import execute
            core_contract_ready = callable(execute)
            elapsed = {"ticks": 0}
            def finish_test():
                elapsed["ticks"] += 1
                if (window.last_health is None or window.library.future is not None) and elapsed["ticks"] < 50:
                    QTimer.singleShot(100, finish_test)
                    return
                health = window.last_health or {}
                screenshot_ok = window.grab().save(str(args.self_test / "window.png"))
                passed = health.get("integrity") == "ok" and screenshot_ok and window.isMaximized() and core_contract_ready and ai_worker_ready and media_worker_ready
                live_check = {}
                if args.self_test_live:
                    try:
                        from .android_live_self_test import run
                        live_check = run(window.library.service)
                    except Exception as exc:
                        live_check = {"error": str(exc)}
                        passed = False
                write_json(args.self_test / "self-test.json", {
                    "passed": passed, "version": __version__, "health": health,
                    "edition": "manual-notes" if manual_notes.ENABLED else "standard",
                    "data_dir": str(root), "screenshot_saved": screenshot_ok,
                    "maximized": window.isMaximized(),
                    "core_contract_ready": core_contract_ready,
                    "ai_worker_ready": ai_worker_ready,
                    "ai_worker_error": ai_worker_error,
                    "media_worker_ready": media_worker_ready,
                    "media_worker_error": media_worker_error,
                    "browser_driver_ready": core_contract_ready,
                    "publication_ready": core_contract_ready,
                    "publication_blocked_reason": BLOCKED_REASON,
                    "clipboard_input_ready": False,
                    "input_mode": "caopanshou",
                    "android_live": live_check,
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
