import time
from pathlib import Path

from PySide6.QtWidgets import QApplication, QFileDialog
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.operation_log import OperationLog
from test_library_ui import settle

APP=QApplication.instance() or QApplication([])


def settle_log(log):
    end=time.monotonic()+5
    while log.future is not None and time.monotonic()<end:
        log.poll();APP.processEvents();time.sleep(.01)
    assert log.future is None


def test_log_view_filter_copy_export_and_directory_switch(tmp_path,monkeypatch):
    r=Runtime(tmp_path/'one');w=MainWindow(r);host=w.library;log=host.operation_log
    two=None
    try:
        assert sum(host.tabs.tabText(i)=='操作日志' for i in range(host.tabs.count()))==1
        settle(host);OperationLog(r.db).record('图片处理','failed','图片不存在','task-a','错误').result()
        OperationLog(r.db).record('AI 文案','succeeded','已生成','task-b').result()
        w.resize(940,760);w.show();host.tabs.setCurrentWidget(log);APP.processEvents();settle_log(log)
        log.task.setText('task-a');log.changed();settle_log(log)
        assert len(log.rows)==1 and log.table.item(0,4).text()=='未完成'
        log.table.selectRow(0);log.copy_selected()
        assert 'task-a' in APP.clipboard().text() and '图片不存在' in log.detail.toPlainText()
        target=tmp_path/'export.txt';monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *a: (str(target),''))
        log.export();assert 'task-b' not in target.read_text(encoding='utf-8')
        # An in-flight response for the previous directory cannot populate the new view.
        log.refresh();two=Runtime(tmp_path/'two');host.runtime=two
        settle_log(log);log.refresh();settle_log(log)
        assert all(row['task_id']!='task-a' for row in log.rows)
        assert log.task.text()==''
    finally:
        host.runtime=r;w.close();host.close_service()
        if two:two.close()
