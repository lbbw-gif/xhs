"""Native Windows layout audit for the standalone demo; no production data."""
import argparse
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QFrame, QPushButton, QListWidget

from gui_redesign import Prototype, NAV


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=Path('artifacts/gui-prototype/layout-04'))
    args = parser.parse_args(); args.out.mkdir(parents=True, exist_ok=True)
    app = QApplication([]); app.setStyle('Fusion')
    w = Prototype(); w.showMaximized(); w.load_task(); QTest.qWait(150)
    results = []; errors = []

    def check(value, name):
        results.append(name)
        if not value: errors.append(name)

    def geometry_audit(name):
        area = w.stack.currentWidget()
        check(area.horizontalScrollBar().maximum() == 0, name+'：页面无横向溢出')
        for c in area.findChildren(QFrame):
            if c.objectName() != 'card' or not c.isVisible(): continue
            children = [x for x in c.findChildren(QWidget, options=Qt.FindDirectChildrenOnly) if x.isVisible()]
            check(all(c.contentsRect().contains(x.geometry()) for x in children), name+'：卡片包含全部直接子控件')
            check(all(not a.geometry().intersects(b.geometry()) for i, a in enumerate(children) for b in children[i+1:]), name+'：卡片内控件无重叠')
        buttons = [b for b in area.findChildren(QPushButton) if b.isVisible()]
        check(all(b.width() <= b.sizeHint().width()+2 for b in buttons), name+'：普通按钮按内容宽度显示')
        for view in area.findChildren(QListWidget):
            if view.isVisible():
                check(view.contentsRect().contains(view.viewport().geometry()), name+'：列表视口在边框以内')

    check(w.isMaximized(), '启动即最大化')
    screen = app.primaryScreen().availableGeometry().getRect()
    for mode in ('maximized', '1180'):
        if mode == '1180':
            w.showNormal(); w.resize(1180, 800); QTest.qWait(60)
        for group, pages in NAV.items():
            for name in pages:
                w.navigate(group, name); app.processEvents()
                area = w.pages[name]; area.verticalScrollBar().setValue(0)
                for view in area.findChildren(QListWidget):
                    if not view.isVisible(): continue
                    view.setFocus(); app.processEvents(); rect = view.viewport().geometry()
                    if view.count():
                        view.setCurrentRow(min(1, view.count()-1)); QTest.keyClick(view, Qt.Key_Down)
                    if view is w.task_list and view.count(): QTest.keyClick(view, Qt.Key_Space)
                    app.processEvents()
                    check(view.viewport().geometry() == rect, mode+'/'+name+'：选中与勾选不改变视口边界')
                geometry_audit(mode+'/'+name)
                index = list(w.pages).index(name)
                check(w.grab().save(str(args.out/f'{mode}-{index:02}.png')), mode+'/'+name+'：页面截图')
                area.verticalScrollBar().setValue(area.verticalScrollBar().maximum()); app.processEvents()
                geometry_audit(mode+'/'+name+'/bottom')
                if name == '任务编排':
                    check(w.grab().save(str(args.out/f'{mode}-editor-bottom.png')), mode+'：任务页底部截图')
                if name == 'AI 与图片处理配置':
                    w.advanced_button.click(); app.processEvents(); geometry_audit(mode+'/'+name+'/expanded')
                    check(w.grab().save(str(args.out/f'{mode}-settings-expanded.png')), mode+'：展开配置截图')
                    w.advanced_button.click()
        w.navigate('内容制作', '任务编排'); w.pages['任务编排'].verticalScrollBar().setValue(0)
        w.check_tasks(True); w.batch_start.click(); w.timer.stop(); app.processEvents()
        geometry_audit(mode+'/batch-running')
        check(w.grab().save(str(args.out/f'{mode}-batch-running.png')), mode+'：处理状态截图')
        w.stop_fill(); app.processEvents(); geometry_audit(mode+'/batch-stopping'); w.tick()
        w.task_list.setFocus(); w.task_list.setCurrentRow(0); app.processEvents()
    report = {'passed': not errors, 'screen_available': screen, 'checks': len(results), 'failures': errors,
              'boundary': '本机 Qt Windows 原生渲染，覆盖最大化及1180窗口；不证明所有显示器或正式业务。'}
    (args.out/'layout-checks.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True)); w.close()
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
