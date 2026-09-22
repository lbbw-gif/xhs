"""Offline 2B acceptance with real source samples, fake AI and isolated storage."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from xhs_assistant.app import MainWindow
from xhs_assistant.ai_client import DEFAULT_CONFIG
from xhs_assistant.ai_settings import AISettings
from xhs_assistant.copy_ui import CopyWorkbench, CompareDialog, SettingsDialog
from xhs_assistant.copywriting import Copywriting, FIELDS
from xhs_assistant.importers import ImageInput, sha
from xhs_assistant.library import Library
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime, write_json


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--samples', type=Path, required=True); parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists(): parser.error('输出目录必须不存在')
    files = [p for p in args.samples.rglob('*') if p.is_file()]; before = {str(p): sha(p) for p in files}
    app = QApplication.instance() or QApplication([])
    runtime = Runtime(args.output/'data'); lib = Library(runtime); s = Copywriting(lib); production = Production(lib)
    dialog = None; window = None
    try:
        track = lib.save_track('耳饰'); product = lib.save_product(track, '2B-TEST-0001', name='文案流程隔离测试商品（不确认样本商品身份）', features='仅填写已确认特征；此为离线验收样本')
        workbook = next((args.samples/'飞书').glob('*.xlsx')); archive = next((args.samples/'飞书').glob('*.zip'))
        assert lib.import_items(track, lib.preview(track, 'note', workbook, archive))['added'] == 12
        keys = production.create_plan(production.preview(track, product, 'spread', 5, 2)); key = keys[0]
        photos = sorted((args.samples/'GPT').rglob('*.png'))[:3]
        production.change_reference(track, key, 1, None, []); production.import_images(track, key, 2, [ImageInput(str(p)) for p in photos])
        s.adopt_reference(track, key, 1, s.random_preview(track, list(FIELDS)))
        config = {**DEFAULT_CONFIG, 'api_key': 'synthetic-only'}
        job, payload = s.start_job(track, key, list(FIELDS), s.preferences(track)['prompts'], config)
        class Fake:
            def rewrite(self, f, text, rule, product): return '【离线模拟候选】'+text
        s.run_job(job, payload, config, Fake())
        window = MainWindow(runtime); window.show()
        deadline = time.monotonic()+15
        while window.library.future is not None and time.monotonic()<deadline:
            app.processEvents(); time.sleep(.02)
        assert window.library.future is None
        dialog = CopyWorkbench(window, lib, track, keys, key); dialog.show(); app.processEvents()
        dialog.editors['body'].setPlainText('这是手动补充的最新草稿，AI 返回不会自动覆盖。\n'+dialog.editors['body'].toPlainText()); assert dialog.flush()
        assert dialog.grab().save(str(args.output/'workbench.png'))
        dialog.resize(940, 650); app.processEvents(); assert dialog.grab().save(str(args.output/'workbench-minimum.png'))
        state = s.get(track, key); candidate = json.loads(state['jobs'][0]['result'])
        compare = CompareDialog(dialog, {f: state['sources'][f][f] for f in FIELDS}, dialog.values(), candidate)
        compare.show(); app.processEvents(); assert compare.grab().save(str(args.output/'comparison.png')); compare.close()
        settings = SettingsDialog(dialog, AISettings(lib.root), s.preferences(track)); settings.show(); app.processEvents()
        assert settings.grab().save(str(args.output/'settings.png')); settings.reject()
        archive = args.output/'完整备份.zip'; lib.backup(archive); target = args.output/'restored'; Library.restore(archive, target)
        check = Runtime(target)
        try:
            recovered = Copywriting(Library(check)).get(track, key)
            assert recovered['current'] == state['current'] and recovered['jobs'][0]['result'] == state['jobs'][0]['result']
            assert len(Production(Library(check)).detail(track, key)['slots']) >= 3
        finally: check.close()
        assert before == {str(p): sha(p) for p in files}
        report = {'passed': True, 'notes': 12, 'tasks': 2, 'mock_ai_fields': 3, 'draft_not_overwritten': True,
                  'backup_restore': True, 'source_unchanged': True, 'real_api_requests': 0,
                  'boundary': '真实资料在隔离目录验证；AI 为模拟结果，不证明服务商连接、费用或改写质量。'}
        write_json(args.output/'report.json', report); print(json.dumps(report, ensure_ascii=False))
    finally:
        if dialog: dialog.reject()
        if window: window.close(); window.library.close_service()
        else: runtime.close()


if __name__ == '__main__': main()
