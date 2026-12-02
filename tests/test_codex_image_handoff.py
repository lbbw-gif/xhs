import json
from pathlib import Path
import pytest
from PySide6.QtWidgets import QPushButton, QMessageBox
from xhs_assistant.codex_jobs import CodexJobs
from xhs_assistant.codex_queue import CodexQueue
from xhs_assistant.codex_runtime import CodexRuntime,settings
from xhs_assistant.codex_image_handoff import receive
from xhs_assistant.content_progress import ContentProgress
from test_codex_formal import sample,fake,wait
from test_codex_queue import notes, pump
from test_production_ui import APP, settle
from test_content_workflow_stages import workspace, finish_images


def setup(sample,tmp_path,mode='ok'):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));jobs.adopt_copy(batch['id'])
    override,generated=fake(tmp_path,mode)
    runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    slot=jobs.production.detail(t,key)['slots'][0]['id']
    return lib,t,key,jobs,batch,runner,slot


@pytest.mark.parametrize('mode',['wrong_path','foreign_path','missing_path','no_tool','unknown_tool','missing_review'])
def test_actual_files_not_model_path_are_the_handoff_authority(sample,tmp_path,mode):
    lib,t,key,jobs,batch,runner,slot=setup(sample,tmp_path,mode)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0];assert record['state']=='succeeded',record['error']
    root=jobs.directory(batch['id']);directory=root/'rounds/0001-image'
    raw=json.loads((directory/'result.json').read_text(encoding='utf-8'))
    checked=json.loads(record['result']);receipt=json.loads((directory/'image-receipt.json').read_text(encoding='utf-8'))
    manifest=json.loads((root/'image-result.json').read_text(encoding='utf-8'))
    entry=manifest['items'][0]['attempts'][0]
    assert receipt['declared_image_path']==raw['image_path']
    assert entry['output'].startswith('output/'+slot) and entry['width']==96 and entry['height']==128 and entry['format']=='PNG'
    assert receipt['session_id']==batch['session_id'] or receipt['session_id']==jobs.batch(batch['id'])['session_id']
    assert checked['image_path']!=raw['image_path'] or mode in ('no_tool','missing_review')
    assert manifest['state']=='awaiting_review' and len(jobs.images(batch['id']))==1
    assert not ContentProgress(lib).state(t,key)['images']
    if mode=='missing_review':assert entry['status']=='ready' and not entry['issues']


def test_old_declared_file_is_ignored_and_attempt_history_is_append_only(sample,tmp_path):
    lib,t,key,jobs,batch,runner,slot=setup(sample,tmp_path)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    root=jobs.directory(batch['id']);first=json.loads((root/'image-result.json').read_text(encoding='utf-8'))['items'][0]['attempts'][0]
    original=(root/first['output']).read_bytes()
    runner.override,_=fake(tmp_path,'old_path');runner.start(batch['id'],'image',slot=slot);wait(runner)
    second=jobs.rounds(batch['id'])[-1];assert second['state']=='succeeded',second['error']
    attempts=json.loads((root/'image-result.json').read_text(encoding='utf-8'))['items'][0]['attempts']
    assert len(attempts)==2 and attempts[0]==first and attempts[1]['attempt']==2
    assert attempts[1]['output']!=first['output'] and (root/first['output']).read_bytes()==original
    checked=json.loads(second['result']);raw=json.loads((root/'rounds/0002-image/result.json').read_text(encoding='utf-8'))
    assert checked['image_path']!=raw['image_path'] and 'recovery_note' in checked


@pytest.mark.parametrize('mode',['ambiguous','stale','invalid_image','identity','round_ambiguous','round_wrong_slot','round_wrong_path'])
def test_ambiguous_old_corrupt_or_wrong_identity_never_publish_candidates(sample,tmp_path,mode):
    _,_,_,jobs,batch,runner,slot=setup(sample,tmp_path,mode)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    assert jobs.rounds(batch['id'])[0]['state']=='failed'
    assert not jobs.images(batch['id']) and not (jobs.directory(batch['id'])/'image-result.json').exists()
    assert len(jobs.rounds(batch['id']))==1


@pytest.mark.parametrize('mode',['round_previous','round_null_path'])
def test_stale_round_number_accepts_only_the_current_image(sample,tmp_path,mode):
    _,_,_,jobs,batch,runner,slot=setup(sample,tmp_path)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    runner.override,_=fake(tmp_path,mode)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    first,second=jobs.rounds(batch['id'])
    assert second['state']=='succeeded',second['error']
    root=jobs.directory(batch['id'])
    raw=json.loads((root/'rounds/0002-image/result.json').read_text(encoding='utf-8'))
    checked=json.loads(second['result'])
    assert raw['round_id']==checked['reported_round_id']==first['id']
    if mode=='round_null_path':
        assert raw['image_path'] is None and Path(checked['saved_image']).is_file()
    assert checked['round_id']==second['id'] and any('轮次编号有误' in warning for warning in checked['handoff_warnings'])
    assert len(jobs.images(batch['id']))==2


def test_existing_wrong_round_can_be_recovered_without_a_new_request(sample,tmp_path):
    _,_,_,jobs,batch,runner,slot=setup(sample,tmp_path,'round_incomplete_null_path')
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0]
    assert record['state']=='failed' and 'round_id' in record['error']
    directory=jobs.directory(batch['id'])/'rounds/0001-image'
    with (directory/'events.jsonl').open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(dict(type='turn.completed'))+'\n')
    runner.override=lambda *args:pytest.fail('Local recovery cannot generate')
    assert runner.recover_handoff(record['id'])
    assert jobs.round(record['id'])==record
    assert len(jobs.images(batch['id']))==1 and jobs.images(batch['id'])[0]['image_review'] is None


def test_manifest_write_failure_resumes_local_receipt_without_generator_and_without_rewriting_old_failure(sample,tmp_path,monkeypatch):
    lib,t,key,jobs,batch,runner,slot=setup(sample,tmp_path)
    import xhs_assistant.codex_image_handoff as handoff
    original=handoff.write_json
    def fail(path,value):
        if path.name=='image-result.json':raise OSError('simulated disk error')
        return original(path,value)
    monkeypatch.setattr(handoff,'write_json',fail)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0];assert record['state']=='failed'
    directory=jobs.directory(batch['id'])/'rounds/0001-image';before=(directory/'process.json').read_bytes()
    assert (directory/'image-receipt.json').exists() and jobs.pending_handoff(batch['id'])
    with pytest.raises(ValueError,match='尚未完成交接'):runner.start(batch['id'],'image',slot=slot)
    assert len(jobs.rounds(batch['id']))==1
    monkeypatch.setattr(handoff,'write_json',original)
    for path in runner.generated_root.rglob('*.png'):path.unlink() # Local durable receipt must suffice after cache cleanup.
    runner.override=lambda *args:pytest.fail('Recovery must not invoke a generator')
    candidate=runner.recover_handoff(record['id']);assert candidate
    assert runner.recover_handoff(record['id'])==candidate
    assert len(jobs.images(batch['id']))==1 and jobs.images(batch['id'])[0]['image_review'] is None
    assert jobs.round(record['id'])==record and (directory/'process.json').read_bytes()==before
    assert json.loads((directory/'handoff-recovery.json').read_text(encoding='utf-8'))['ai_requests']==0
    assert not jobs.pending_handoff(batch['id']) and not ContentProgress(lib).state(t,key)['images']


@pytest.mark.parametrize('retry_before_recovery', [False, True])
def test_queue_retry_skips_recovered_image(sample, tmp_path, monkeypatch, retry_before_recovery):
    library, track, _, jobs, batch, runner, _ = setup(sample, tmp_path)
    import xhs_assistant.codex_image_handoff as handoff
    write_json = handoff.write_json

    def fail_manifest(path, value):
        if path.name == 'image-result.json':
            raise OSError('simulated disk error')
        write_json(path, value)

    queue = CodexQueue(runner, None)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(handoff, 'write_json', fail_manifest)
            assert queue.submit(jobs.production.list_drafts(track), 'image', []) == (1, 1)
            pump(lambda: not queue.pending)
        item, = queue.items
        record, = jobs.rounds(batch['id'])
        assert item['state'] == 'failed' and jobs.pending_handoff(batch['id'])

        if retry_before_recovery:
            assert queue.retry_failed([item['id']]) == 1
            pump(lambda: not queue.enabled)
            assert item['state'] == 'succeeded'
        candidate = runner.recover_handoff(record['id'])
        if not retry_before_recovery:
            assert queue.retry_failed([item['id']]) == 0
        assert item['state'] == 'succeeded' and item['done'] == 1
        assert jobs.rounds(batch['id']) == [record]
        assert jobs.choices(batch['id'])[0]['selected_id'] == candidate
    finally:
        queue.shutdown()



@pytest.mark.parametrize('damage',['file','receipt_identity','manifest_path'])
def test_consumer_rechecks_every_published_file_and_receipt(sample,tmp_path,damage):
    _,_,_,jobs,batch,runner,slot=setup(sample,tmp_path)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0];result=json.loads(record['result']);root=jobs.directory(batch['id'])
    if damage=='file':Path(result['saved_image']).write_bytes(b'broken')
    elif damage=='receipt_identity':
        path=root/result['image_receipt'];value=json.loads(path.read_text(encoding='utf-8'));value['round_id']='wrong';path.write_text(json.dumps(value),encoding='utf-8')
    else:
        path=root/'image-result.json';value=json.loads(path.read_text(encoding='utf-8'));value['items'][0]['attempts'][0]['output']='../elsewhere.png';path.write_text(json.dumps(value),encoding='utf-8')
    with pytest.raises((ValueError,OSError)):receive(jobs,record,result)


def test_old_failed_round_without_receipt_can_be_recovered_read_only_then_received(sample,tmp_path):
    _,_,_,jobs,batch,runner,slot=setup(sample,tmp_path,'wrong_path')
    # Emulate a previous app rejecting a typo before publication, while leaving the real file.
    import xhs_assistant.codex_image_handoff as handoff
    real_collect=handoff.collect
    handoff.collect=lambda *args, **kw:(_ for _ in ()).throw(ValueError('legacy typo rejection'))
    try:runner.start(batch['id'],'image',slot=slot);wait(runner)
    finally:handoff.collect=real_collect
    record=jobs.rounds(batch['id'])[0];assert record['state']=='failed'
    directory=jobs.directory(batch['id'])/'rounds/0001-image'
    (directory/'image-checkpoint.json').unlink() # Old versions did not save this file.
    # The fake CLI normally omits completion; add the public terminal event this old valid run had.
    with (directory/'events.jsonl').open('a',encoding='utf-8') as stream:stream.write(json.dumps(dict(type='turn.completed'))+'\n')
    runner.override=lambda *args:pytest.fail('No new request allowed')
    runner.recover_handoff(record['id'])
    assert len(jobs.images(batch['id']))==1 and jobs.round(record['id'])==record


def test_image_recovery_button_restores_candidate_and_keeps_double_review_gate(workspace,monkeypatch):
    _,_,ui,p=workspace
    p.generate.click();wait(p.runtime)
    import xhs_assistant.codex_image_handoff as handoff
    original=handoff.write_json
    def fail(path,value):
        if path.name=='image-result.json':raise OSError('simulated publication failure')
        return original(path,value)
    monkeypatch.setattr(handoff,'write_json',fail)
    p.confirm_generate.click();wait(p.runtime)
    assert not p.queue and not p.jobs.images(p.batch['id'])
    monkeypatch.setattr(handoff,'write_json',original)
    p.runtime.override=lambda *args:pytest.fail('Local recovery cannot generate')
    assert not p.recover_image.isHidden() and p.recover_image.isEnabled()
    p.recover_image.click();APP.processEvents()
    assert len(p.jobs.images(p.batch['id']))==1
    assert p.recover_image.isHidden() and '已自动恢复 1 张' in p.status_label.text()
    assert len(p.jobs.rounds(p.batch['id']))==2 and not p.flow.primary.isEnabled()


@pytest.mark.parametrize('changed_copy', [False, True])
def test_shared_session_recovers_or_offers_inline_resolution(workspace, monkeypatch, changed_copy):
    window, host, ui, panel = workspace
    from xhs_assistant import codex_image_handoff as handoff

    track, blocker = ui.copy.track, ui.copy.key
    panel.confirm_current_copy()
    title = ui.copy.values()['title']
    other, = notes(panel.jobs, track, 1)
    original = handoff.write_json

    def fail_manifest(path, value):
        if path.name == 'image-result.json':
            raise OSError('simulated publication failure')
        original(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(handoff, 'write_json', fail_manifest)
        panel.generate_images()
        wait(panel.runtime)
    batch = panel.batch['id']
    assert panel.pending_image and panel.runtime.pending_handoff(batch)
    assert panel.recover_image.objectName() == 'flowPrimary'
    assert panel.recover_image.isEnabled() and not panel.recover_image.isHidden()
    assert not panel.confirm_generate.isEnabled()

    if changed_copy:
        ui.copy.editors['body'].setPlainText('修改后的正文')
        assert ui.copy.flush()
    queue = panel.bulk
    assert queue.submit([other], 'bundle', ['title']) == (1, 2)
    pump(lambda: not queue.enabled)
    item, = queue.items
    if changed_copy:
        assert item['state'] == 'waiting' and title in item['error']
        assert (item['blocker_track'], item['blocker_draft']) == (track, blocker)
        ui.reload(other['id'])
        settle(host)
        assert panel.key == other['id']
        assert panel.recover_image.text() == '去处理该篇' and panel.recover_image.isVisible()
        assert panel.ignore_image.isHidden() and '同会话另一篇' in panel.status_label.text()
        dialog = panel.flow.pipeline_bar.show_details(0)
        cell = dialog.tables[0].cellWidget(0, 5)
        assert any(button.text() == '去处理' for button in cell.findChildren(QPushButton))
        dialog.close()
        panel.recover_image.click()
        settle(host)
        assert panel.key == blocker and '有旧图未能自动恢复' in panel.status_label.text()
        assert panel.recover_image.text() == '重试恢复' and panel.ignore_image.isVisible()
        for width, height in [(1180, 800), (1440, 900)]:
            window.resize(width, height)
            APP.processEvents()
            assert panel.status_label.toolTip() == panel.status_label.text()
            assert panel.status_label.geometry().right() < panel.recover_image.geometry().left()
            assert panel.recover_image.geometry().right() < panel.ignore_image.geometry().left()
            assert panel.ignore_image.mapTo(window, panel.ignore_image.rect().topRight()).x() < width
            assert [b for b in window.findChildren(QPushButton, 'flowPrimary') if b.isVisible()] == [panel.recover_image]
        monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.Yes)
        panel.ignore_image.click()
        assert panel.ignore_image.isHidden() and panel.recover_image.isHidden()
        assert not panel.jobs.images(batch)
        pump(lambda: not queue.pending)
        panel.confirm_current_copy()
        panel.generate_images()
        finish_images(panel)
        assert len(panel.jobs.images(batch)) == len(panel.slots)
        assert len(panel.jobs.rounds(batch)) == 1 + len(panel.slots)
    else:
        assert len(panel.jobs.images(batch)) == 1
        assert len(panel.jobs.rounds(batch)) == 1
    assert item['state'] == 'succeeded' and 'blocker_draft' not in item
    assert not panel.runtime.pending_handoff(batch)


@pytest.mark.parametrize('damage', ['exit_code', 'result', 'completion'])
def test_incomplete_legacy_image_does_not_block(sample, tmp_path, monkeypatch, damage):
    _, _, _, jobs, batch, runner, slot = setup(sample, tmp_path, 'wrong_path')
    from xhs_assistant import codex_image_handoff as handoff
    with monkeypatch.context() as patch:
        patch.setattr(handoff, 'collect', lambda *args, **kw: (_ for _ in ()).throw(ValueError('旧版路径错误')))
        runner.start(batch['id'], 'image', slot=slot)
        wait(runner)
    directory = jobs.directory(batch['id'])/'rounds/0001-image'
    events = directory/'events.jsonl'
    with events.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(type='turn.completed'))+'\n')
    assert runner.pending_handoff(batch['id'])
    if damage == 'exit_code':
        path = directory/'process.json'
        value = json.loads(path.read_text(encoding='utf-8'))
        path.write_text(json.dumps(dict(value, exit_code=1)), encoding='utf-8')
    elif damage == 'result':
        (directory/'result.json').unlink()
    else:
        events.write_text('\n'.join(line for line in events.read_text(encoding='utf-8').splitlines()
                                    if 'turn.completed' not in line), encoding='utf-8')
    assert runner.pending_handoff(batch['id']) is None
    assert not jobs.images(batch['id']) and not (directory/'image-receipt.json').exists()


def test_enqueue_retries_local_audit_without_duplicate_generation(sample, tmp_path, monkeypatch):
    _, track, _, jobs, batch, runner, slot = setup(sample, tmp_path)
    from xhs_assistant import codex_image_handoff as handoff, storage

    def fail_manifest(path, value):
        if path.name == 'image-result.json':
            raise OSError('模拟写入失败')
        storage.write_json(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(handoff, 'write_json', fail_manifest)
        runner.start(batch['id'], 'image', slot=slot)
        wait(runner)
    runner.override = lambda *args: pytest.fail('本地恢复不应启动生成')
    record, = jobs.rounds(batch['id'])
    write_json = storage.write_json

    def fail_audit(path, value):
        if path.name == 'handoff-recovery.json':
            raise OSError('模拟恢复记录写入失败')
        write_json(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(storage, 'write_json', fail_audit)
        outcome = runner.auto_recover_pending(batch['id'])
        assert outcome['pending']['id'] == record['id'] and not jobs.images(batch['id'])
    queue = CodexQueue(runner, None)
    try:
        assert queue.submit(jobs.production.list_drafts(track), 'image', []) == (0, 0)
        assert jobs.rounds(batch['id']) == [record] and len(jobs.images(batch['id'])) == 1
        assert runner.auto_recover_pending(batch['id'])['recovered'] == 0
    finally:
        queue.shutdown()
