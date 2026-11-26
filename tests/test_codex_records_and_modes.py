import json
from pathlib import Path
import pytest
from PySide6.QtCore import Qt
from xhs_assistant.codex_runtime import CodexRuntime,CodexJobs,settings
from xhs_assistant.codex_records_ui import round_view
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.content_progress import ContentProgress
from test_production_ui import APP,seed,settle
from test_codex_formal import sample,fake,wait


@pytest.mark.parametrize('mode,passed', [('missing_path',True),('ambiguous',False),('stale',False),('unknown_tool',True)])
def test_missing_image_path_requires_unique_fresh_same_session_file(sample,tmp_path,mode,passed):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));jobs.adopt_copy(batch['id'])
    override,generated=fake(tmp_path,mode);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    slot=jobs.production.detail(t,key)['slots'][0]['id'];runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0]
    assert (record['state']=='succeeded')==passed
    assert bool(jobs.images(batch['id']))==passed
    assert len(jobs.rounds(batch['id']))==1
    directory=jobs.directory(batch['id'])/'rounds/0001-image'
    assert json.loads((directory/'result.json').read_text())['image_status']=='failed' # Raw evidence preserved.
    if passed:
        checked=json.loads((directory/'validated-result.json').read_text(encoding='utf-8'))
        assert checked['image_status']=='generated' and checked['recovery_note']
        assert not ContentProgress(lib).state(t,key)['images'] # Still requires user review.


def test_readable_records_include_actual_input_reply_usage_and_handle_partial_events(tmp_path):
    directory=tmp_path/'rounds/0001-copy';directory.mkdir(parents=True)
    (directory/'prompt.txt').write_text('固定要求\n本轮原文',encoding='utf-8')
    (directory/'request.json').write_text(json.dumps(dict(kind='copy')))
    events=[dict(type='item.completed',item=dict(type='agent_message',text=json.dumps(dict(title='新版标题',body='新版正文'),ensure_ascii=False))),
            dict(type='item.completed',item=dict(type='reasoning',text='SHOULD_NOT_DISPLAY')),
            dict(type='turn.completed',usage=dict(input_tokens=10000,cached_input_tokens=4000,output_tokens=100))]
    (directory/'events.jsonl').write_text('\n'.join(json.dumps(e,ensure_ascii=False) for e in events)+'\n{partial',encoding='utf-8')
    view=round_view(directory)
    assert '固定要求' in view['chat'] and '新版标题' in view['chat']
    assert '40.0%' in view['summary'] and 'SHOULD_NOT_DISPLAY' not in view['chat']



def test_handoff_warnings_only_come_from_validated_strings(tmp_path):
    (tmp_path/'result.json').write_text(json.dumps({'handoff_warnings': [5, '模型伪造告警']}),encoding='utf-8')
    (tmp_path/'process.json').write_text(json.dumps({'state': 'failed', 'error': '本轮失败'}),encoding='utf-8')
    chat = round_view(tmp_path)['chat']
    assert '本轮失败' in chat and '本地图片交接' not in chat

    warnings = {'handoff_warnings': [5, {}, ' ', '已核对文件']}
    (tmp_path/'validated-result.json').write_text(json.dumps(warnings),encoding='utf-8')
    chat = round_view(tmp_path)['chat']
    assert '本地图片交接：\n已核对文件' in chat and '模型伪造告警' not in chat


def test_copy_original_compare_final_new_candidate_and_failed_queue_return_to_idle(tmp_path):
    w=MainWindow(Runtime(tmp_path/'ui'));h=w.library;ui=h.production
    try:
        t,_,product,_=seed(h,tmp_path);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents();p=ui.content_flow.panel
        p.paint();assert p.copy_mode=='original' and p.candidates['body'].isHidden()
        p.runtime.override,p.runtime.generated_root=fake(tmp_path)
        p.generate.click();wait(p.runtime)
        assert p.copy_mode=='compare' and not p.candidates['body'].isHidden()
        p.jobs.adopt_copy(p.batch['id'],p.candidate);ui.copy.switch_task();p.refresh()
        assert p.copy_mode=='final' and p.candidates['body'].isHidden()
        assert p.copy_grid.getItemPosition(p.copy_grid.indexOf(ui.copy.editors['body']))[-1]==2
        # A new candidate after approval opens comparison again, even if values match.
        p.generate.click();wait(p.runtime)
        assert p.copy_mode=='compare'
        p.queue=['a','b'];p.completed(dict(state='failed',kind='image',batch_id=p.batch['id'],error='模拟失败'))
        assert not p.queue and p.generate.isEnabled() and not p.stop_button.isEnabled()
        assert '正在处理' not in p.status_label.text()
    finally:w.close();h.close_service()
