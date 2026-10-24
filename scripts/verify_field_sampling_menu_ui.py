"""Synthetic-only Qt layout captures; no browser, AI or cleanup engine."""
import argparse
import json
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from PySide6.QtGui import QFont,QFontDatabase,QContextMenuEvent
from test_production_ui import APP,seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime,write_json
from xhs_assistant.material_sampling import MaterialSampling


def main():
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path)
    output=parser.parse_args().output.resolve();output.mkdir(parents=True,exist_ok=False)
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    window=MainWindow(Runtime(output/'data'));host=window.library;ui=host.production
    paths=[]
    try:
        track,_,product,_=seed(host,output)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(host);ui.copy.editors['title'].setPlainText('右键管理本篇图片');ui.copy.flush()
        note=host.service.list_notes(track)[0];host.service.set_sampling_enabled(track,note['id'],'title',False)
        # Only this isolated layout process pretends cleanup is ready for preview.
        original=type(ui.content_flow.service).state
        type(ui.content_flow.service).state=lambda self,*args:{**original(self,*args),'clean':True}
        type(ui.content_flow.service).require_clean=lambda *args:None
        for width,height in ((1920,1080),(1180,860)):
            window.showNormal();window.resize(width,height)
            assert host.navigate('对标笔记');settle(host)
            host.note_list.setCurrentRow(0);settle(host)
            assert host.sampling_buttons['title'].text()=='恢复随机'
            for _ in range(3):APP.processEvents()
            path=output/f'library-{width}.png';assert window.grab().save(str(path));paths.append(str(path))
            for field,control in host.sampling_buttons.items():
                assert control.isVisible() and host.rect().contains(control.mapTo(host,control.rect().bottomRight()))
            assert host.navigate('任务编排');ui.skill_workspace.suspend()
            for page in (1,3):
                assert ui.content_flow.switch(page) is not False
                for _ in range(3):APP.processEvents()
                helper=ui.skill_workspace.image_menu if page==1 else ui.content_flow.review_preview.image_menu
                gallery=helper.gallery;gallery.setCurrentRow(0)
                if page==3:ui.content_flow.review_page.ensureWidgetVisible(gallery)
                APP.processEvents()
                pos=gallery.visualItemRect(gallery.item(1)).center()
                APP.sendEvent(gallery.viewport(),QContextMenuEvent(QContextMenuEvent.Mouse,pos,gallery.viewport().mapToGlobal(pos)))
                APP.processEvents();menu=helper.open_menu
                assert menu.isVisible() and gallery.currentRow()==1
                assert [a.text() for a in menu.actions() if not a.isSeparator()]==['前移','后移','设为首图','删除图片']
                stem='images' if page==1 else 'review'
                path=output/f'{stem}-{width}.png';assert window.grab().save(str(path));paths.append(str(path))
                path=output/f'{stem}-menu-{width}.png';assert menu.grab().save(str(path));paths.append(str(path))
                menu.hide();APP.processEvents()
        candidate=MaterialSampling(ui.service).candidate(track,key,'same')
        assert candidate['values']['title']=='' and '留空' in ''.join(candidate['hints'])
        from xhs_assistant.material_ui import MaterialDialog
        dialog=MaterialDialog(ui,'same');dialog.show();APP.processEvents()
        assert dialog.columns[1]['title'].toPlainText()=='' and '留空' in dialog.hint.text()
        path=output/'same-source-blank-candidate.png';assert dialog.grab().save(str(path));paths.append(str(path))
        dialog.reject();APP.processEvents()
        report=dict(passed=True,scale=os.environ.get('QT_SCALE_FACTOR','1'),screenshots=paths,
                    boundary='isolated synthetic SQLite/media; preview cleanup readiness mocked; no browser, AI or cleaner')
        write_json(output/'report.json',report);print(json.dumps(report,ensure_ascii=True))
    finally:window.close();host.close_service()


if __name__=='__main__':main()
