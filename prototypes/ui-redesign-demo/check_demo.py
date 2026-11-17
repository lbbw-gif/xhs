"""原生 Qt 界面 Demo 验收与截图。

运行：
  .venv\\Scripts\\python.exe prototypes/ui-redesign-native/check_demo.py
或：
  .venv\\Scripts\\python.exe prototypes/ui-redesign-native/check_demo.py --no-scale

输出：
  artifacts/ui-redesign-demo/screenshots/*.png
  artifacts/ui-redesign-demo/verification.json
  artifacts/ui-redesign-demo/verification.txt
  artifacts/ui-redesign-demo/mock-state.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'windows')

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QFont, QFontDatabase, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from demo import DemoWindow, initial_state  # noqa: E402

PROJECT = HERE.parents[1]
ARTIFACT = PROJECT / 'artifacts' / 'ui-redesign-demo'
SHOTS = ARTIFACT / 'screenshots'
CHECK_DATA = ARTIFACT / 'check-state'
CHECK_DATA_125 = ARTIFACT / 'check-state-125'


def setup_fonts(app: QApplication) -> None:
    folder = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    for name in ('msyh.ttc', 'msyhbd.ttc'):
        path = folder / name
        if path.exists():
            QFontDatabase.addApplicationFont(str(path))
    app.setFont(QFont('Microsoft YaHei UI', 10))


def remove_data(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)


def run_scale_child() -> int:
    app = QApplication([])
    app.setStyle('Fusion')
    setup_fonts(app)
    remove_data(CHECK_DATA_125)
    window = DemoWindow(CHECK_DATA_125, fast=True)
    window.resize(1180, 800)
    window.show()
    app.processEvents()
    QTest.qWait(250)
    window.select_task('t2')
    app.processEvents()
    QTest.qWait(150)
    path = SHOTS / '19-small-1180x800-at-125.png'
    SHOTS.mkdir(parents=True, exist_ok=True)
    pixmap = window.grab()
    pixmap.save(str(path))
    point = window.primary_btn.mapTo(window, QPoint(0, 0))
    film_point = window.film.mapTo(window, QPoint(0, 0))
    dock_point = window.dock.mapTo(window, QPoint(0, 0))
    checks = [
        {
            'name': '125% 缩放：1.25 设备像素比',
            'pass': window.devicePixelRatioF() >= 1.24,
            'detail': f'{window.devicePixelRatioF():.2f}',
        },
        {
            'name': '125% 缩放：主操作在窗口内',
            'pass': window.rect().contains(point) and window.rect().contains(point + QPoint(window.primary_btn.width() - 1, window.primary_btn.height() - 1)),
            'detail': f'{point.x()},{point.y()} {window.primary_btn.width()}x{window.primary_btn.height()}',
        },
        {
            'name': '125% 缩放：窄窗自动收起任务栏',
            'pass': not window.rail.isVisible() and window.rail_toggle.isVisible(),
            'detail': 'rail hidden' if not window.rail.isVisible() else 'rail visible',
        },
        {
            'name': '125% 缩放：缩略图不被底栏遮挡',
            'pass': film_point.y() + window.film.height() <= dock_point.y() + 1,
            'detail': f'film bottom={film_point.y() + window.film.height()} dock top={dock_point.y()}',
        },
    ]
    result = {
        'ok': all(item['pass'] for item in checks),
        'checks': checks,
        'screenshot': {
            'file': path.name,
            'caption': '1180×800、Windows 125% 缩放等效视口',
            'logical_size': [window.width(), window.height()],
            'pixel_size': [pixmap.width(), pixmap.height()],
            'dpr': window.devicePixelRatioF(),
        },
    }
    (ARTIFACT / 'scale-check.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    window.close()
    app.processEvents()
    return 0


def main() -> int:
    ARTIFACT.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    for old in SHOTS.glob('*.png'):
        old.unlink()
    remove_data(CHECK_DATA)

    app = QApplication([])
    app.setStyle('Fusion')
    setup_fonts(app)
    window = DemoWindow(CHECK_DATA, fast=True)
    window.resize(1440, 900)
    window.show()
    app.processEvents()
    QTest.qWait(220)

    checks: list[dict] = []
    screenshots: list[dict] = []
    errors: list[str] = []

    def check(name: str, condition: bool, detail: str = '') -> None:
        checks.append({'name': name, 'pass': bool(condition), 'detail': detail})

    def snap(name: str, caption: str) -> None:
        app.processEvents()
        QTest.qWait(100)
        pixmap = window.grab()
        path = SHOTS / name
        pixmap.save(str(path))
        screenshots.append({
            'file': name,
            'caption': caption,
            'logical_size': [window.width(), window.height()],
            'pixel_size': [pixmap.width(), pixmap.height()],
            'dpr': window.devicePixelRatioF(),
        })

    def wait_run(timeout: float = 6.0) -> None:
        deadline = time.monotonic() + timeout
        while window.running and time.monotonic() < deadline:
            app.processEvents()
            QTest.qWait(25)
        app.processEvents()
        if window.running:
            raise RuntimeError('等待模拟生成超时')

    def contains_primary() -> bool:
        point = window.primary_btn.mapTo(window, QPoint(0, 0))
        return (window.rect().contains(point)
                and window.rect().contains(point + QPoint(window.primary_btn.width() - 1, window.primary_btn.height() - 1)))

    try:
        mock_state = initial_state()
        (ARTIFACT / 'mock-state.json').write_text(
            json.dumps(mock_state, ensure_ascii=False, indent=2), encoding='utf-8'
        )

        check('窗口白底', window.palette().color(QPalette.Window).name() == '#ffffff',
              window.palette().color(QPalette.Window).name())
        check('初始主操作可见', window.primary_btn.text().startswith('生成文案候选'), window.primary_btn.text())
        check('主操作有下一步箭头', '→' in window.primary_btn.text(), window.primary_btn.text())
        check('初始有 5 个模拟任务', window.task_list.count() == 5, str(window.task_list.count()))
        check('图片页没有任何逐张核对控件',
              len(window.image_page.findChildren(QCheckBox)) == 0,
              str(len(window.image_page.findChildren(QCheckBox))))
        check('主操作在窗口内', contains_primary())
        snap('01-initial-1440x900.png', '初次进入：白底、任务栏与单一主操作')

        # 文案候选
        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        wait_run()
        check('生成文案候选', len(window.task['copy']['versions']) == 1,
              str(len(window.task['copy']['versions'])))
        check('候选返回后进入待确认', window.primary_btn.text().startswith('确认文案并生成图片'), window.primary_btn.text())
        check('首次候选不显示审核失效', not window.task['copy'].get('invalidated'))
        snap('02-copy-candidate-1440x900.png', '文案候选返回：待检查、可修改')

        # 修改区展开与重写
        QTest.mouseClick(window.feedback_btn, Qt.LeftButton)
        app.processEvents()
        QTest.qWait(120)
        check('修改区可展开', window.feedback_panel.isVisible())
        snap('03-copy-feedback-1440x900.png', '修改区展开：意见、范围与重写')
        window.feedback_edit.setPlainText('开头更口语一点，保留云的意象')
        app.processEvents()
        QTest.mouseClick(window.rewrite_btn, Qt.LeftButton)
        wait_run()
        check('按意见重写生成新候选', len(window.task['copy']['versions']) == 2,
              str(len(window.task['copy']['versions'])))
        check('重写完成自动收起修改区', not window.feedback_panel.isVisible())
        check('重写返回后仍未审核', not window.task['copy'].get('reviewed'))
        snap('04-copy-rewrite-result-1440x900.png', '重写完成：新候选返回，修改区收起')

        # 部分出图与整组意见
        window.select_task('t2')
        app.processEvents()
        QTest.qWait(180)
        check('部分出图场景状态正确',
              [i['status'] for i in window.task['images']] == ['done', 'missing', 'missing'],
              str([i['status'] for i in window.task['images']]))
        check('部分出图仍能填写意见', window.image_feedback.isEnabled())
        check('图片工具是明确次级操作', window.image_tools_btn.objectName() == 'action')
        seen_anchors = {}
        original_popup = window.popup_menu

        def record_popup(menu, anchor=None):
            seen_anchors[anchor.text() if anchor is not None else 'None'] = True

        window.popup_menu = record_popup
        window.show_image_tools(window.image_tools_btn)
        check('图片工具菜单锚定按钮', seen_anchors.get('图片工具 ▾') is True)
        window.show_copy_menu(window.copy_more_btn)
        check('文案更多菜单锚定按钮', seen_anchors.get('更多') is True)
        window.popup_menu = original_popup
        snap('05-partial-images-1440x900.png', '1/3 已出图：其余图片可选、可写意见')
        window.image_feedback.setPlainText('第 2 张：耳垂位置略高，保留发丝')
        app.processEvents()
        window.change_image(2)
        app.processEvents()
        window.image_feedback.setPlainText('第 3 张：背景更干净，保留珍珠光泽')
        app.processEvents()
        window.change_image(1)
        app.processEvents()
        check('切换图片后意见独立保留',
              window.image_feedback.toPlainText() == '第 2 张：耳垂位置略高，保留发丝',
              window.image_feedback.toPlainText())

        # 停止
        window.select_task('t1')
        app.processEvents()
        QTest.qWait(150)
        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        QTest.qWait(80)
        check('生成中可停止', window.running is not None)
        QTest.mouseClick(window.stop_btn, Qt.LeftButton)
        app.processEvents()
        check('停止后不自动重试', window.running is None and all(i['status'] != 'done' for i in window.task['images']))
        check('停止后保留继续入口', '继续生成' in window.primary_btn.text(), window.primary_btn.text())
        snap('06-stopped-1440x900.png', '停止生成：已完成保留，可继续')

        # 中断与恢复
        window.select_task('t3')
        app.processEvents()
        QTest.qWait(180)
        check('中断原因可见', window.error_frame.isVisible())
        check('只有一个恢复入口', window.recover_btn.isVisible())
        snap('07-generation-failure-1440x900.png', '生成中断：原因与恢复入口就地展示')
        QTest.mouseClick(window.recover_btn, Qt.LeftButton)
        app.processEvents()
        QTest.qWait(180)
        check('恢复已有图片成功', [i['status'] for i in window.task['images']] == ['done', 'done', 'missing'],
              str([i['status'] for i in window.task['images']]))
        check('恢复后错误消失', not window.error_frame.isVisible())
        snap('08-recovered-1440x900.png', '恢复已有图片：不重新生成，继续缺图')

        # 改文案、整组确认、去暗水印、成片预览
        window.select_task('t4')
        app.processEvents()
        window.set_view('copy')
        app.processEvents()
        window.title_edit.setText('月光停在耳畔')
        app.processEvents()
        QTest.qWait(480)
        check('改文案后文案审核失效', window.task['copy'].get('reviewed') is None)
        check('改文案后图片整组审核失效', window.task.get('image_reviewed') is None)
        check('改文案后没有逐张核对控件',
              len(window.image_page.findChildren(QCheckBox)) == 0)
        snap('09-review-invalidated-1440x900.png', '修改文案：文案与图片审核同时失效')

        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        app.processEvents()
        QTest.qWait(120)
        check('重新确认文案后出现整组确认', window.primary_btn.text().startswith('确认全部图片'), window.primary_btn.text())
        snap('10-group-review-ready-1440x900.png', '整组图片待一次确认（无逐张勾选）')

        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        app.processEvents()
        QTest.qWait(120)
        check('整组一次确认成功', window.task.get('image_reviewed') is not None)
        check('整组确认后进入去暗水印', window.primary_btn.text().startswith('进入去暗水印'), window.primary_btn.text())
        snap('11-group-confirmed-1440x900.png', '整组一次确认：双审核完成')

        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        app.processEvents()
        QTest.qWait(120)
        check('去暗水印页可达', window.module == 'clean' and window.stack.currentIndex() == 2)
        snap('12-clean-1440x900.png', '去暗水印：三张图片与组级处理')

        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        wait_run()
        check('去暗水印完成', window.task.get('clean_done') and all(i.get('clean') for i in window.task['images']))
        check('清理完成后可进入预览', window.primary_btn.text().startswith('进入成稿预览'), window.primary_btn.text())
        snap('13-clean-done-1440x900.png', '去暗水印完成：全部图片已清理')

        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        app.processEvents()
        QTest.qWait(150)
        check('成稿预览可达', window.module == 'preview' and window.stack.currentIndex() == 3)
        check('成稿预览展示标题', window.preview_title.text() == '月光停在耳畔', window.preview_title.text())
        thumb_count = sum(1 for i in range(window.preview_thumbs.count())
                          if window.preview_thumbs.itemAt(i).widget() is not None)
        check('成稿预览展示全部图片缩略图', thumb_count == 3, str(thumb_count))
        snap('14-preview-1440x900.png', '成稿预览：文案、封面与全部图片')

        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        app.processEvents()
        QTest.qWait(100)
        check('确认成稿加入清单（模拟）', window.task.get('queued') is True)
        check('加入清单不显示已发布', '已加入发布清单' in window.preview_status.text(), window.preview_status.text())
        snap('15-preview-queued-1440x900.png', '成稿已加入清单（模拟），不执行发布')

        # 重做失败保留旧成品
        window.select_task('t2')
        app.processEvents()
        window.change_image(0)
        app.processEvents()
        old_version = window.active_image()['version']
        QTest.mouseClick(window.redo_btn, Qt.LeftButton)
        app.processEvents()
        window.fail_next = True
        QTest.mouseClick(window.primary_btn, Qt.LeftButton)
        wait_run()
        image = window.active_image()
        check('重做失败保留旧成品', image['status'] == 'done' and image['version'] == old_version,
              f"{image['status']} v{image['version']}")
        check('重做失败有错误提示', window.error_frame.isVisible())
        snap('16-redo-failure-1440x900.png', '重做失败：旧成品与版本保留')

        # 小窗口
        window.resize(1180, 760)
        app.processEvents()
        QTest.qWait(180)
        check('小窗口任务栏收起', not window.rail.isVisible())
        check('小窗口主操作可见', contains_primary())
        film_point = window.film.mapTo(window, QPoint(0, 0))
        dock_point = window.dock.mapTo(window, QPoint(0, 0))
        check('小窗口缩略图不被底栏遮挡',
              film_point.y() + window.film.height() <= dock_point.y() + 1,
              f'film bottom={film_point.y() + window.film.height()} dock top={dock_point.y()}')
        snap('17-small-1180x760.png', '小窗口：1180×760，主操作与内容可达')

        # 大窗口
        window.resize(1920, 1080)
        app.processEvents()
        QTest.qWait(180)
        check('大窗口无控件越界', contains_primary())
        snap('18-large-1920x1080.png', '大窗口：1920×1080')

        # 持久化：保存并读取
        window.select_task('t1')
        app.processEvents()
        window.title_edit.setText('持久化测试标题')
        app.processEvents()
        window.save_state()
        saved = json.loads(window.state_path.read_text(encoding='utf-8'))
        task = next(t for t in saved['tasks'] if t['id'] == 't1')
        check('模拟编辑写入状态文件', task['copy']['draft']['title'] == '持久化测试标题',
              task['copy']['draft']['title'])
    except Exception as error:
        errors.append(f'{type(error).__name__}: {error}')
    finally:
        try:
            window.close()
        except Exception:
            pass
        app.processEvents()

    # 125% 子进程
    scale_check = None
    if '--no-scale' not in sys.argv:
        env = os.environ.copy()
        env['QT_SCALE_FACTOR'] = '1.25'
        env['QT_QPA_PLATFORM'] = 'windows'
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), '--scale-child'],
            cwd=str(HERE), env=env, capture_output=True, text=True, timeout=90,
        )
        if proc.returncode != 0:
            errors.append((proc.stderr or proc.stdout or '125% 检查进程失败').strip()[-1200:])
        scale_file = ARTIFACT / 'scale-check.json'
        if scale_file.exists():
            scale_check = json.loads(scale_file.read_text(encoding='utf-8'))
            checks.extend(scale_check.get('checks', []))
            if scale_check.get('screenshot'):
                screenshots.append(scale_check['screenshot'])

    ok = all(item['pass'] for item in checks) and not errors
    report = {
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'demo': '小红书助手 · 原生 Qt 界面 Demo',
        'version': 2,
        'ok': ok,
        'checks': checks,
        'screenshots': screenshots,
        'errors': errors,
        'scope': {
            'ai_requests': 0,
            'image_engine_requests': 0,
            'database_requests': 0,
            'browser_requests': 0,
        },
    }
    (ARTIFACT / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = [
        '小红书助手 · 原生 Qt 界面 Demo 验收',
        f"生成时间：{report['generated_at']}",
        f"结果：{'PASS' if ok else 'FAIL'}",
        f"检查项：{sum(1 for item in checks if item['pass'])} / {len(checks)} 通过",
        '',
    ]
    for item in checks:
        lines.append(f"[{'PASS' if item['pass'] else 'FAIL'}] {item['name']}" + (f"：{item['detail']}" if item['detail'] else ''))
    if errors:
        lines += ['', '错误：', *errors]
    lines += ['', '截图：', *[f"- {item['file']}：{item['caption']}" for item in screenshots]]
    (ARTIFACT / 'verification.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    print(json.dumps({'passed': sum(1 for item in checks if item['pass']), 'total': len(checks), 'ok': ok,
                      'screenshots': len(screenshots), 'artifacts': str(ARTIFACT)}, ensure_ascii=False))
    if not ok:
        for item in checks:
            if not item['pass']:
                print('FAIL', item['name'], item['detail'])
        for error in errors:
            print('ERROR', error[:500])
        return 1
    return 0


if __name__ == '__main__':
    if '--scale-child' in sys.argv:
        raise SystemExit(run_scale_child())
    raise SystemExit(main())
