from concurrent.futures import Future
from datetime import datetime
import os
from types import SimpleNamespace

from openpyxl import load_workbook
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QWidget

from xhs_assistant.qianfan_ui import QianfanWidget


def test_export_button_writes_current_query_results_as_excel(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    note_id = '000123456789012345678901'
    product_id = '123456789012345678901234'
    rows = [
        dict(title='=1+1', id=note_id, account_name='账号甲', products=product_id,
             published_at='2026-11-25T01:02:03+00:00', draft_id='00001'),
        dict(title='另一篇', id='ignored', account_name='账号乙', products='other',
             published_at='2026-11-24T01:02:03+08:00', draft_id=None),
    ]
    missing = Future()
    missing.set_result([])
    host.service = SimpleNamespace(db=SimpleNamespace(submit=lambda _: missing), query=lambda _: rows)
    widget = QianfanWidget(host)
    widget.timer.stop()
    widget.search.setText('账号甲')
    widget.refresh()

    target = tmp_path / '商品笔记.xlsx'

    def accept(dialog):
        assert dialog.defaultSuffix() == 'xlsx'
        return QFileDialog.Accepted

    monkeypatch.setattr(QFileDialog, 'exec', accept)
    monkeypatch.setattr(QFileDialog, 'selectedFiles', lambda _: [str(target)])
    button = next(button for button in widget.findChildren(QPushButton) if button.text() == '导出 Excel')
    button.click()

    workbook = load_workbook(target)
    try:
        sheet = workbook['商品笔记']
        assert list(sheet.values) == [
            ('标题', '笔记 ID', '发布账号', '关联商品 ID', '发布时间', '本地成稿'),
            ('=1+1', note_id, '账号甲', product_id, datetime(2026, 11, 25, 9, 2, 3), '00001'),
        ]
        assert all(sheet[cell].data_type == 's' for cell in ('A2', 'B2', 'D2', 'F2'))
        assert sheet.freeze_panes == 'A2'
        assert sheet.auto_filter.ref == 'A1:F2'
    finally:
        workbook.close()

    before = target.read_bytes()
    monkeypatch.setattr(QFileDialog, 'exec', lambda _: QFileDialog.Rejected)
    button.click()
    assert target.read_bytes() == before

    blocked = tmp_path / '占用.xlsx'
    blocked.mkdir()
    monkeypatch.setattr(QFileDialog, 'exec', accept)
    monkeypatch.setattr(QFileDialog, 'selectedFiles', lambda _: [str(blocked)])
    button.click()
    assert widget.status.text().startswith('导出失败')
    assert blocked.is_dir()
    assert widget.table.rowCount() == 1

    widget.search.setText('无匹配')
    widget.refresh()

    def unexpected_dialog(_):
        raise AssertionError('空列表不应打开保存窗口')

    monkeypatch.setattr(QFileDialog, 'exec', unexpected_dialog)
    button.click()
    assert '没有可导出' in widget.status.text()
    host.close()
    app.processEvents()
