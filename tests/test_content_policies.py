"""Request-policy and saved quality-report regressions; no real AI or images."""
import json
from pathlib import Path
import pytest
from test_codex_formal import sample,fake,wait
from xhs_assistant.codex_jobs import CodexJobs
from xhs_assistant.codex_runtime import CodexRuntime,settings,prompt
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.content_policies import COPY_POLICY,TOPIC_POLICY,IMAGE_POLICY
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.codex_records_ui import round_view
from xhs_assistant.codex_sessions import profile
from test_content_workflow_stages import workspace,finish_images
from test_production_ui import APP


def test_unified_copy_and_topic_policies_ignore_legacy_track_prompts_and_dedupe_topics(sample,tmp_path,monkeypatch):
    _,lib,t,key=sample;copy=Copywriting(lib)
    # Legacy DB rows that still contain per-track prompts must be ignored in favor of unified rules.
    lib.db.submit(lambda c:c.execute(
        'INSERT OR REPLACE INTO copy_preferences VALUES (?,?)',
        (t,json.dumps({'mode':'whole','fields':['title','body','topics'],'prompts':{'title':'旧标题要求','body':'旧正文要求','topics':'旧话题要求'}}))
    )).result()
    assert 'prompts' not in copy.preferences(t)
    jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    assert 'prompts' not in json.loads(batch['request'])
    runner=CodexRuntime(lib,command_override=fake(tmp_path)[0],generated_root=tmp_path/'generated')
    runner.start(batch['id'],'copy');wait(runner)
    directory=jobs.directory(batch['id'])/'rounds/0001-copy'
    request=json.loads((directory/'request.json').read_text(encoding='utf-8'))
    sent=(directory/'prompt.txt').read_text(encoding='utf-8')
    assert COPY_POLICY in sent and TOPIC_POLICY in sent
    assert '原始商品参考图' in sent and '表情 2' in sent and '去重优先' in sent
    assert '旧标题要求' not in sent and '旧正文要求' not in sent and '旧话题要求' not in sent
    assert 'prompts' not in request
    assert jobs.images(batch['id'])==[] and not (tmp_path/'generated').exists()
    # The field-specific topic policy must not affect title/body-only requests.
    request['fields']=['title','body'];sent=prompt(request,jobs.directory(batch['id']))
    assert TOPIC_POLICY not in sent.split('本轮输入：')[0]
    # Changing COPY_POLICY must rotate the shared-session profile fingerprint.
    before_fp=profile(request,settings(lib))
    with monkeypatch.context() as m:
        m.setattr('xhs_assistant.content_policies.COPY_POLICY',COPY_POLICY+'\n微调')
        assert profile(request,settings(lib))!=before_fp
    # Candidate topics returned by model are normalized and deduplicated when topics is in fields.
    from test_codex_formal import result
    turn=jobs.start_round(batch['id'],'copy',fields=['title','body','topics'])
    jobs.finish_round(turn['id'],result(jobs,turn,title='新标题',body='新正文',topics='#莲花耳钉, 莲花耳钉, #通勤耳饰#，莲花耳钉'))
    latest=json.loads(jobs.copies(batch['id'])[0]['values_json'])
    assert latest['topics']=='莲花耳钉, 通勤耳饰'


@pytest.mark.parametrize('mode',['ok','review_problem'])
def test_image_policy_returns_candidate_without_a_quality_report(sample,tmp_path,mode):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));jobs.adopt_copy(batch['id'])
    detail=jobs.production.detail(t,key);slot=detail['slots'][0]['id']
    override,generated=fake(tmp_path,mode);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0];directory=jobs.directory(batch['id'])/'rounds/0001-image'
    sent=(directory/'prompt.txt').read_text(encoding='utf-8')
    assert IMAGE_POLICY in sent and '不自动重试' in sent and '小红书应用修图助手' in sent
    assert '出图后直接返回规定的交接 JSON' in sent
    payload=json.loads(record['request']);payload['manual']=True
    assert IMAGE_POLICY not in prompt(payload,jobs.directory(batch['id'])) # Generic manual edits do not inherit earring-only rules.
    properties=json.loads((directory/'schema.json').read_text(encoding='utf-8'))['properties']
    assert 'image_review' not in properties and 'visual_observations' not in properties
    assert len(jobs.rounds(batch['id']))==1 and len(list(generated.rglob('*.png')))==1
    assert record['state']=='succeeded' and not ContentProgress(lib).state(t,key)['images']
    assert jobs.images(batch['id'])[0]['image_review'] is None
    assert '生成后检查（模型报告' not in round_view(directory)['chat']
    if mode=='review_problem':
        assert json.loads((directory/'result.json').read_text())['image_review']['state']=='needs_review'


def test_generating_candidates_still_requires_user_approval(workspace,tmp_path):
    _,_,_,p=workspace
    p.generate.click();wait(p.runtime)
    p.runtime.override,p.runtime.generated_root=fake(tmp_path,'review_problem')
    p.confirm_generate.click();finish_images(p)
    p.gallery.setCurrentRow(0);p.show_photo();APP.processEvents()
    assert p.photo.comparison and p.adopt_images_button.isEnabled()
    assert not p.workflow_state()['images'] and not p.flow.primary.isEnabled()
    assert len(p.jobs.rounds(p.batch['id']))==3 # One copy and one call for each target, no automatic correction.
    p.redo.click()
    assert p.image_feedback.text() == ''


def test_manual_redo_ignores_old_quality_reports_and_keeps_user_feedback(workspace, tmp_path):
    _, _, _, panel = workspace
    panel.generate.click()
    wait(panel.runtime)
    panel.runtime.override, panel.runtime.generated_root = fake(tmp_path)
    panel.confirm_generate.click()
    finish_images(panel)
    panel.gallery.setCurrentRow(0)
    candidate = panel.versions.currentData()
    round_id = next(image['round_id'] for image in panel.jobs.images(panel.batch['id']) if image['id'] == candidate)

    def save_legacy_review(connection):
        result, = connection.execute('SELECT result FROM codex_rounds WHERE id=?', (round_id,)).fetchone()
        saved = json.loads(result)
        saved['image_review'] = dict(state='needs_review', expected_count=1, result_count=2,
                                     checks={'product_shape': '旧报告中的建议'})
        connection.execute('UPDATE codex_rounds SET result=? WHERE id=?', (json.dumps(saved), round_id))

    panel.jobs.db.submit(save_legacy_review).result()
    panel.image_signature = None
    panel.refresh()
    panel.gallery.setCurrentRow(0)
    assert panel.image_feedback.text() == ''
    slot = panel.selected_slot()['id']
    panel.redo.click()
    assert panel.image_feedback.text() == ''
    assert len(panel.jobs.rounds(panel.batch['id'])) == 3
    panel.versions.setCurrentIndex(0)
    assert panel.image_feedback.text() == ''
    panel.versions.setCurrentIndex(panel.versions.findData(candidate))
    assert panel.image_feedback.text() == ''
    panel.image_feedback.setText('按商品参考调整右侧轮廓，背景保持原样')
    panel.save_image_feedback()
    panel.redo.click()
    panel.redo.click()
    assert panel.image_feedback.text() == '按商品参考调整右侧轮廓，背景保持原样'
    panel.redo_images()
    finish_images(panel)
    *_, redo = panel.jobs.rounds(panel.batch['id'])
    assert redo['slot_id'] == slot
    assert json.loads(redo['request'])['feedback'] == '按商品参考调整右侧轮廓，背景保持原样'
