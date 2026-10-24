"""Offline screenshots and real-widget checks with isolated synthetic media only."""
import argparse
import json
import os
from pathlib import Path
import socket
import sys
import time
from threading import Event

os.environ['XHS_OFFLINE_SERVICES']='1'
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    output=parser.parse_args().output.resolve();output.mkdir(parents=True,exist_ok=False)
    def denied(*args,**kwargs):raise AssertionError('UI verification cannot access external services')
    socket.socket.connect=socket.socket.connect_ex=socket.socket.sendto=denied;socket.getaddrinfo=denied
    from PySide6.QtGui import QFont,QFontDatabase
    from PySide6.QtCore import QTimer,QPoint
    from PySide6.QtWidgets import QApplication,QDialog,QLineEdit
    from test_production_ui import APP
    from test_media_services_ui import ready_ui
    from test_media_services import response
    from xhs_assistant.provenance import parse_result
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    window,host,ui,track,key=ready_ui(output)
    captures=[]
    def capture(name,width,height):
        window.showNormal();window.resize(width,height);window.show()
        end=time.monotonic()+.2
        while time.monotonic()<end:APP.processEvents();time.sleep(.01)
        target=output/f'{name}-{width}.png';assert window.grab().save(str(target));captures.append(str(target))
    try:
        host.navigate('任务编排')
        window.show();APP.processEvents()
        records=ui.processing.media.checks.records(key)
        for index,record in enumerate(records):
            value=parse_result(response('not_detected','detected' if index==0 else 'not_detected','invalid' if index==0 else 'not_present'))
            ui.processing.media.checks.run_one(record['id'],Event(),lambda *args,v=value:v)
        ui.processing.media.refresh_records()
        ui.processing.media.poll()
        for width,height in ((1920,1080),(1180,860)):
            ui.content_flow.switch(1);APP.processEvents()
            assert ui.content_flow.random_images.isVisible()
            capture('random-images',width,height)
            ui.content_flow.switch(2);APP.processEvents()
            assert all(row['detection'].text() for row in ui.content_flow.clean_cards.rows)
            capture('provenance',width,height)
            buttons=(ui.processing.configure,ui.processing.media.current,ui.processing.media.batch)
            centers=[b.mapTo(window,QPoint(0,b.height()//2)).y() for b in buttons]
            assert max(centers)-min(centers)<=1,centers
            ui.content_flow.switch(3);APP.processEvents();assert ui.content_flow.index==3
            capture('review',width,height)
        from xhs_assistant.component_updates import update_text
        media=ui.processing.media
        media.select_component(ui.processing.service.settings()['executable'])
        sample={'checked':time.time(),'head':'a'*40,'release':'v0.7.0','source_new':True,
                'release_new':False,'source_checked':True,'ahead':32,'http':{}}
        assert not media.updates.accept(media.identity,sample)
        media.update_message=update_text(media.identity,sample)
        ui.processing.media.github.save('github_pat_synthetic_ui_only')
        def settings_capture():
            active=QApplication.activeModalWidget();assert isinstance(active,QDialog)
            token=next(w for w in active.findChildren(QLineEdit) if w.accessibleName()=='GitHub Token（可选）')
            assert token.echoMode()==QLineEdit.Password and token.text()=='github_pat_synthetic_ui_only'
            target=output/'settings.png';assert active.grab().save(str(target));captures.append(str(target));active.reject()
        QTimer.singleShot(200,settings_capture);ui.processing.settings_dialog()
        report={'passed':True,'boundary':'合成图片、模拟检测结果；无外部请求、正式业务或真实处理引擎',
                'scale':os.environ.get('QT_SCALE_FACTOR','1'),'captures':captures}
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))
    finally:window.close();host.close_service()


if __name__=='__main__':main()
