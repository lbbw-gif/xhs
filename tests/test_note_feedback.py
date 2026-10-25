import pytest
from test_copy_ui import build_embedded
from test_production_ui import APP, settle
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.ai_client import DEFAULT_CONFIG


def test_manual_undo_gate_gallery_counts_and_restart(tmp_path):
    from PySide6.QtGui import QFont, QFontDatabase
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    w,h,ui,track,_,_,keys=build_embedded(tmp_path)
    flow=ui.content_flow; key=ui.copy.key
    try:
        flow.switch(0);flow.refresh()
        assert not flow.primary.isEnabled()
        flow.switch(1);assert flow.index==0
        flow.advance();assert flow.index==0
        assert flow.preview_gallery.count()==2
        flow.preview_gallery.setCurrentRow(1)
        expected=str(ui.active_slots()[1]['path'])
        assert flow.preview_image.current_path==expected
        flow.refresh();assert flow.preview_gallery.currentRow()==1
        original=ui.copy.values()
        ui.copy.editors['body'].insertPlainText('占位符')
        ui.copy.editors['body'].setPlainText(original['body'])
        assert ui.copy.flush()
        assert ui.copy.values()==original
        flow.panel.confirm_current_copy();assert flow.index==0 and not flow.primary.isEnabled()
        state=flow.service.state(track,key);assert state['copy_edited'] and state['copy']
        ui.reload(next(k for k in keys if k!=key));settle(h)
        assert flow.index==0 and not flow.primary.isEnabled()
        assert flow.preview_gallery.currentRow()==0
        assert '共 1 篇笔记' in h.note_count.text()
        h.check_notes(True);assert '已勾选 1 篇' in h.note_count.text()
        w.resize(1600,1000);w.show();APP.processEvents()
        assert flow.preview_gallery.count()==2
        w.grab().save(str(tmp_path/'copy-gallery.png'))
        h.search.setText('无此笔记');assert '搜索结果 0 篇' in h.note_count.text()
        archive=tmp_path/'backup.zip';h.service.backup(archive)
        Library.restore(archive,tmp_path/'restored')
        runtime=Runtime(tmp_path/'restored')
        try: assert ContentProgress(Library(runtime)).state(track,key)['copy_edited']
        finally: runtime.close()
    finally: w.close();h.close_service()


def test_ai_generation_alone_does_not_unlock_but_adoption_does(tmp_path):
    w,h,ui,track,_,_,_=build_embedded(tmp_path)
    try:
        service=Copywriting(h.service);key=ui.copy.key;progress=ContentProgress(h.service)
        config={**DEFAULT_CONFIG,'api_key':'fake'}
        job,payload=service.start_job(track,key,['title'],{'title':'改写'},config)
        class Client:
            def rewrite(self,*args):return '珍珠耳环搭配'
        service.run_job(job,payload,config,client=Client())
        revision=ui.copy.current['revision']
        assert not progress.state(track,key)['copy']  # Generation alone never confirms.
        revision=service.adopt_job(track,key,revision,job)
        progress.confirm(track,key,'copy',revision)
        assert progress.state(track,key)['copy']
    finally:w.close();h.close_service()
