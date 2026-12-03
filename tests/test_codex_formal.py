import json
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library,sha
from xhs_assistant.production import Production
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.codex_jobs import CodexJobs
from xhs_assistant.codex_runtime import CodexRuntime,command,settings
from xhs_assistant.importers import Candidate,ImageInput

from test_production_ui import APP,settle,seed


@pytest.fixture
def sample(tmp_path):
    runtime=Runtime(tmp_path/'data');lib=Library(runtime);p=Production(lib)
    t=lib.save_track('测试');path=tmp_path/'product.png';Image.new('RGB',(80,100),'red').save(path)
    product=lib.save_product(t,'demo',name='测试耳饰',images=[ImageInput(str(path))])
    lib.import_items(t,[Candidate('note','n','原标题','原正文','原话题',images=[ImageInput(str(path))],source_key='n',fingerprint='1')])
    key=p.create_plan(p.preview(t,product,'boost',None,1))[0]
    yield runtime,lib,t,key
    runtime.close()


def fake(tmp_path,mode='ok'):
    """Explicit test-only QProcess adapter; no CLI, network, or authentication."""
    generated=tmp_path/'generated'
    script=tmp_path/('fake-'+mode+'.py')
    script.write_text('''import json,sys,time
from pathlib import Path
from PIL import Image
d=Path(sys.argv[1]);root=Path(sys.argv[2]);mode=sys.argv[3]
request=json.loads((d/'request.json').read_text(encoding='utf-8'))
session=sys.argv[4] if sys.argv[4]!='None' else '11111111-1111-4111-8111-111111111111'
print(json.dumps(dict(type='thread.started',thread_id=session)),flush=True)
if mode.startswith('reconnect'):
    print(json.dumps(dict(type='error',message='Reconnecting... 2/5 (stream disconnected before completion: websocket closed by server before response.completed)')),flush=True)
    print(json.dumps(dict(type='item.completed',item=dict(type='error',message='Falling back from WebSockets to HTTPS transport. stream disconnected before completion: websocket closed by server before response.completed'))),flush=True)
if mode=='reconnect_turn_failed':print(json.dumps(dict(type='turn.failed',error=dict(message='terminal failure'))),flush=True)
if mode=='reconnect_unknown_error':print(json.dumps(dict(type='error',message='unexpected terminal failure')),flush=True)
if mode=='hang':time.sleep(30)
if mode=='hold_image' and request['kind']=='image':
    while not (root/'continue-image').exists():time.sleep(.02)
if mode=='exit':sys.exit(4)
if mode=='model_error':
    error=dict(type='error',status=400,error=dict(type='invalid_request_error',message="The 'gpt-6.1-luna' model is not supported when using Codex with a ChatGPT account.",code='model_not_found'))
    print(json.dumps(dict(type='error',message=json.dumps(error))),flush=True)
    print(json.dumps(dict(type='turn.failed',error=dict(message=json.dumps(error)))),flush=True)
    sys.exit(1)
v=dict(request['values'])
if request['kind']=='copy':
    v.update(request.get('candidate') or {})
    for field in request['fields']:v[field]=('反馈已修改' if request['feedback'] else '候选')+field
r={k:request[k] for k in ('batch_id','round_id','request_sha256','kind','slot_id')}
r.update(v,feedback_applied=request['feedback'],image_status='not_requested',image_path=None,image_tool=None,image_error=None)
if request['kind']!='image':r['visual_observations']=['synthetic fixture']*(len(request['references'])+bool(request['target']))
if mode=='merged_observations':r['visual_observations']=['商品和佩戴参考合并说明','目标图说明']
if mode=='blank_observation':r['visual_observations'][0]=' '
if mode=='extra_observation':r['visual_observations'].append('多余说明')
if request['kind']=='image' and mode not in ('needs_input','reconnect_needs_input'):
    path=root/session/(request['round_id']+'.png');path.parent.mkdir(parents=True,exist_ok=True)
    Image.new('RGB',(96,128),(['blue','orange','purple','cyan'][request['round_no']%4] if mode=='variant' else 'blue')).save(path)
    r.update(image_status='generated',image_path=str(path.resolve()),image_tool='synthetic-test')
    if mode=='review_problem':r['image_review']=dict(state='needs_review',target_count=1,expected_count=1,result_count=2)
if request['kind']=='image' and mode in ('needs_input','reconnect_needs_input'):
    r.update(image_status='unavailable',image_error='未调用图像工具：六件大珍珠的原位置存在挤叠风险，请补充可靠尺寸或佩戴位置依据。')
if mode=='reconnect_bad_identity':r['batch_id']='wrong'
if mode=='reconnect_bad_observations':r['visual_observations']=[]
if mode=='identity':r['batch_id']='wrong'
if request['kind']=='image' and mode in ('missing_path','ambiguous','stale','unknown_tool'):
    r.update(image_status='failed',image_path=None,image_tool='image_gen.imagegen',image_error='工具未回传路径')
    if mode=='ambiguous':Image.new('RGB',(96,128),'red').save(path.with_name('other.png'))
    if mode=='stale':
        import os
        os.utime(path,(1,1))
    if mode=='unknown_tool':r['image_tool']='unrelated'
if request['kind']=='image':
    if mode=='wrong_path':r['image_path']=str(path.with_name('typo.png').resolve())
    if mode=='old_path':r['image_path']=str(next(p for p in path.parent.glob('*.png') if p!=path))
    if mode=='foreign_path':r['image_path']='Z:/should-not-be-read/elsewhere.png'
    if mode=='no_tool':r['image_tool']=None
    if mode=='invalid_image':path.write_bytes(b'not an image')
if request['kind']=='image' and mode.startswith('round_'):
    previous=d.parent/(f'{request["round_no"]-1:04d}-image')/'request.json'
    r['round_id']=json.loads(previous.read_text(encoding='utf-8'))['round_id'] if previous.is_file() else 'old-round'
    if mode=='round_wrong_slot':r['slot_id']='wrong'
    if mode=='round_wrong_path':r['image_path']=str(path.with_name('other.png').resolve())
    if 'null_path' in mode:r['image_path']=None
    if mode=='round_ambiguous':Image.new('RGB',(96,128),'red').save(path.with_name('other.png'))
    if not mode.startswith('round_incomplete'):print(json.dumps(dict(type='turn.completed')),flush=True)
if mode!='reconnect_no_result':(d/'result.json').write_text(json.dumps(r),encoding='utf-8')
if mode.startswith('reconnect') and mode!='reconnect_no_completion':
    print(json.dumps(dict(type='turn.completed',usage=dict(input_tokens=100,output_tokens=10))),end='' if mode=='reconnect_no_newline' else '\\n',flush=True)
''',encoding='utf-8')
    return (lambda args,d,p,s:[sys.executable,str(script),str(d),str(generated),mode,str(s)]),generated


def wait(runtime):
    deadline=time.monotonic()+8
    while runtime.running and time.monotonic()<deadline:APP.processEvents();time.sleep(.01)
    APP.processEvents();assert not runtime.running


def result(job,record,**values):
    request=json.loads(record['request'])
    return dict(batch_id=record['batch_id'],round_id=record['id'],request_sha256=record['request_sha'],
                kind=record['kind'],slot_id=record['slot_id'],image_status='not_requested',**request['values'])|values


def test_same_session_feedback_restart_image_and_backup(sample,tmp_path):
    runtime,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    override,generated=fake(tmp_path)
    runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'copy');wait(runner)
    copy=jobs.copies(batch['id'])[0];assert json.loads(copy['values_json'])['title']=='候选title'
    assert json.loads(jobs.rounds(batch['id'])[0]['request'])['feedback']==''
    session=jobs.batch(batch['id'])['session_id'];assert session
    runner.start(batch['id'],'copy',feedback='更口语',candidate=json.loads(copy['values_json']));wait(runner)
    second=jobs.copies(batch['id'])[0];assert '反馈' in json.loads(second['values_json'])['title']
    assert jobs.batch(batch['id'])['session_id']==session
    assert not generated.exists() # Text stage cannot create images.
    runner.shutdown();root=runtime.root;runtime.close()
    reopened=Runtime(root)
    try:
        lib=Library(reopened);jobs=CodexJobs(lib);assert len(jobs.rounds(batch['id']))==2
        assert jobs.batch(batch['id'])['session_id']==session
        runner=CodexRuntime(lib,command_override=override,generated_root=generated)
        slot=Production(lib).detail(t,key)['slots'][0]['id']
        with pytest.raises(ValueError,match='文案'):runner.start(batch['id'],'image',slot=slot)
        jobs.adopt_copy(batch['id'],second['id'])
        runner.start(batch['id'],'image',slot=slot);wait(runner)
        assert jobs.rounds(batch['id'])[-1]['state']=='succeeded'
        image=jobs.images(batch['id'])[0];assert sha(lib.root/image['path'])==image['sha256']
        assert ContentProgress(lib).state(t,key)['copy'] and not ContentProgress(lib).state(t,key)['images']
        jobs.adopt_images(batch['id']);ContentProgress(lib).require_reviewed(t,key)
        archive=tmp_path/'backup.zip';lib.backup(archive);Library.restore(archive,tmp_path/'restored')
        restored=Runtime(tmp_path/'restored')
        try:
            copied=Library(restored);assert CodexJobs(copied).batch(batch['id'])['session_id']==session
            ContentProgress(copied).require_reviewed(t,key)
            assert (copied.root/'codex-jobs'/batch['id']/'rounds/0003-image/events.jsonl').is_file()
        finally:restored.close()
        jobs.select_image(batch['id'],slot,redo=True)
        with pytest.raises(ValueError,match='全部当前图片'):ContentProgress(lib).require_reviewed(t,key)
    finally:reopened.close()


@pytest.mark.parametrize('mode',['exit','identity','hang'])
def test_fail_stop_timeout_no_retry(sample,tmp_path,mode):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    override,generated=fake(tmp_path,mode);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'copy')
    if mode=='hang':
        runner.limit=.1
    wait(runner)
    assert len(jobs.rounds(batch['id']))==1 and jobs.rounds(batch['id'])[0]['state'] in ('failed','stopped')
    assert not jobs.copies(batch['id']) and not runner.timer.isActive()
    assert not (jobs.directory(batch['id'])/'execution.lock').exists()


def test_explicit_stop_and_failed_start_release_owned_process(sample,tmp_path):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    override,generated=fake(tmp_path,'hang');runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'copy');APP.processEvents();runner.stop();wait(runner)
    assert jobs.rounds(batch['id'])[-1]['state']=='stopped'
    runner.override=lambda *args:[str(tmp_path/'missing-owned-test.exe')]
    runner.start(batch['id'],'copy');wait(runner)
    assert len(jobs.rounds(batch['id']))==2 and jobs.rounds(batch['id'])[-1]['state']=='stopped'
    assert not jobs.copies(batch['id'])


def test_cleanup_lineage_and_reapproval_do_not_restore_preclean_image(sample,tmp_path):
    from test_image_processing import success_runner
    from xhs_assistant.image_processing import ImageProcessing,default_settings
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    override,generated=fake(tmp_path);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'copy');wait(runner);jobs.adopt_copy(batch['id'],jobs.copies(batch['id'])[0]['id'])
    slot=Production(lib).detail(t,key)['slots'][0]['id']
    runner.start(batch['id'],'image',slot=slot);wait(runner);jobs.adopt_images(batch['id'])
    processor=ImageProcessing(lib);exe=tmp_path/'engine.exe';exe.write_bytes(b'fixture');config={**default_settings(),'executable':str(exe)}
    detail=Production(lib).detail(t,key)
    queued=processor.submit_adopted(t,key,detail['draft']['revision'],[slot],config)['jobs'];processor.run(queued,config,runner=success_runner)
    cleaned=Production(lib).detail(t,key)['slots'][0]['adopted_version_id']
    ContentProgress(lib).require_clean(t,key)
    jobs.adopt_images(batch['id']);ContentProgress(lib).require_clean(t,key)
    assert Production(lib).detail(t,key)['slots'][0]['adopted_version_id']==cleaned
    candidate=jobs.copies(batch['id'])[0];values=json.loads(candidate['values_json']);values['body']='新反馈'
    jobs.save_copy(candidate['id'],candidate['revision'],values)
    assert not ContentProgress(lib).state(t,key)['copy']


@pytest.mark.parametrize('fault',['terminal_state','process_log','startup_state'])
def test_storage_faults_still_release_process_and_execution_lock(sample,tmp_path,monkeypatch,fault):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    override,generated=fake(tmp_path);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    outcomes=[];runner.completed.connect(outcomes.append)
    def fail(*args,**kwargs):raise OSError('synthetic storage failure')
    if fault=='terminal_state':monkeypatch.setattr(runner.jobs,'finish_round',fail)
    elif fault=='startup_state':
        monkeypatch.setattr(runner.jobs,'mark_running',fail);monkeypatch.setattr(runner.jobs,'finish_round',fail)
    else:
        import xhs_assistant.codex_runtime as module
        original=module.write_json
        def write(path,value):
            if Path(path).name=='process.json':fail()
            return original(path,value)
        monkeypatch.setattr(module,'write_json',write)
    if fault=='startup_state':
        with pytest.raises(OSError):runner.start(batch['id'],'copy')
    else:
        runner.start(batch['id'],'copy');wait(runner)
        assert outcomes[-1]['state'] in ('logging_error','storage_error')
    assert not runner.running and runner.process is None and not runner.timer.isActive()
    assert not (jobs.directory(batch['id'])/'execution.lock').exists()


def test_current_changes_empty_scope_late_result_and_offline_gate(sample,tmp_path):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    runner=CodexRuntime(lib)
    with pytest.raises(ValueError,match='离线'):runner.start(batch['id'],'copy')
    with pytest.raises(ValueError,match='字段'):jobs.start_round(batch['id'],'copy',fields=[])
    turn=jobs.start_round(batch['id'],'copy')
    with pytest.raises(ValueError,match='Codex'):Production(lib).delete_tasks(t,[key])
    with pytest.raises(ValueError,match='Codex'):lib.backup(tmp_path/'running.zip')
    Copywriting(lib).save(t,key,1,dict(title='手动新标题'))
    with pytest.raises(ValueError,match='文案已变化'):jobs.finish_round(turn['id'],result(jobs,turn))
    jobs.finish_round(turn['id'],error='stopped',state='stopped')
    with pytest.raises(ValueError,match='迟到'):jobs.finish_round(turn['id'],result(jobs,turn))
    assert not jobs.copies(batch['id'])


@pytest.mark.parametrize('legacy', [False, True])
def test_adoption_uses_selected_round_revision(sample, legacy):
    _, library, track, draft = sample
    jobs = CodexJobs(library)
    batch = jobs.prepare(track, draft, settings(library))['id']
    old_round = jobs.start_round(batch, 'copy', fields=['title'])
    jobs.finish_round(old_round['id'], result(jobs, old_round, title='旧标题候选'))
    old = jobs.copies(batch)[0]['id']
    if legacy:
        request = json.loads(old_round['request'])
        del request['copy_revision']
        library.db.submit(lambda c: c.execute('UPDATE codex_rounds SET request=? WHERE id=?',
            (json.dumps(request), old_round['id']))).result()
    copy = Copywriting(library)
    copy.save(track, draft, 1, {'body': '保留的手改正文'})
    fresh_round = jobs.start_round(batch, 'copy', fields=['title'])
    jobs.finish_round(fresh_round['id'], result(jobs, fresh_round, title='新标题候选'))
    fresh = jobs.copies(batch)[0]
    with pytest.raises(ValueError, match='生成候选后当前文案已变化'):
        jobs.adopt_copy(batch, old)
    assert copy.get(track, draft)['current']['body'] == '保留的手改正文'
    jobs.adopt_copy(batch, fresh['id'])
    values = json.loads(fresh['values_json'])
    values['title'] = '再次编辑的候选'
    jobs.save_copy(fresh['id'], fresh['revision'], values)
    jobs.adopt_copy(batch, fresh['id'])
    assert copy.get(track, draft)['current']['title'] == values['title']


def test_cli_exact_resume_and_no_image_before_confirmation(tmp_path):
    session='11111111-1111-4111-8111-111111111111'
    args=command(dict(codex='codex.exe',model='test',effort='low'),tmp_path,tmp_path,session,[tmp_path/'ref.png'],False)
    assert 'resume' in args and session in args and '--last' not in args
    assert args[args.index('image_generation')-1]=='--disable'
    assert 'shell_tool' in args and '--image' in args


@pytest.mark.parametrize('copy_ok,image_ok',[(False,False),(True,False),(False,True),(True,True)])
def test_audit_gate_is_shared_and_legacy_flags_cannot_bypass(sample,tmp_path,copy_ok,image_ok):
    from content_fixtures import reviewed
    from xhs_assistant.image_processing import ImageProcessing,default_settings
    from xhs_assistant.review import Review
    _,lib,t,key=sample;p=Production(lib);progress=ContentProgress(lib)
    reviewed(lib,t,key)
    def set_flags(c):
        if not copy_ok:c.execute('UPDATE content_audits SET copy_revision=NULL WHERE draft_id=?',(key,))
        if not image_ok:c.execute("UPDATE content_audits SET image_snapshot='' WHERE draft_id=?",(key,))
    lib.db.submit(set_flags).result()
    assert progress.state(t,key)['copy']==copy_ok and progress.state(t,key)['images']==image_ok
    exe=tmp_path/'fake.exe';exe.write_bytes(b'fixture');config={**default_settings(),'executable':str(exe)}
    detail=p.detail(t,key);slot=detail['slots'][0]['id']
    if copy_ok and image_ok:
        progress.require_reviewed(t,key)
        assert ImageProcessing(lib).submit(t,key,1,[slot],config)
    else:
        with pytest.raises(ValueError,match='审核确认'):progress.require_reviewed(t,key)
        with pytest.raises(ValueError,match='审核确认'):ImageProcessing(lib).submit(t,key,1,[slot],config)
        with pytest.raises(ValueError):Review(lib).approve(t,key,Review(lib).preview(t,key)['snapshot'])


@pytest.mark.parametrize('kind',['remove_restore','version_restore','product_restore','copy_restore'])
def test_approval_never_revives_after_reverting_a_change(sample,kind):
    from content_fixtures import reviewed
    _,lib,t,key=sample;reviewed(lib,t,key);p=Production(lib);progress=ContentProgress(lib)
    d=p.detail(t,key);s=d['slots'][0]
    if kind=='remove_restore':
        p.set_active(t,key,1,s['id'],False);p.set_active(t,key,2,s['id'],True)
    elif kind=='version_restore':
        p.import_images(t,key,1,[ImageInput(str(s['path']))],[s['id']])
        p.adopt(t,key,2,s['id'],s['adopted_version_id'])
    elif kind=='product_restore':
        lib.db.submit(lambda c:c.execute("UPDATE products SET name='changed' WHERE id=?",(d['product']['id'],))).result()
        lib.db.submit(lambda c:c.execute('UPDATE products SET name=? WHERE id=?',(d['product']['name'],d['product']['id']))).result()
    else:
        original=Copywriting(lib).get(t,key)['current'];service=Copywriting(lib)
        service.save(t,key,original['revision'],dict(title='changed'))
        service.save(t,key,original['revision']+1,dict(title=original['title']))
    state=progress.state(t,key)
    assert not state['copy'] if kind in ('copy_restore','product_restore') else not state['images']


def test_combined_ui_real_buttons_and_both_approval_gates(tmp_path):
    from xhs_assistant.app import MainWindow
    from xhs_assistant.topic_ui import TopicEditor
    w=MainWindow(Runtime(tmp_path/'ui'));h=w.library;ui=h.production;flow=ui.content_flow;panel=flow.panel
    try:
        t,_,product,_=seed(h,tmp_path);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents()
        override,generated=fake(tmp_path);panel.runtime.override=override;panel.runtime.generated_root=generated
        assert isinstance(panel.candidates['topics'],TopicEditor)
        assert flow.buttons[1].isHidden() and flow.index==0
        panel.generate.click();wait(panel.runtime)
        assert panel.candidate and not flow.state['copy']
        panel.feedback.setText('更口语');panel.rewrite.click();wait(panel.runtime)
        assert '反馈' in panel.candidates['title'].toPlainText()
        candidate_body = panel.candidates['body'].toPlainText()
        source = ui.copy.state['sources']['body']

        panel.source_actions['body'].click()
        settle(h)
        assert h.navigation.current == '对标笔记'
        assert h.versions[h.version.currentIndex()]['id'] == source['id']
        assert h.note_text.toPlainText() == source['body']
        assert h.navigate('任务编排')
        assert panel.candidates['body'].toPlainText() == candidate_body
        session=panel.jobs.batch(panel.batch['id'])['session_id']
        assert panel.confirm_generate.isVisible() and panel.confirm_generate.isEnabled()
        panel.confirm_generate.click()
        deadline=time.monotonic()+10
        while (panel.runtime.running or panel.queue) and time.monotonic()<deadline:APP.processEvents();time.sleep(.01)
        assert not panel.runtime.running and not panel.queue
        assert flow.state['copy'] and not flow.state['images'], (panel.status_label.text(), ui.copy.save_status.text(), flow.message.text())
        assert ui.copy.current['body'] == candidate_body
        assert h.service.note_versions(source['note_id'])[0]['body'] == source['body']
        assert any(round_['kind'] == 'image' and round_['state'] == 'succeeded'
                   for round_ in panel.jobs.rounds(panel.batch['id']))
        assert flow.index==0 and not flow.primary.isEnabled()
        flow.switch(2);assert flow.index==0
        assert panel.jobs.batch(panel.batch['id'])['session_id']==session
        panel.adopt_images_button.click();APP.processEvents()
        assert flow.state['copy'] and flow.state['images'],flow.message.text()
        assert flow.primary.isEnabled()
        flow.primary.click();APP.processEvents();assert flow.index==2
        flow.switch(0);ui.copy.editors['title'].setPlainText('再次手动修改');ui.copy.flush();flow.refresh()
        assert flow.state['copy'] and flow.state['images']
        flow.switch(2);assert flow.index==2
        flow.switch(0);ui.copy.editors['title'].setPlainText('字'*21);ui.copy.flush();flow.refresh()
        assert not flow.state['copy'] and flow.state['images']
        flow.switch(2);assert flow.index==0
        ui.copy.editors['title'].setPlainText('再次手动修改');ui.copy.flush();flow.refresh()
        assert not flow.state['copy'] and flow.state['images']
        panel.confirm_edited.click();APP.processEvents();flow.refresh()
        assert flow.state['copy'] and flow.state['images']
        flow.switch(2);assert flow.index==2
        panel.enlarge # Viewer is available, no browser or AI launched.
        w.grab().save(str(tmp_path/'formal-combined.png'))
    finally:w.close();h.close_service()


def test_main_image_action_errors_remain_visible(tmp_path,monkeypatch):
    from xhs_assistant.app import MainWindow
    w=MainWindow(Runtime(tmp_path/'ui'));h=w.library;ui=h.production;flow=ui.content_flow
    try:
        t,_,product,_=seed(h,tmp_path);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents()
        def fail(*args):raise OSError('synthetic image save failure')
        monkeypatch.setattr(Production,'reorder',fail)
        flow.panel.gallery.setCurrentRow(1);flow.panel.media_action('cover');settle(h)
        assert 'synthetic image save failure' in ui.saved.text() and ui.saved.isVisible()
        assert ui.saved.parentWidget() is flow.footer
    finally:w.close();h.close_service()


def test_candidate_editor_saves_while_batch_generates_images(tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from xhs_assistant.app import MainWindow

    window = MainWindow(Runtime(tmp_path/'ui'))
    host = window.library
    ui = host.production
    panel = ui.content_flow.panel

    def wait_for(condition):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            APP.processEvents()
            if condition():
                return
            time.sleep(.01)
        pytest.fail(panel.status_label.text())

    try:
        track, _, product, _ = seed(host, tmp_path)
        draft, other = ui.service.create_plan(ui.service.preview(track, product, 'boost', None, 2))
        ui.reload(draft)
        settle(host)
        host.navigate('任务编排')
        window.show()
        APP.processEvents()
        original_body = ui.copy.editors['body'].toPlainText()
        panel.runtime.override, panel.runtime.generated_root = fake(tmp_path, 'hold_image')
        panel.bulk.submit([panel.current_record()], 'bundle', ['title', 'body', 'topics'])
        wait_for(lambda: (panel.bulk.active_progress(draft) or {}).get('kind') == 'image' and panel.candidate)

        editor = panel.candidates['body']
        assert editor.isVisible() and not editor.isReadOnly()
        assert not panel.rewrite.isEnabled()
        assert not panel.approve_all_next.isEnabled()
        editor.moveCursor(QTextCursor.End)
        QTest.keyClicks(editor, ' saved while rendering')
        edited = editor.toPlainText()
        assert edited.endswith(' saved while rendering')
        wait_for(lambda: not panel.dirty)
        APP.processEvents()
        batch_id, candidate = panel.batch['id'], panel.candidate
        saved = next(item for item in panel.jobs.copies(batch_id) if item['id'] == candidate)
        assert json.loads(saved['values_json'])['body'] == edited
        assert saved['adopted_revision'] is None
        assert not ContentProgress(host.service).state(track, draft)['copy']
        assert Copywriting(host.service).get(track, draft)['current']['body'] == original_body
        assert ui.copy.editors['body'].toPlainText() == original_body
        assert editor.isVisible() and panel.copy_mode == 'compare'
        assert ui.copy.editors['body'].extraSelections() or editor.extraSelections()
        assert (panel.bulk.active_progress(draft) or {}).get('kind') == 'image'

        # Switching to another task and back keeps unconfirmed compare view and edited candidate.
        other_row = next(i for i in range(ui.tasks.count()) if ui.tasks.item(i).data(Qt.UserRole)['id'] == other)
        draft_row = next(i for i in range(ui.tasks.count()) if ui.tasks.item(i).data(Qt.UserRole)['id'] == draft)
        ui.tasks.setCurrentRow(other_row); settle(host); APP.processEvents()
        ui.tasks.setCurrentRow(draft_row); settle(host); APP.processEvents()
        assert not ContentProgress(host.service).state(track, draft)['copy']
        assert panel.copy_mode == 'compare' and panel.candidate == candidate
        assert panel.candidates['body'].toPlainText() == edited
        assert ui.copy.editors['body'].toPlainText() == original_body
        assert ui.copy.editors['body'].extraSelections() or panel.candidates['body'].extraSelections()

        # Editing the left-hand original copy while unconfirmed saves draft without auto-confirming or hiding compare view.
        ui.copy.editors['title'].setPlainText('原稿临时微调')
        assert ui.copy.flush()
        ui.content_flow.refresh()
        assert not ContentProgress(host.service).state(track, draft)['copy']
        assert panel.copy_mode == 'compare' and panel.candidate == candidate
        assert panel.candidates['body'].isVisible()

        panel.runtime.generated_root.mkdir(exist_ok=True)
        (panel.runtime.generated_root/'continue-image').touch()
        wait_for(lambda: not panel.bulk.pending)
        assert panel.bulk.state_for(draft)['state'] == 'succeeded'
        assert panel.jobs.images(batch_id)
        assert panel.candidates['body'].toPlainText() == edited
        assert not ContentProgress(host.service).state(track, draft)['copy']
        assert not ContentProgress(host.service).state(track, draft)['images']
    finally:
        window.close()
        host.close_service()


def test_adopt_copy_allowed_after_source_delete_and_resample(sample):
    from xhs_assistant.importers import Candidate
    from xhs_assistant.material_sampling import MaterialSampling
    _, library, track, draft = sample
    library.import_items(track, [
        Candidate('note', 'alt-note', '随机新标题', '备用正文内容', '耳饰', source_key='alt-note', fingerprint='alt-1')
    ])
    jobs = CodexJobs(library)
    batch = jobs.prepare(track, draft, settings(library))['id']
    copy_round = jobs.start_round(batch, 'copy', fields=['title', 'body'])
    jobs.finish_round(copy_round['id'], result(jobs, copy_round, title='旧二创标题', body='二创正文'))
    candidate = jobs.copies(batch)[0]

    # 1. Permanently delete source title, then resample a new title into left-hand copy.
    copy = Copywriting(library)
    state = copy.get(track, draft)
    source = state['sources']['title']
    copy.delete_source_text(track, draft, state['current']['revision'], 'title', source['id'], source['title'])
    sampler = MaterialSampling(Production(library))
    sampled = sampler.candidate(track, draft, 'title', (1, 1))
    sampler.adopt(track, draft, sampled)
    assert copy.get(track, draft)['current']['title'] == '随机新标题'

    # 2. Paste the resampled title into the right-hand Codex candidate and adopt directly.
    values = json.loads(candidate['values_json'])
    values['title'] = '随机新标题'
    jobs.save_copy(candidate['id'], candidate['revision'], values)
    jobs.adopt_copy(batch, candidate['id'])
    final = copy.get(track, draft)['current']
    assert final['title'] == '随机新标题'
    assert final['body'] == '二创正文'

    # 3. Legacy random reference adoption on the left also stays compatible with the candidate.
    candidate2_round = jobs.start_round(batch, 'copy', fields=['title'])
    jobs.finish_round(candidate2_round['id'], result(jobs, candidate2_round, title='第二轮二创标题'))
    candidate2 = jobs.copies(batch)[0]
    library.import_items(track, [
        Candidate('note', 'alt-note-2', '又一个随机标题', '又一个正文', '耳饰', source_key='alt-note-2', fingerprint='alt-2')
    ])
    preview = copy.random_preview(track, ['title'])
    copy.adopt_reference(track, draft, copy.get(track, draft)['current']['revision'], preview)
    jobs.adopt_copy(batch, candidate2['id'])
    assert copy.get(track, draft)['current']['title'] == '第二轮二创标题'
