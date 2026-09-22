"""Capture the integrated workbench using an isolated restored sample backup."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from xhs_assistant.app import MainWindow
from xhs_assistant.copy_ui import SettingsDialog
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime, write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backup', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists(): parser.error('输出目录必须不存在')
    Library.restore(args.backup, args.output/'data')
    app = QApplication.instance() or QApplication([])
    window = MainWindow(Runtime(args.output/'data')); host = window.library
    try:
        window.show()
        deadline = time.monotonic()+15
        while host.future is not None and time.monotonic() < deadline:
            app.processEvents(); time.sleep(.02)
        assert host.future is None
        ui = host.production; panel = ui.copy
        host.tabs.setCurrentWidget(ui); app.processEvents()
        assert panel.key == ui.detail['draft']['id']
        assert ui.tasks.count() >= 2
        sizes = []
        for width, height in ((1180, 800), (940, 650)):
            window.resize(width, height); app.processEvents()
            assert window.grab().save(str(args.output/f'workbench-{width}.png'))
            for widget in (ui.tasks, panel.generate_button, panel.adopt_button, panel.save_status):
                assert widget.isVisible()
                assert window.rect().contains(widget.mapTo(window, widget.rect().bottomRight()))
            rectangles = [editor.geometry() for editor in panel.editors.values()]
            assert not rectangles[0].intersects(rectangles[1]) and not rectangles[1].intersects(rectangles[2])
            assert panel.editors['body'].height() >= 32
            sizes.append([window.width(), window.height()])
        window.resize(1180, 800)
        for f, check in panel.fields.items(): check.setChecked(f == 'title')
        panel.random_reference(); app.processEvents()
        assert panel.random_candidate
        assert window.grab().save(str(args.output/'random-preview.png'))
        window.resize(940, 650); app.processEvents()
        assert window.grab().save(str(args.output/'random-minimum.png'))
        window.resize(1180, 800)
        panel.hide_candidate(); app.processEvents()
        assert window.grab().save(str(args.output/'editing.png'))
        dialog = SettingsDialog(window, panel.store, panel.preferences); dialog.show(); app.processEvents()
        assert dialog.grab().save(str(args.output/'settings-expanded.png'))
        dialog.toggle_connection(); app.processEvents()
        assert dialog.grab().save(str(args.output/'settings-collapsed.png')); dialog.reject()
        write_json(args.output/'report.json', {'passed': True, 'window_sizes': sizes, 'real_api_requests': 0})
        print(json.dumps({'passed': True, 'window_sizes': sizes}))
    finally:
        window.close(); host.close_service()


if __name__ == '__main__': main()
