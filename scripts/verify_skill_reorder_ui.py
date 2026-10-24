"""Isolated Qt verification of swapping a generated image to the cover, then adopting."""
import argparse
import json
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from PySide6.QtGui import QFont,QFontDatabase
from test_production_ui import APP,seed,settle
from test_skill_jobs import result
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.skill_jobs import SkillJobs


def main():
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    output=parser.parse_args().output.resolve();output.mkdir(parents=True,exist_ok=False)
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    window=MainWindow(Runtime(output/'data'));host=window.library;ui=host.production;panel=ui.skill_workspace
    try:
        track,_,product,_=seed(host,output)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(host);ui.copy.editors['title'].setPlainText('调整封面后继续制作');ui.copy.flush()
        host.navigate('任务编排');ui.content_flow.switch(1);panel.suspend()
        service=SkillJobs(host.service);batch=service.prepare(track,key,{})
        value=result(service,batch);value['items'][1]['status']='needs_review'
        value['items'][1]['attempts'][0]['status']='needs_review'
        write_json(service.directory(batch)/'result.json',value)
        panel.snapshot=service.scan();panel.sync_batches()
        old=[s['id'] for s in ui.active_slots()];panel.card_grid.gallery.setCurrentRow(1)
        ui.move(first=True);settle(host);ui.content_flow.refresh()
        assert panel.batch_current(service.batch(batch['id'])) and ui.content_flow.primary.isEnabled()
        screenshots=[]
        for width,height in ((1920,1080),(1180,860)):
            window.showNormal();window.resize(width,height)
            for _ in range(5):APP.processEvents()
            path=output/f'reordered-{width}.png';assert window.grab().save(str(path));screenshots.append(str(path))
        ui.content_flow.primary.click();settle(host)
        assert ui.content_flow.index==2
        assert [s['id'] for s in ui.active_slots()]==list(reversed(old))
        assert all(s['adopted_version_id'] for s in ui.active_slots())
        report=dict(passed=True,scale=os.environ.get('QT_SCALE_FACTOR','1'),current_after_reorder=True,continue_enabled=True,
                    adopted=True,next_stage=ui.content_flow.index,order_preserved=True,screenshots=screenshots,
                    boundary='isolated synthetic local media, no AI, cleaner or browser')
        write_json(output/'report.json',report);print(json.dumps(report,ensure_ascii=True))
    finally:window.close();host.close_service()


if __name__=='__main__':main()
