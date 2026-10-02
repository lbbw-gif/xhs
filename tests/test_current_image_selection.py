import json
import pytest
from PySide6.QtGui import QFont, QFontDatabase
from test_production_ui import APP, seed, settle
from test_skill_jobs_ui import drain
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.importers import ImageInput


def test_selected_images_hide_old_batches_without_extra_selection(tmp_path, monkeypatch):
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production;panel=ui.skill_workspace
    try:
        track,_,product,photos=seed(h,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        detail=ui.service.detail(track,key)
        ui.service.import_images(track,key,detail['draft']['revision'],[ImageInput(photos[i%3]) for i in range(8)])
        ui.reload(key);settle(h);ui.content_flow.switch(1)
        s=SkillJobs(h.service);old=s.prepare(track,key,{})
        drain(panel);drain(panel)
        assert len(panel.rows)==10 and panel.copy_button.isEnabled()
        assert all('keep' not in r and r['check'].isHidden() for r in panel.rows)
        assert not hasattr(panel,'history_view')
        selected=[r['slot'] for r in panel.rows[:4]]
        # Image management changes the selected source set; the AI page just follows it.
        ui.service.keep_images(track,key,ui.detail['draft']['revision'],selected)
        ui.reload(key);settle(h);drain(panel)
        assert [slot['id'] for slot in ui.active_slots()]==selected
        assert len(panel.rows)==4 and not panel.copy_button.isEnabled()
        assert panel.batches.count()==0
        assert len(json.loads(s.batch(old['id'])['request'])['targets'])==10
        APP.clipboard().setText('保留剪贴板');panel.copy_instruction()
        assert APP.clipboard().text()=='保留剪贴板'
        with pytest.raises(ValueError,match='重新准备'):s.instruction(old['id'])
        fresh=s.prepare(track,key,{})
        drain(panel);panel.batches.setCurrentIndex(panel.batches.findData(fresh['id']))
        assert panel.copy_button.isEnabled() and len(panel.rows)==4
        assert len(json.loads(fresh['request'])['targets'])==4
        revision=ui.detail['draft']['revision']
        with pytest.raises(ValueError):ui.service.keep_images(track,key,revision,[])
        with pytest.raises(ValueError):ui.service.keep_images(track,key,revision,['other-task-slot'])
        assert ui.service.detail(track,key)['draft']['revision']==revision
        # Reordering invalidates both normal and redo instructions.
        ui.service.reorder(track,key,revision,selected[::-1])
        with pytest.raises(ValueError,match='重新准备'):s.instruction(fresh['id'],[selected[0]],'重做')
        ui.reload(key);settle(h);drain(panel)
        assert [r['slot'] for r in panel.rows]==selected[::-1]
        assert len([slot for slot in ui.detail['slots'] if not slot['active']])==6
        assert all(slot['path'].is_file() for slot in ui.detail['slots'])
        h.navigate('任务编排');ui.content_flow.switch(1);w.resize(1920,1080);w.show();APP.processEvents()
        w.grab().save(str(tmp_path/'current-images.png'))
    finally:settle(h);w.close();h.close_service()
