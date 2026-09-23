"""Isolated two-note review, restart, backup and layout checks; no API/GPU/publication."""
import sys
import time
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw
from PySide6.QtWidgets import QApplication
from xhs_assistant.app import MainWindow
from xhs_assistant.importers import Candidate, ImageInput
from xhs_assistant.storage import Runtime, write_json
from xhs_assistant.library import Library
from xhs_assistant.review import Review
from xhs_assistant.review_ui import ReviewDialog
from xhs_assistant.image_processing import default_settings

out = Path(__file__).resolve().parents[1] / 'artifacts' / ('2c-060-review-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
out.mkdir(exist_ok=False); app = QApplication([])
window = MainWindow(Runtime(out/'data')); host = window.library; ui = host.production

def settle():
    end = time.monotonic()+15
    while host.future is not None and time.monotonic()<end: app.processEvents(); time.sleep(.01)
    app.processEvents(); assert host.future is None

def runner(exe, requests, directory, event, **kwargs):
    for request in requests:
        path = Path(request['output_dir'])/'result.png'; path.parent.mkdir(parents=True)
        Image.open(request['input_path']).save(path)
        event({'event': 'complete', 'task_id': request['task_id'], 'result': {
            'task_status': 'succeeded', 'mode': 'ctrlregen', 'output_path': str(path)}})

try:
    settle(); lib = host.service; track = lib.save_track('审核验收样本'); product = lib.save_product(track, 'TEST-060', name='银色耳饰 · 隔离测试')
    photos = []
    for i, color in enumerate(['#d8dfd6', '#e8dbd4'], 1):
        path = out/f'sample-{i}.png'; picture = Image.new('RGB', (480, 640), color)
        draw = ImageDraw.Draw(picture); draw.ellipse((120, 170, 360, 430), outline='#666666', width=14)
        draw.text((30, 30), f'Review sample {i}', fill='#333333'); picture.save(path); photos.append(ImageInput(str(path)))
    lib.import_items(track, [Candidate('note', 'review', '银色耳饰的日常搭配', '简单干净的银色耳饰，搭配日常衬衫。\n这是审核功能的隔离样本。', topics='#耳饰 #日常搭配', images=photos, source_key='review', fingerprint='1')])
    host.refresh_all(track); settle(); keys = ui.service.create_plan(ui.service.preview(track, product, 'boost', None, 2))
    executable = out/'fixture.exe'; executable.write_bytes(b'not executable; fake runner only')
    settings = {**default_settings(), 'executable': str(executable)}; processing = ui.processing.service
    jobs = processing.submit_checked(track, product, keys, settings)['jobs']; processing.run(jobs, settings, runner=runner)
    assert all(slot['adopted_version_id'] for key in keys for slot in ui.service.detail(track,key)['slots'])
    ui.reload(keys[0]); settle(); host.tabs.setCurrentWidget(ui); window.showMaximized(); app.processEvents()
    sizes = []
    for label, size in [('maximized', None), ('1180x800', (1180, 800)), ('940x760', (940, 760))]:
        if size: window.showNormal(); window.resize(*size)
        app.processEvents()
        assert window.rect().contains(ui.review_button.mapTo(window, ui.review_button.rect().bottomRight()))
        assert window.rect().contains(ui.tasks.mapTo(window, ui.tasks.rect().bottomRight()))
        window.grab().save(str(out/(label+'.png'))); sizes.append([window.width(), window.height()])
    service = Review(lib); preview = service.preview(track, keys[0]); assert not preview['errors']
    for key in keys:
        ui.reload(key); settle(); ui.review_button.click(); settle()
        assert service.history(track,key)[0]['valid']
    history = service.history(track,keys[0])[0]
    dialog = ReviewDialog(ui, lib, preview['snapshot'], history=history); dialog.show(); app.processEvents()
    assert dialog.copy.editors['body'].isReadOnly()
    dialog.grab().save(str(out/'history.png')); dialog.close()
    ui.refresh_review_states(); host.tabs.setCurrentWidget(host.finished); app.processEvents()
    assert host.finished.items.count() == 2; window.grab().save(str(out/'library.png'))
    snapshot = service.available(track)[0]['content']; key = snapshot['draft_id']
    ui.service.reorder(track, key, snapshot['image_revision'], [im['slot_id'] for im in reversed(snapshot['images'])])
    assert len(service.available(track)) == 1
    assert service.history(track, key)[0]['snapshot'] != ''
    assert service.preview(track, key)['snapshot']['images'][0]['slot_id'] == snapshot['images'][1]['slot_id']
    service.approve(track, key, service.preview(track, key)['snapshot'])
    archive = out/'backup.zip'; lib.backup(archive); Library.restore(archive, out/'restored')
    window.close(); host.close_service()
    for root in [out/'data', out/'restored']:
        runtime = Runtime(root)
        try: assert len(Review(Library(runtime)).available(track)) == 2
        finally: runtime.close()
    write_json(out/'report.json', {'passed': True, 'sizes': sizes, 'notes': 2, 'schema': 6,
        'boundary': 'Synthetic images and fake processing runner; no real GPU, API or publication; formal data untouched.'})
    print(out)
finally:
    window.close(); host.close_service()
