"""Render and exercise the offline layout using isolated copied assets, without AI."""
import argparse
import json
import os
from pathlib import Path
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from layout import Layout


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = args.output.resolve()
    app = QApplication([])
    for name in ('msyh.ttc', 'msyhbd.ttc'):
        QFontDatabase.addApplicationFont(str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / name))
    app.setFont(QFont('Microsoft YaHei', 10))
    w = Layout(root, duration=150)
    w.show()
    app.processEvents()
    if w.note['phase'] != 'idle':
        raise ValueError('只使用全新的预览目录，不覆盖既有演示进度。')
    checks = []

    def snap(name):
        app.processEvents()
        QTest.qWait(70)
        w.grab().save(str(root / (name + '.png')))
        position = w.primary.mapTo(w, QPoint(0, 0))
        assert w.rect().contains(position)
        assert w.rect().contains(position + QPoint(w.primary.width()-1, w.primary.height()-1))
        checks.append(dict(screenshot=name, size=[w.width(), w.height()], primary_visible=True,
                           phase=w.note['phase'], scale=w.devicePixelRatioF()))

    def wait():
        deadline = time.monotonic() + 5
        while w.active and time.monotonic() < deadline:
            app.processEvents()
            QTest.qWait(15)
        assert w.active is None

    snap('01-start-1480')
    QTest.mouseClick(w.primary, Qt.LeftButton)
    wait()
    snap('02-copy-compare-1480')
    w.resize(1180, 800)
    snap('03-copy-compare-1180')
    assert w.copy_card.isVisible() and w.image_card.isVisible()
    assert not w.sidebar.isVisible()
    assert w.copy_card.width() > w.image_card.width() * 1.5
    assert abs(w.current_editors['body'].mapTo(w, QPoint()).y()-w.candidate_editors['body'].mapTo(w, QPoint()).y()) <= 1
    w.resize(1480, 980)
    w.sidebar.show()
    w.task_toggle.setText('收起任务')
    QTest.mouseClick(w.primary, Qt.LeftButton)
    wait()
    snap('04-image-compare-1480')
    QTest.mousePress(w.comparison_photo, Qt.LeftButton)
    assert w.comparison_photo.comparing
    snap('04b-image-hold-original')
    QTest.mouseRelease(w.comparison_photo, Qt.LeftButton)
    assert not w.comparison_photo.comparing
    QTest.mouseClick(w.primary, Qt.LeftButton)
    snap('05-clean')
    QTest.mouseClick(w.primary, Qt.LeftButton)
    wait()
    QTest.mouseClick(w.primary, Qt.LeftButton)
    snap('06-review')
    QTest.mouseClick(w.primary, Qt.LeftButton)
    assert w.note['queued']
    w.close()
    (root / 'layout-verification.json').write_text(json.dumps(dict(passed=True, ai_requests=0,
         backend='Qt timers and fixed existing samples', checks=checks), ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(passed=True, ai_requests=0, screenshots=len(checks), scale=w.devicePixelRatioF()), ensure_ascii=False))


if __name__ == '__main__':
    main()
