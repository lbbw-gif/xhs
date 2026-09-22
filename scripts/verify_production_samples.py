"""Exercise 2A on private samples in a new directory, preserving every source file."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from xhs_assistant.app import MainWindow
from xhs_assistant.importers import ImageInput, sha
from xhs_assistant.library import Library
from xhs_assistant.production import Production
from xhs_assistant.production_ui import PlanPreview, ImportImages
from xhs_assistant.storage import Runtime, write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--samples', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists(): parser.error('输出目录必须不存在')
    sources = [p for p in args.samples.rglob('*') if p.is_file()]
    original = {str(p): sha(p) for p in sources}
    app = QApplication.instance() or QApplication([])
    runtime = Runtime(args.output/'data'); lib = Library(runtime); service = Production(lib)
    window = None
    try:
        track = lib.save_track('耳饰'); empty = lib.save_track('项链')
        product = lib.save_product(track, '2A-TEST-0001', name='隔离验收商品（仅验证绑定）')
        workbook = next((args.samples/'飞书').glob('*.xlsx'))
        archive = next((args.samples/'飞书').glob('*.zip'))
        report = lib.import_items(track, lib.preview(track, 'note', workbook, archive))
        assert report['added'] == 12 and not report['failed']
        service.save_baseline(track, product, 2, '2026-09-22')
        preview = service.preview(track, product, 'spread', 35, 30)
        keys = service.create_plan(preview)
        photos = sorted((args.samples/'GPT').rglob('*.png'))[:3]
        inputs = [ImageInput(str(p)) for p in photos]
        assert len(inputs) == 3
        for key in keys[:2]:
            service.change_reference(track, key, 1, None, [])
            service.import_images(track, key, 2, inputs)
        key = keys[0]; detail = service.detail(track, key)
        slots = [s['id'] for s in detail['slots'] if s['active']]
        service.import_images(track, key, 3, [inputs[1]], [slots[0]])
        service.reorder(track, key, 4, slots[::-1])
        expected = service.detail(track, key)
        assert expected['draft']['revision'] == 5
        assert service.statistics(track, product, 35)['suggested'] == 3
        backup = args.output/'2A完整备份.zip'; lib.backup(backup)
        restored = args.output/'restored'; Library.restore(backup, restored)
        check = Runtime(restored)
        try:
            saved = Production(Library(check)).detail(track, key)
            assert saved['draft'] == expected['draft'] and len(saved['revisions']) == 5
            assert len(Production(Library(check)).list_drafts(track)) == 30
            assert Library(check).audit_assets()['damaged'] == []
        finally: check.close()
        window = MainWindow(runtime); w = window.library; window.show()
        def settle():
            deadline = time.monotonic()+30
            while w.future is not None and time.monotonic() < deadline:
                app.processEvents(); time.sleep(.02)
            app.processEvents(); assert w.future is None
        settle(); w.refresh_all(track); settle()
        w.tabs.setCurrentWidget(w.production); w.production.reload(key); settle()
        assert w.production.gallery.count() == 3
        assert window.grab().save(str(args.output/'production.png'))
        window.resize(940, 650); app.processEvents()
        assert window.grab().save(str(args.output/'production-minimum.png'))
        dialog = PlanPreview(window, preview); dialog.show(); app.processEvents()
        assert dialog.grab().save(str(args.output/'plan-preview.png')); dialog.close()
        dialog = ImportImages(window, [str(p) for p in photos], slots); dialog.show(); app.processEvents()
        assert dialog.grab().save(str(args.output/'import-preview.png')); dialog.close()
        w.tracks.setCurrentIndex(w.tracks.findData(empty)); settle()
        assert w.production.detail is None and w.production.gallery.count() == 0
        assert window.grab().save(str(args.output/'empty-track.png'))
        assert {str(p): sha(p) for p in sources} == original
        result = {'passed': True, 'tasks_saved': 30, 'drafts_with_manual_images': 2,
                  'revision_count': 5, 'notes_imported': 12, 'source_files_unchanged': True,
                  'backup_restored': True, 'empty_track_cleared': True,
                  'boundary': '独立验收商品；仅验证素材导入及绑定保存，不确认真实商品身份、图片效果或发布资格。'}
        write_json(args.output/'report.json', result)
        print(json.dumps(result, ensure_ascii=False))
    finally:
        if window:
            window.close(); window.library.close_service()
        else: runtime.close()


if __name__ == '__main__': main()
