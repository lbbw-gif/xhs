"""Replay reconnect/completion/declined-image shapes without a real CLI or network."""
import json
import pytest
from test_codex_formal import sample,fake,wait
from test_content_workflow_stages import workspace,finish_images
from test_production_ui import APP
from xhs_assistant.codex_runtime import CodexRuntime,settings,is_transport_notice
from xhs_assistant.codex_jobs import CodexJobs
from xhs_assistant.codex_records_ui import round_view,legacy_input_note
from xhs_assistant.storage import write_json


@pytest.mark.parametrize('mode,expected',[
    ('reconnect_ok','succeeded'),('reconnect_no_newline','succeeded'),
    ('reconnect_needs_input','needs_input'),('needs_input','needs_input'),
    ('reconnect_no_completion','failed'),('reconnect_turn_failed','failed'),
    ('reconnect_unknown_error','failed'),('reconnect_bad_identity','failed'),
    ('reconnect_bad_observations','succeeded'),('reconnect_no_result','failed')])
def test_recovery_requires_valid_terminal_result_and_never_retries(sample,tmp_path,mode,expected):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));jobs.adopt_copy(batch['id'])
    override,generated=fake(tmp_path,mode);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    outcome=[];runner.completed.connect(outcome.append)
    slot=jobs.production.detail(t,key)['slots'][0]['id'];runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0];assert record['state']==expected
    assert len(jobs.rounds(batch['id']))==1 and len(outcome)==1
    assert not (jobs.directory(batch['id'])/'execution.lock').exists()
    assert len(jobs.images(batch['id']))==(1 if expected=='succeeded' else 0)
    if mode=='reconnect_bad_observations':assert jobs.images(batch['id'])[0]['image_review']['state']=='needs_review'
    if expected=='needs_input':
        assert not list(generated.rglob('*.png'))
        assert '未调用图像工具' in record['error'] and json.loads(record['result'])['image_status']=='unavailable'
        directory=jobs.directory(batch['id'])/'rounds/0001-image'
        assert '待补充信息' in round_view(directory)['summary']
    if mode=='reconnect_no_completion':assert '连接中断' in record['error']
    if mode=='reconnect_no_result':assert '没有返回本轮结果文件' in record['error']


def test_declined_redo_stops_queue_preserves_candidates_and_explains_old_failed_record(workspace,tmp_path):
    _,_,_,p=workspace
    p.generate.click();wait(p.runtime);p.confirm_generate.click();finish_images(p)
    batch=p.batch['id'];before=[v['id'] for v in p.jobs.images(batch)]
    for slot in p.slots:p.jobs.select_image(batch,slot['id'],redo=True)
    p.flow.refresh();p.runtime.override,p.runtime.generated_root=fake(tmp_path,'reconnect_needs_input')
    p.redo_images();finish_images(p)
    rounds=p.jobs.rounds(batch);record=rounds[-1]
    assert len(rounds)==4 and record['state']=='needs_input' and not p.queue
    assert [v['id'] for v in p.jobs.images(batch)]==before
    assert '需补充信息' in p.flow.message.text() and 'Reconnecting' not in p.status_label.text()
    p.flow.refresh();assert '未调用图像工具' in p.flow.message.text()
    # Emulate the older app's misclassified process/DB state in this isolated sample.
    old_error='Codex 请求失败（退出码 0）：Reconnecting...'
    p.jobs.db.submit(lambda c:c.execute('UPDATE codex_rounds SET state=?,error=? WHERE id=?',('failed',old_error,record['id']))).result()
    p.jobs.db.submit(lambda c:c.execute('UPDATE codex_batches SET state=?,message=? WHERE id=?',('failed',old_error,batch))).result()
    directory=p.jobs.directory(batch)/f"rounds/{record['ordinal']:04d}-image"
    process=json.loads((directory/'process.json').read_text(encoding='utf-8'));process.update(state='failed',error=old_error)
    write_json(directory/'process.json',process)
    original=(directory/'process.json').read_bytes();p.flow.refresh();APP.processEvents()
    assert legacy_input_note(directory) and '需补充信息' in p.flow.message.text()
    assert '原失败记录保留' in p.flow.message.text() and 'Reconnecting' not in p.status_label.text()
    assert '原记录为失败' in round_view(directory)['summary']
    assert (directory/'process.json').read_bytes()==original and p.jobs.round(record['id'])['state']=='failed'
    assert len(p.jobs.rounds(batch))==4 # Explanation is read-only; no extra request.


def test_only_known_transport_messages_are_recoverable():
    assert is_transport_notice(dict(type='error',message='Reconnecting... 2/5 (stream disconnected before completion: websocket closed by server before response.completed)'))
    assert not is_transport_notice(dict(type='turn.failed',message='Reconnecting... 2/5 (stream disconnected before completion: websocket closed)'))
    assert not is_transport_notice(dict(type='error',message='model_not_found'))
