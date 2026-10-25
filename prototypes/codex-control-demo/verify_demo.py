"""Explicit one-shot real test. UI buttons are clicked through Qt, not direct model tools."""
import argparse
import json
import os
from pathlib import Path
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from controller import read, sha, write
from demo import Demo, DEFAULT_FEEDBACK


def verify(package):
    root = Path(package).resolve()
    if (root / 'state.json').exists() and read(root / 'state.json')['rounds']:
        raise ValueError('已有请求记录，本验证不能重新运行。')
    with (root / 'live-verification-started.json').open('x', encoding='utf-8') as stream:
        json.dump(dict(started_epoch=time.time(), max_rounds=3, max_images=1), stream)
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    report = dict(passed=False, ui_driven=True, restarted_without_request=False)
    context = dict(window=Demo(root), step=0)
    context['window'].show()
    ticker = QTimer()
    ticker.setInterval(200)

    def finish(error=None):
        ticker.stop()
        window = context['window']
        state = window.controller.state
        report.update(state=state['status'], session_id=state['session_id'], rounds=state['rounds'],
                      image=state.get('image'), error=error)
        try:
            sample = read(root / 'sample.json')
            report['original_sources_unchanged'] = all(sha(i['source']) == i['sha256'] for i in sample['images'])
            report['isolated_inputs_unchanged'] = all(sha(root / i['path']) == i['sha256'] for i in sample['images'])
            actions = [json.loads(line) for line in (root / 'ui-actions.jsonl').read_text(encoding='utf-8').splitlines()]
            report['button_stages'] = [a['stage'] for a in actions]
            report['same_session_all_rounds'] = bool(state['session_id']) and all(r.get('session_id') == state['session_id'] for r in state['rounds'])
            report['feedback_applied'] = bool(state.get('candidate')) and state['candidate']['body'].rstrip().endswith('日常搭配参考。')
            report['text_rounds_image_disabled'] = all(not r['image_enabled'] for r in state['rounds'][:2])
            report['passed'] = (not error and state['status'] == 'complete' and len(state['rounds']) == 3
                                and report['same_session_all_rounds'] and report['feedback_applied']
                                and report['original_sources_unchanged'] and report['isolated_inputs_unchanged']
                                and report['button_stages'] == ['copy', 'rewrite', 'image']
                                and report['restarted_without_request'] and report['text_rounds_image_disabled'])
            window.grab().save(str(root / 'demo-final.png'))
        except Exception as failure:
            report.update(passed=False, error=str(failure))
        write(root / 'verification.json', report)
        window.close()
        print(json.dumps(report, ensure_ascii=False), flush=True)
        app.exit(0 if report['passed'] else 1)

    def drive():
        try:
            window = context['window']
            state = window.controller.state
            if state['status'] not in ('ready', 'running', 'copy_done', 'rewrite_done', 'complete'):
                finish(state.get('error', state['status']))
                return
            if context['step'] == 0:
                window.grab().save(str(root / 'demo-initial.png'))
                context['step'] = 1
                QTest.mouseClick(window.generate, Qt.LeftButton)
            elif context['step'] == 1 and state['status'] == 'copy_done':
                window.grab().save(str(root / 'demo-copy.png'))
                window.feedback.setText(DEFAULT_FEEDBACK)
                context['step'] = 2
                QTest.mouseClick(window.rewrite, Qt.LeftButton)
            elif context['step'] == 2 and state['status'] == 'rewrite_done':
                window.grab().save(str(root / 'demo-rewrite.png'))
                session = state['session_id']
                window.close()
                window.deleteLater()
                context['window'] = restored = Demo(root)
                restored.show()
                assert restored.controller.process is None
                assert restored.controller.state['session_id'] == session
                assert len(restored.controller.state['rounds']) == 2
                report['restarted_without_request'] = True
                context['step'] = 3
                context['restart_at'] = time.monotonic()
            elif context['step'] == 3 and time.monotonic() - context['restart_at'] > 0.8:
                assert len(state['rounds']) == 2 and window.controller.process is None
                context['step'] = 4
                QTest.mouseClick(window.image, Qt.LeftButton)
            elif context['step'] == 4 and state['status'] == 'complete':
                finish()
        except Exception as error:
            if context['window'].controller.process:
                context['window'].controller.stop()
            finish(str(error))

    ticker.timeout.connect(drive)
    ticker.start()
    return app.exec()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--package', required=True)
    parser.add_argument('--live', action='store_true', help='明确执行三轮真实 Codex 请求；不能重复运行。')
    args = parser.parse_args()
    if not args.live or os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        parser.error('仅显式 --live 且不在普通离线回归环境中才允许真实验证。')
    raise SystemExit(verify(args.package))
