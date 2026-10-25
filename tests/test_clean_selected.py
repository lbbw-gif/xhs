from test_skill_jobs import env, result
from test_image_processing import success_runner
from xhs_assistant.image_processing import ImageProcessing, default_settings
from xhs_assistant.importers import ImageInput
from xhs_assistant.library import sha
import pytest
from content_fixtures import reviewed

def test_four_selected_and_single_redo_use_original_ai_assets(env):
    s,t,ds,tmp=env
    d=s.production.detail(t,ds[0])
    s.production.import_images(t,ds[0],d['draft']['revision'],[ImageInput(str(tmp/'reference.png'))]*2)
    b=s.prepare(t,ds[0],{});result(s,b);s.receive(b['id'])
    pairs=[(a['slot_id'],a['attempt']) for a in s.attempts(b['id'])];s.adopt(b['id'],pairs)
    detail=s.production.detail(t,ds[0]);ids=[slot['id'] for slot in detail['slots']]
    assert len(ids)==4
    roots={slot['id']:slot['adopted_version_id'] for slot in detail['slots']}
    reviewed(s.library,t,ds[0],materialize=False)
    processor=ImageProcessing(s.library);exe=tmp/'fake.exe';exe.write_bytes(b'fixture');settings={**default_settings(),'executable':str(exe)}
    jobs=processor.submit_adopted(t,ds[0],detail['draft']['revision'],ids,settings)['jobs']
    assert len(jobs)==4
    originals={j['slot_id']:(j['input_asset'],sha(j['path'])) for j in jobs}
    processor.run(jobs,settings,runner=success_runner)
    current=s.production.detail(t,ds[0])
    assert processor.submit_adopted(t,ds[0],current['draft']['revision'],ids,settings)=={'jobs':[],'skipped':4}
    again=processor.submit_adopted(t,ds[0],current['draft']['revision'],ids[1:2],settings,reuse=False)['jobs']
    assert len(again)==1 and again[0]['slot_id']==ids[1]
    assert (again[0]['input_asset'],sha(again[0]['path']))==originals[ids[1]]
    assert again[0]['parameters']['original_version']==roots[ids[1]]
    assert again[0]['input_version']!=roots[ids[1]]
    processor.run(again,settings,runner=success_runner)
    assert s.library.db.health().result()['integrity']=='ok'

def test_selection_cannot_include_unadopted_reference(env):
    s,t,ds,tmp=env;d=s.production.detail(t,ds[0]);p=ImageProcessing(s.library)
    exe=tmp/'fake.exe';exe.write_bytes(b'fixture');settings={**default_settings(),'executable':str(exe)}
    with pytest.raises(ValueError,match='AI 成品'):
        p.submit_adopted(t,ds[0],d['draft']['revision'],[d['slots'][0]['id']],settings)
    assert not p.jobs(t,ds[0])

def test_cards_default_selection_layout_zoom_and_submission(tmp_path,monkeypatch):
    from test_production_ui import APP,seed,settle
    from xhs_assistant.storage import Runtime
    from xhs_assistant.app import MainWindow
    from xhs_assistant.skill_jobs import SkillJobs
    from PySide6.QtWidgets import QDialog,QLabel
    from PySide6.QtGui import QFont,QFontDatabase
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production;flow=ui.content_flow
    try:
        t,_,product,photos=seed(h,tmp_path)
        key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
        d=ui.service.detail(t,key);ui.service.import_images(t,key,d['draft']['revision'],[ImageInput(p) for p in photos[:2]])
        s=SkillJobs(h.service);b=s.prepare(t,key,{});result(s,b);s.receive(b['id']);s.adopt(b['id'],[(a['slot_id'],1) for a in s.attempts(b['id'])])
        ui.reload(key);settle(h)
        ui.copy.editors['title'].setPlainText('已核对标题');ui.copy.flush()
        reviewed(h.service,t,key,materialize=False)
        h.navigate('任务编排');w.resize(1920,1080);w.show();flow.switch(2)
        for _ in range(8):APP.processEvents()
        cards=flow.clean_cards
        assert len(cards.selected())==4 and cards.columns==4
        assert all(r['picture'].height()>=300 for r in cards.rows), (cards.notice.size(), [r['picture'].size() for r in cards.rows])
        assert flow.primary.text().startswith('处理选中图片（4 张）')
        w.grab().save(str(tmp_path/'clean-four-cards.png'))
        w.resize(1180,800)
        for _ in range(5):APP.processEvents()
        assert cards.columns==2 and len(cards.selected())==4
        assert all(r['card'].width()<=cards.scroll.viewport().width() for r in cards.rows)
        cards.select_all(False);cards.rows[2]['check'].setChecked(True);flow.refresh()
        assert len(cards.selected())==1 and '1 张' in flow.primary.text()
        flow.refresh();assert len(cards.selected())==1
        picture=cards.rows[2]['picture']
        before=photos[0];after=cards.rows[2]['slot']['path']
        picture.set_comparison(before,after)
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt
        QTest.mousePress(picture,Qt.LeftButton);assert picture.current_path==str(before)
        QTest.mouseRelease(picture,Qt.LeftButton);assert picture.current_path==str(after)
        QTest.keyPress(picture,Qt.Key_Space);assert picture.comparing
        picture.clearFocus();APP.processEvents();assert not picture.comparing
        selected=[];monkeypatch.setattr(ui.processing,'settings_dialog',lambda **kw:selected.append(ui.selected_slot()['id']))
        cards.redo(2);assert selected==cards.selected()
        exe=tmp_path/'fake.exe';exe.write_bytes(b'fixture');settings={**default_settings(),'executable':str(exe)}
        monkeypatch.setattr(ImageProcessing,'settings',lambda _:settings)
        submitted=[];monkeypatch.setattr(ui.processing,'begin_queue',lambda service,jobs,settings,skipped=0:submitted.extend(jobs))
        flow.primary.click();settle(h)
        assert len(submitted)==1 and submitted[0]['slot_id']==selected[0]
        assert submitted[0]['parameters']['original_version']==cards.rows[2]['slot']['adopted_version_id']
    finally:settle(h);w.close();h.close_service()
