"""Capture synthetic AI progress/failure/settings only, with networking denied."""
import argparse
import json
import os
from pathlib import Path
import socket
import sys
import time
from threading import Event

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'tests')]

from PySide6.QtGui import QFont, QFontDatabase
from test_copy_ui import build_embedded, wait_ai
from test_production_ui import APP
from xhs_assistant import ai_worker
from xhs_assistant.ai_client import DEFAULT_CONFIG
from xhs_assistant.ai_settings import AISettings
from xhs_assistant.copy_ui import SettingsDialog


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    def denied(*args, **kwargs):
        raise AssertionError('Synthetic UI capture cannot connect to networking')
    socket.socket.connect = socket.socket.connect_ex = socket.socket.sendto = denied
    socket.getaddrinfo = denied
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    APP.setFont(QFont('Microsoft YaHei', 10))
    window, host, ui, track, other, product, keys = build_embedded(output)
    panel = ui.copy
    release = Event()
    class Client:
        def __init__(self, *args, **kwargs): pass
        def rewrite(self, field, *args):
            assert release.wait(30)
            return {'title': '简约耳饰的日常搭配', 'body': '保留真实商品特征的改写候选。', 'topics': '#耳饰搭配'}[field]
    original = ai_worker.ProcessChatClient
    ai_worker.ProcessChatClient = Client
    paths = []
    try:
        AISettings(host.runtime.root).save({**DEFAULT_CONFIG, 'api_key': 'synthetic-only'})
        host.navigate('任务编排'); ui.content_flow.switch(0)
        panel.generate()
        for width, height in ((1920, 1080), (1180, 860)):
            window.showNormal(); window.resize(width, height)
            end = time.monotonic()+.6
            while time.monotonic() < end:
                APP.processEvents(); time.sleep(.01)
            assert panel.ai_status.isVisible()
            assert '当前字段' in panel.ai_status.text()
            assert window.rect().contains(panel.ai_status.mapTo(window, panel.ai_status.rect().bottomRight()))
            path = output/f'running-{width}.png'
            assert window.grab().save(str(path)); paths.append(str(path))
        release.set(); wait_ai(panel)
        def initialization_failure(*args, **kwargs): raise OSError('synthetic initialization failure')
        ai_worker.ProcessChatClient = initialization_failure
        panel.generate(); wait_ai(panel)
        for width, height in ((1920, 1080), (1180, 860)):
            window.resize(width, height)
            for _ in range(4): APP.processEvents()
            assert '初始化失败' in panel.ai_status.text()
            assert panel.generate_button.isEnabled()
            path = output/f'failed-{width}.png'
            assert window.grab().save(str(path)); paths.append(str(path))
        dialog = SettingsDialog(window, panel.store, panel.preferences)
        dialog.toggle_connection(); dialog.show(); APP.processEvents()
        assert dialog.timeout.isVisible() and dialog.timeout.value() == 90
        path = output/'timeout-settings.png'
        assert dialog.grab().save(str(path)); paths.append(str(path))
        dialog.reject()
    finally:
        release.set(); wait_ai(panel)
        ai_worker.ProcessChatClient = original
        window.close(); host.close_service()
    report = dict(passed=True, scale=os.environ.get('QT_SCALE_FACTOR', '1'), screenshots=paths,
                  synthetic_only=True, network_denied=True)
    (output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__': main()
