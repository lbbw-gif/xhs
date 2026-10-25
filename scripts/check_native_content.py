"""Render the formal native workspace using isolated data and fake workers only."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['XHS_OFFLINE_SERVICES']='1'
import sys,time,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
import pytest
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtWidgets import QListView
from test_content_partial_images import opened
from test_codex_formal import wait,fake
from test_content_workflow_stages import finish_images
from test_native_content import main_actions,install_clean_worker,finish_clean
from test_production_ui import APP,settle
from xhs_assistant.storage import write_json

root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
sizes=[(1440,900),(1920,1080),(1180,800)];shots=[]
with opened(root/'data',root) as (w,h,ui,p,identity):
    def capture(name):
        for width,height in sizes:
            w.resize(width,height)
            for _ in range(8):APP.processEvents()
            actions=main_actions(p)
            assert len(actions)==1 or p.runtime.running
            for b in actions:assert w.rect().contains(b.mapTo(w,b.rect().center()))
            if p.flow.index==0 and p.pages.currentIndex()==1:
                assert p.gallery.flow()==QListView.TopToBottom
            filename=f'{name}-{width}x{height}.png';w.grab().save(str(root/filename));shots.append(filename)
    capture('01-current-copy')
    p.generate.click();wait(p.runtime);capture('02-copy-candidate')
    p.compare_toggle.click();capture('03-copy-compare');p.compare_toggle.click()
    p.copy_feedback_toggle.click();p.feedback.setText('更口语，保留原来的开头');capture('04-copy-feedback');p.copy_feedback_toggle.click()
    p.jobs.adopt_copy(p.batch['id'],p.candidate);ui.copy.switch_task();p.refresh();p.set_view(1)
    p.runtime.start(p.batch['id'],'image',slot=p.slots[0]['id']);wait(p.runtime)
    p.gallery.setCurrentRow(1);capture('05-partial-images')
    p.image_feedback.setText('保留发丝，耳饰按参考比例');p.save_image_feedback();p.redo.click();capture('06-marked-missing')
    p.runtime.override,p.runtime.generated_root=fake(root,'exit');p.confirm_generate.click();wait(p.runtime);capture('07-image-failed')
    p.runtime.override,p.runtime.generated_root=fake(root);p.confirm_generate.click();finish_images(p);capture('08-all-candidates')
    p.adopt_images_button.click();APP.processEvents();capture('09-group-approved')
    p.flow.primary.click();APP.processEvents();capture('10-clean-ready')
    with pytest.MonkeyPatch.context() as patch:
        install_clean_worker(patch,root)
        p.flow.primary.click();finish_clean(h,ui);p.flow.refresh();capture('11-clean-done')
    p.flow.primary.click();APP.processEvents();capture('12-preview')
    p.flow.primary.click();settle(h);capture('13-queued')
    key=ui.copy.key
    ui.copy.editors['body'].setPlainText('改稿后保留已完成图片与清理结果。');ui.flush_copy();p.flow.refresh();p.set_view(0);capture('14-copy-invalidated')
    assert p.flow.state['images'] and p.flow.state['clean'] and not p.flow.state['copy']
    assert h.service.query('SELECT * FROM publication_queue WHERE draft_id=?',(key,))
    write_json(root/'layout.json',dict(passed=True,synthetic=True,ai_requests=0,engine_requests=0,browser_requests=0,sizes=sizes,screenshots=shots))
