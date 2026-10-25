"""Render real workflow stages using only synthetic data and fake AI processes."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['XHS_OFFLINE_SERVICES']='1'
import sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from PySide6.QtGui import QFont,QFontDatabase
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.skill_jobs import SkillJobs

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
w=MainWindow(Runtime(root/'data'));h=w.library;ui=h.production
try:
    t,_,product,photos=seed(h,root)
    SkillJobs(h.service).save_references(t,product,dict(product_paths=[photos[0]],wearing_paths=[photos[1]],instructions='替换耳饰'))
    key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
    ui.reload(key);settle(h);h.navigate('任务编排');w.show();p=ui.content_flow.panel
    sizes=[(2560,1392),(1480,980),(1180,800)];stages=[]
    def capture(name,confirm=False,adopt=False):
        stages.append(name)
        for width,height in sizes:
            w.resize(width,height)
            for _ in range(8):APP.processEvents()
            assert p.confirm_generate.isHidden()!=confirm and p.adopt_images_button.isHidden()!=adopt
            if not p.copy_versions_button.isHidden():
                assert abs(p.generate.geometry().center().y()-p.copy_versions_button.geometry().center().y())<4
                top=p.generate.mapTo(p.stage_scroll.viewport(),p.generate.rect().topLeft())
                if not p.image_feedback_toggle.isChecked():assert p.stage_scroll.viewport().rect().contains(top)
            for row in range(p.gallery.count()):
                picture,label=p.gallery.itemDelegate().regions(p.gallery.visualItemRect(p.gallery.item(row)))
                assert picture.bottom()<label.top() and label.bottom()<p.gallery.viewport().height()
            assert len(p.slots)==2
            topics=ui.copy.editors['topics']
            if not topics.hint.isHidden() and topics.chips.height():assert topics.chips.geometry().bottom()<topics.hint.geometry().top()
            w.grab().save(str(root/f'{name}-{width}x{height}.png'))
    capture('01-initial');assert p.copy_versions_button.isHidden()
    p.runtime.override,p.runtime.generated_root=fake(root,'hang');p.generate.click();capture('02-copy-running')
    p.stop();wait(p.runtime)
    p.runtime.override,p.runtime.generated_root=fake(root,'merged_observations');p.generate.click();wait(p.runtime);capture('03-copy-failed')
    p.runtime.override,p.runtime.generated_root=fake(root);p.generate.click();wait(p.runtime);capture('04-copy-review',confirm=True)
    p.copy_feedback_toggle.click();p.feedback.setText('更口语，保留开头');capture('05-copy-feedback',confirm=True);p.copy_feedback_toggle.click()
    p.confirm_generate.click();deadline=time.monotonic()+10
    while (p.queue or p.runtime.running) and time.monotonic()<deadline:APP.processEvents();time.sleep(.01)
    APP.processEvents();assert not p.queue and not p.runtime.running
    capture('06-images-review',adopt=True)
    p.image_feedback_toggle.click();p.image_feedback.setText('耳饰缩小一点');p.save_image_feedback();p.redo.click();capture('07-image-feedback')
    p.redo.click();p.image_feedback_toggle.click();p.adopt_images_button.click();APP.processEvents();capture('08-approved')
    assert p.flow.primary.isEnabled()
    p.image_feedback_toggle.click();p.redo.click()
    p.runtime.override,p.runtime.generated_root=fake(root,'review_problem');p.redo_button.click();wait(p.runtime)
    p.image_feedback_toggle.click();capture('09-image-needs-review',adopt=True)
    assert not p.image_quality.isHidden() and not p.flow.primary.isEnabled()
    write_json(root/'layout.json',dict(passed=True,stages=stages,sizes=sizes,synthetic=True,ai_requests=0,browser_requests=0))
finally:w.close();h.close_service()
