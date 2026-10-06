from test_skill_jobs_ui import APP, seed, settle, drain
from test_skill_jobs import result
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.skill_jobs import SkillJobs


def test_partial_results_review_failure_and_missing_file(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library
    ui=host.production;panel=ui.skill_workspace
    try:
        track,_,product,_=seed(host,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'spread',5,1))[0]
        ui.reload(key);settle(host)
        service=SkillJobs(host.service);batch=service.prepare(track,key,{})
        result(service,batch);drain(panel);drain(panel)
        attempts=panel.snapshot['attempts'][batch['id']]
        first=next(a for a in attempts if a['slot_id']==panel.rows[0]['slot'])
        second=next(a for a in attempts if a['slot_id']==panel.rows[1]['slot'])
        first['value']['status']='needs_review'
        second['value']['status']='pending';second['value']['output']=None
        panel.signature=None;panel.render();APP.processEvents()
        assert [r['display_status'] for r in panel.rows]==['已生成 · 需复核','待生成']
        assert '已有 AI 图 1 / 2' in panel.rows[0]['overview'].text()
        panel.next_pending();assert panel.card_grid.gallery.currentRow()==1
        second['value']['status']='failed'
        panel.signature=None;panel.render()
        assert panel.rows[1]['thumb'].text().endswith('生成失败')
        second['value']['status']='ready';second['value']['output']='output/missing.png'
        panel.signature=None;panel.render()
        assert panel.rows[1]['display_status']=='文件异常'
        assert '已有 AI 图 1 / 2' in panel.rows[1]['overview'].text()
    finally:window.close();host.close_service()
