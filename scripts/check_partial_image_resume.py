"""Inspect the reported partial-image states using synthetic local data only."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['XHS_OFFLINE_SERVICES']='1'
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from PySide6.QtGui import QFont,QFontDatabase
from test_content_partial_images import opened,first_image
from test_production_ui import APP
from test_codex_formal import wait
from xhs_assistant.storage import write_json
import xhs_assistant.codex_image_handoff as handoff

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
sizes=[(2560,1392),(1480,980),(1180,800)];captures=[]
with opened(root/'data',root) as (_,_,_,p,identity):first_image(p)
with opened(root/'data',root,identity) as (w,h,ui,p,_):
    def capture(name):
        for width,height in sizes:
            w.resize(width,height)
            for _ in range(8):APP.processEvents()
            if p.image_feedback_toggle.isChecked():p.reveal_image_feedback();APP.processEvents()
            assert p.confirm_generate.isEnabled() and not p.flow.primary.isEnabled()
            if p.image_feedback_toggle.isChecked():
                assert not p.redo.isHidden()
                rect=p.redo_button.rect();point=p.redo_button.mapTo(p.stage_scroll.viewport(),rect.center())
                assert p.stage_scroll.viewport().rect().contains(point)
            w.grab().save(str(root/f'{name}-{width}x{height}.png'))
        captures.append(name)
    p.gallery.setCurrentRow(1);capture('01-reopened-missing')
    p.image_feedback_toggle.click();p.redo.click();capture('02-missing-marked')
    override=p.runtime.override
    def blocked(*args,**kwargs):raise ValueError('模拟启动失败：文件被占用')
    p.runtime.start_original=p.runtime.start;p.runtime.start=blocked
    p.confirm_generate.click();capture('03-start-error')
    assert '文件被占用' in p.status_label.text() and '文件被占用' in p.flow.message.text()
    p.runtime.start=p.runtime.start_original;p.action_error=''
    original=handoff.write_json
    def fail(path,value):
        if path.name=='image-result.json':raise OSError('模拟图片清单写入失败')
        return original(path,value)
    handoff.write_json=fail
    try:p.runtime.start(p.batch['id'],'image',slot=p.slots[1]['id']);wait(p.runtime)
    finally:handoff.write_json=original
    assert not p.recover_image.isHidden();p.image_feedback_toggle.setChecked(False)
    capture('04-image-recovery')
    p.runtime.override=lambda *args:(_ for _ in ()).throw(AssertionError('Recovery cannot request AI'))
    p.recover_image.click();APP.processEvents()
    assert len(p.jobs.images(p.batch['id']))==2 and p.recover_image.isHidden()
    capture('05-recovered-result')
write_json(root/'layout.json',dict(passed=True,sizes=sizes,stages=captures,synthetic=True,ai_requests=0,browser_requests=0))
