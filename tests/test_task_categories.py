from uuid import uuid4
from PySide6.QtCore import Qt
from test_copy_ui import build_embedded
from test_production_ui import settle, APP
from xhs_assistant.library import now
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library


def test_exclusive_categories_queue_intersection_and_restart(tmp_path):
    w,h,ui,track,_,_,keys=build_embedded(tmp_path)
    try:
        assert [ui.task_filter.itemText(i) for i in range(ui.task_filter.count())] == [
            '制作中', '待分发', '已分发', '已发布', '待核实', '全部']
        assert ui.task_filter.currentData() == '制作中'
        assert all(r['pending_step']=='待确认文案' for r in ui.records)
        key=ui.copy.key
        ui.copy.editors['title'].setPlainText('已核对标题');ui.copy.flush()
        ContentProgress(h.service).confirm(track,key,'copy',ui.copy.current['revision'])
        ui.refresh_review_states()
        assert next(r for r in ui.records if r['id']==key)['pending_step']=='待制作图片'
        ui.tasks.currentItem().setCheckState(Qt.Checked); ui.add_to_queue()
        assert ui.task_filter.currentData()=='制作中'
        ui.queue_only.setChecked(True);settle(h)
        assert ui.tasks.count()==1 and ui.copy.key==key
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('待发布'));settle(h)
        assert ui.tasks.count()==0 and ui.empty_tasks.isVisible()
        # A later uncertain attempt takes precedence over an older success.
        for status in ('succeeded','uncertain'):
            h.service.db.submit(lambda c,s=status:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
                (uuid4().hex,key,s,'synthetic test',now()))).result()
        ui.reload();settle(h)
        record=next(r for r in ui.records if r['id']==key)
        assert record['task_category']=='待核实' and record['in_queue']
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('待核实'));settle(h)
        assert ui.tasks.count()==1
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('all'));settle(h)
        assert ui.tasks.count()==1
        ui.queue_only.setChecked(False);settle(h);assert ui.tasks.count()==2
        archive=tmp_path/'backup.zip';h.service.backup(archive);Library.restore(archive,tmp_path/'restored')
        restored=Runtime(tmp_path/'restored')
        try:
            records=Production(Library(restored)).list_drafts(track)
            assert next(r for r in records if r['id']==key)['task_category']=='待核实'
            assert next(r for r in records if r['id']!=key)['task_category']=='制作中'
        finally:restored.close()
    finally:settle(h);w.close();h.close_service()


def test_filter_change_flush_keeps_user_choice_and_failure_restores_filters(tmp_path,monkeypatch):
    w,h,ui,track,_,_,keys=build_embedded(tmp_path)
    try:
        ui.copy.editors['body'].setPlainText('切换筛选前保存')
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('待发布'));settle(h)
        assert ui.task_filter.currentData()=='待发布' and ui.tasks.count()==0
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('制作中'));settle(h)
        ui.copy.editors['body'].setPlainText('保存失败仍保留')
        original=ui.copy.service.save
        def fail(*a,**k):raise OSError('模拟写入失败')
        monkeypatch.setattr(ui.copy.service,'save',fail)
        ui.queue_only.setChecked(True)
        assert not ui.queue_only.isChecked()
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('待发布'))
        assert ui.task_filter.currentData()=='制作中'
        assert ui.copy.editors['body'].toPlainText()=='保存失败仍保留'
        monkeypatch.setattr(ui.copy.service,'save',original)
    finally:settle(h);w.close();h.close_service()
