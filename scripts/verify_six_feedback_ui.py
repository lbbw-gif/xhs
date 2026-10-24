"""Render isolated synthetic GUI samples; no user settings, AI or browser connections."""
import argparse
import json
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]

from PySide6.QtCore import QPoint
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtWidgets import QPushButton
from test_production_ui import APP,seed,settle
from test_skill_jobs import result
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.skill_jobs import SkillJobs


def main():
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    output=parser.parse_args().output.resolve();output.mkdir(parents=True,exist_ok=False)
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    window=MainWindow(Runtime(output/'data'));host=window.library;ui=host.production
    report={'scale':os.environ.get('QT_SCALE_FACTOR','1'),'checks':[],'screenshots':[]}
    try:
        track,_,product,_=seed(host,output)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(host)
        ui.copy.editors['title'].setPlainText('耳饰图片制作示例');ui.copy.flush()
        ui.skill_workspace.suspend()
        service=SkillJobs(host.service);batch=service.prepare(track,key,{})
        result(service,batch);ui.skill_workspace.snapshot=service.scan();ui.skill_workspace.sync_batches()
        host.navigate('任务编排');ui.content_flow.switch(1)
        for width,height in ((1920,1080),(1180,860)):
            window.showNormal();window.resize(width,height)
            for _ in range(8):APP.processEvents()
            tools=ui.content_flow.image_tools
            assert tools.isVisible() and ui.image_scroll.isHidden()
            for b in tools.findChildren(QPushButton):
                if not b.isVisible():continue
                top=b.mapTo(tools,QPoint(0,0));bottom=b.mapTo(tools,b.rect().bottomRight())
                assert tools.rect().contains(top) and tools.rect().contains(bottom),(b.text(),width)
            panel=ui.skill_workspace
            assert panel.rows[0]['card'].width()<=panel.scroll.viewport().width()
            assert panel.card_grid.gallery.isVisible()
            image=output/f'images-{width}.png';assert window.grab().save(str(image))
            report['screenshots'].append(str(image))
            report['checks'].append({'requested':[width,height],'actual':[window.width(),window.height()],'toolbar_unclipped':True})
        form=host.plan_form;form.sync();form.show()
        for _ in range(5):APP.processEvents()
        image=output/'new-note.png';assert form.grab().save(str(image));report['screenshots'].append(str(image));form.close()
        # Build a saved plan with the formal services and a fake local cleaner only.
        from test_image_processing import success_runner
        from xhs_assistant.image_processing import ImageProcessing,default_settings
        from xhs_assistant.review import Review
        from xhs_assistant.publication_plans import PublicationPlans
        from test_publication_plans_ui import settle as settle_plan
        service.adopt(batch['id'],[(a['slot_id'],a['attempt']) for a in service.attempts(batch['id'])])
        processor=ImageProcessing(host.service);exe=output/'synthetic-cleaner.exe';exe.write_bytes(b'fixture')
        settings={**default_settings(),'executable':str(exe)}
        detail=ui.service.detail(track,key)
        jobs=processor.submit_adopted(track,key,detail['draft']['revision'],[s['id'] for s in detail['slots']],settings)['jobs']
        processor.run(jobs,settings,runner=success_runner)
        review=Review(host.service);review.approve(track,key,review.preview(track,key)['snapshot'])
        host.service.bind_track_browsers(track,[1])
        plans=PublicationPlans(host.service);identity=plans.save(plans.preview(track,[key],{1:1},40,60),simulation=True)
        host.navigate('发布计划');settle_plan(host)
        host.plan_workspace.refresh(selected=identity);settle_plan(host);host.plan_workspace.set_stage(1)
        for _ in range(5):APP.processEvents()
        image=output/'plan-buttons.png';assert window.grab().save(str(image));report['screenshots'].append(str(image))
        assert not host.plan_workspace.runner.accounts
        assert not hasattr(host.plan_workspace.runner,'connect_button')
        assert host.plan_workspace.start_button.isVisible() and host.plan_workspace.start_button.isEnabled()
        report['passed']=True
    finally:
        window.close();host.close_service()
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
