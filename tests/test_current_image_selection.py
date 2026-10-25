import json
import pytest
from PySide6.QtGui import QFont, QFontDatabase
from test_production_ui import APP, seed, settle
from test_skill_jobs_ui import drain
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.importers import ImageInput


def test_selected_images_keep_old_batches_read_only_without_extra_selection(tmp_path, monkeypatch):
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production;panel=ui.skill_workspace
    try:
        track,_,product,photos=seed(h,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        detail=ui.service.detail(track,key)
        ui.service.import_images(track,key,detail['draft']['revision'],[ImageInput(photos[i%3]) for i in range(8)])
        ui.reload(key);settle(h)
        ui.copy.editors['title'].setPlainText('已核对标题');assert ui.copy.flush()
        ui.content_flow.switch(1);assert ui.content_flow.index==0
        s=SkillJobs(h.service);old=s.prepare(track,key,{})
        drain(panel);drain(panel)
        assert len(panel.rows)==10 and panel.copy_button.isEnabled()
        assert all('keep' not in r and r['check'].isHidden() for r in panel.rows)
        assert not hasattr(panel,'history_view')
        original=[r['slot'] for r in panel.rows]
        selected=original[:4]
        # Image management changes the selected source set; the AI page just follows it.
        ui.service.keep_images(track,key,ui.detail['draft']['revision'],selected)
        ui.reload(key);settle(h);drain(panel)
        assert [slot['id'] for slot in ui.active_slots()]==selected
        # The unified gallery follows current images; the old request stays immutable.
        assert [r['slot'] for r in panel.rows]==selected
        assert ui.removed.count()==6
        assert panel.batches.count()==1 and panel.batches.currentData()==old['id']
        assert '仅查看旧结果' in panel.batches.currentText() and not panel.batch_current(old)
        assert not panel.copy_button.isEnabled() and not panel.redo_button.isEnabled()
        assert all(not r['check'].isEnabled() for r in panel.rows)
        assert '仅可查看' in panel.adoption_plan()[1]
        assert len(json.loads(s.batch(old['id'])['request'])['targets'])==10
        APP.clipboard().setText('保留剪贴板');panel.copy_instruction()
        assert APP.clipboard().text()=='保留剪贴板'
        with pytest.raises(ValueError,match='重新准备'):s.instruction(old['id'])
        fresh=s.prepare(track,key,{})
        drain(panel);panel.batches.setCurrentIndex(panel.batches.findData(fresh['id']))
        assert panel.copy_button.isEnabled() and len(panel.rows)==4
        assert panel.batches.count()==2 and panel.batch_current(fresh)
        assert len(json.loads(fresh['request'])['targets'])==4
        revision=ui.detail['draft']['revision']
        with pytest.raises(ValueError):ui.service.keep_images(track,key,revision,[])
        with pytest.raises(ValueError):ui.service.keep_images(track,key,revision,['other-task-slot'])
        assert ui.service.detail(track,key)['draft']['revision']==revision
        # Reordering preserves the new package; the package with removed slots stays stale.
        ui.service.reorder(track,key,revision,selected[::-1])
        assert selected[0] in s.instruction(fresh['id'],[selected[0]],'重做')
        assert '$xhs-app-image-assistant' in s.instruction(fresh['id'])
        ui.reload(key);settle(h);drain(panel)
        assert [slot['id'] for slot in ui.active_slots()]==selected[::-1]
        assert panel.batches.currentData()==fresh['id']
        assert [r['slot'] for r in panel.rows]==selected[::-1]
        assert '仅查看旧结果' not in panel.batches.currentText() and panel.batch_current(fresh)
        assert panel.copy_button.isEnabled() and panel.redo_button.isEnabled()
        assert '未生成' in panel.adoption_plan()[1]
        assert not panel.batch_current(old)
        assert [t['slot_id'] for t in json.loads(s.batch(fresh['id'])['request'])['targets']]==selected
        assert len([slot for slot in ui.detail['slots'] if not slot['active']])==6
        assert all(slot['path'].is_file() for slot in ui.detail['slots'])
        h.navigate('任务编排');ui.content_flow.switch(1);w.resize(1920,1080);w.show();APP.processEvents()
        w.grab().save(str(tmp_path/'current-images.png'))
    finally:settle(h);w.close();h.close_service()
