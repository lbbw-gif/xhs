"""Render the migrated shell with generated fixtures and no browser/network work."""
import os
import sys
from pathlib import Path
import json
import argparse
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'windows'
from tests.test_production_ui import APP, seed, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.navigation_ui import GROUPS
from PySide6.QtWidgets import QPushButton
from PySide6.QtCore import QPoint, Qt
from concurrent.futures import Future

parser=argparse.ArgumentParser()
parser.add_argument('--out', type=Path, default=ROOT/'artifacts'/'gui-migration')
args=parser.parse_args()
out=args.out/uuid4().hex[:8];out.mkdir(parents=True)
window=MainWindow(Runtime(out/'data'));h=window.library
checks=[]
try:
    track, _, product, _ = seed(h,out)
    keys=h.production.service.create_plan(h.production.service.preview(track,product,'boost',None,2))
    h.production.reload(keys[0]);settle(h)
    for size in ('maximized','1180x800'):
        if size=='maximized':window.showMaximized()
        else:window.showNormal();window.resize(1180,800)
        APP.processEvents()
        for names in GROUPS.values():
            for name in names:
                h.navigate(name);APP.processEvents();settle(h)
                if name=='商品库':h.product_list.setCurrentRow(0)
                if name=='对标笔记':h.note_list.setCurrentRow(0);settle(h)
                APP.processEvents()
                page=h.tabs.currentWidget()
                assert h.navigation.current==name
                assert h.tracks.isVisible()
                assert h.navigation.rect().contains(h.navigation.sidebar.geometry())
                for b in page.findChildren(QPushButton):
                    if b.isVisible():
                        assert b.width() <= max(b.sizeHint().width()+24, 220), (name,b.text(),b.width())
                        assert b.x() >= 0 and b.x()+b.width() <= b.parentWidget().width(), (name,b.text(),'horizontal overflow')
                checks.append({'size':size,'page':name,'window':[window.width(),window.height()],
                               'content':[page.width(),page.height()],
                               'sidebar_visible':h.tracks.isVisible(),
                               'buttons': [{'text':b.text(),'width':b.width(),'hint':b.sizeHint().width()} for b in page.findChildren(QPushButton) if b.isVisible()]})
                assert window.grab().save(str(out/f'{size}-{name}.png'))
                if name=='任务编排':
                    ui=h.production
                    ui.check_tasks(True)
                    assert ui.processing.start.isEnabled()
                    ui.copy.show_candidate({'title':'较长的候选标题，用于核对小窗口边界','body':'候选正文，不覆盖当前稿'},'待采用文案',True)
                    ui.editor_scroll.ensureWidgetVisible(ui.copy.save_button);APP.processEvents()
                    assert ui.editor_scroll.horizontalScrollBar().maximum()==0
                    assert ui.image_scroll.verticalScrollBar().maximum()==0
                    for field in ui.copy.editors.values():
                        assert field.parentWidget().rect().contains(field.geometry())
                    assert window.grab().save(str(out/f'{size}-候选文案与滚动底部.png'))
                    ui.copy.hide_candidate();ui.editor_scroll.verticalScrollBar().setValue(0)
                    ui.processing.future=Future();ui.processing.stop_button.setEnabled(True)
                    ui.processing.update_checked();h.navigate('商品库');APP.processEvents()
                    assert h.processing_footer.isVisible()
                    assert window.grab().save(str(out/f'{size}-跨页面处理状态.png'))
                    ui.processing.future=None;ui.processing.update_checked();ui.check_tasks(False)
                    h.navigate('任务编排')

    (out/'layout.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
    print(out)
finally:
    h.production.processing.future=None
    window.close();h.close_service()
