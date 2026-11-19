"""Request-policy and saved quality-report regressions; no real AI or images."""
import json
from pathlib import Path
import pytest
from test_codex_formal import sample,fake,wait
from xhs_assistant.codex_jobs import CodexJobs
from xhs_assistant.codex_runtime import CodexRuntime,settings,prompt
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.content_policies import TOPIC_POLICY,IMAGE_POLICY,topic_rule
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.codex_records_ui import round_view
from test_content_workflow_stages import workspace,finish_images
from test_production_ui import APP


def test_old_saved_prompts_and_existing_batch_receive_current_topic_adaptation(sample,tmp_path):
    _,lib,t,key=sample;copy=Copywriting(lib);preferences=copy.preferences(t)
    preferences['prompts'].update(title='原来的标题要求',body='原来的正文要求',topics='没有依据时全部改成通用品类话题')
    copy.save_preferences(t,preferences);jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    runner=CodexRuntime(lib,command_override=fake(tmp_path)[0],generated_root=tmp_path/'generated')
    runner.start(batch['id'],'copy');wait(runner)
    directory=jobs.directory(batch['id'])/'rounds/0001-copy'
    request=json.loads((directory/'request.json').read_text(encoding='utf-8'))
    sent=(directory/'prompt.txt').read_text(encoding='utf-8')
    assert TOPIC_POLICY in sent and '平价耳环' in sent and '新中式饰品' in sent
    assert request['prompts']==preferences['prompts'] # Saved user prompts preserved, including title/body.
    assert copy.preferences(t)==preferences
    assert jobs.images(batch['id'])==[] and not (tmp_path/'generated').exists()
    # The field-specific topic policy must not affect title/body-only requests.
    request['fields']=['title','body'];sent=prompt(request,jobs.directory(batch['id']))
    assert TOPIC_POLICY not in sent.split('本轮输入：')[0]
    assert topic_rule(topic_rule('旧要求'))==topic_rule('旧要求')


@pytest.mark.parametrize('mode,state',[('ok','ready'),('review_problem','needs_review'),('missing_review','needs_review')])
def test_image_skill_policy_quality_records_and_no_automatic_correction(sample,tmp_path,mode,state):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));jobs.adopt_copy(batch['id'])
    detail=jobs.production.detail(t,key);slot=detail['slots'][0]['id']
    override,generated=fake(tmp_path,mode);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'image',slot=slot);wait(runner)
    record=jobs.rounds(batch['id'])[0];directory=jobs.directory(batch['id'])/'rounds/0001-image'
    sent=(directory/'prompt.txt').read_text(encoding='utf-8')
    assert IMAGE_POLICY in sent and '不自动重试' in sent and '小红书应用修图助手' in sent
    payload=json.loads(record['request']);payload['manual']=True
    assert IMAGE_POLICY not in prompt(payload,jobs.directory(batch['id'])) # Generic manual edits do not inherit earring-only rules.
    assert 'target_count' in json.loads((directory/'schema.json').read_text(encoding='utf-8'))['properties']['image_review']['properties']
    assert len(jobs.rounds(batch['id']))==1 and len(list(generated.rglob('*.png')))==1
    assert not ContentProgress(lib).state(t,key)['images'] # Even a ready report requires manual approval.
    if state:
        image=jobs.images(batch['id'])[0];assert image['image_review']['state']==state
        assert '生成后检查' in round_view(directory)['chat']
        if mode=='review_problem':
            raw=json.loads((directory/'result.json').read_text())
            assert raw['image_review']['state']=='ready' # Raw evidence stays unchanged.
            assert image['image_review']['target_count']!=image['image_review']['result_count']
    else:
        assert record['state']=='failed' and '缺少完整的生成后逐项检查' in record['error']
        assert jobs.images(batch['id'])==[] and (directory/'result.json').is_file()


def test_image_review_issue_is_visible_and_never_counts_as_user_approval(workspace,tmp_path):
    _,_,_,p=workspace
    p.generate.click();wait(p.runtime)
    p.runtime.override,p.runtime.generated_root=fake(tmp_path,'review_problem')
    p.confirm_generate.click();finish_images(p)
    p.gallery.setCurrentRow(0);p.show_photo();APP.processEvents()
    assert not p.image_quality.isHidden() and '预期 1，成品 2' in p.image_quality.text()
    assert '对照原图与参考图' in p.image_quality.text()
    assert not p.workflow_state()['images'] and not p.flow.primary.isEnabled()
    assert len(p.jobs.rounds(p.batch['id']))==3 # One copy and one call for each target, no automatic correction.
    p.redo.click()
    assert '从 2 件调整为预期的 1 件' in p.image_feedback.text()


def test_marking_redo_uses_selected_candidate_review_and_keeps_user_edits(workspace, tmp_path):
    _, _, _, panel = workspace
    panel.generate.click()
    wait(panel.runtime)
    panel.runtime.override, panel.runtime.generated_root = fake(tmp_path, 'review_feedback')
    panel.confirm_generate.click()
    finish_images(panel)
    panel.gallery.setCurrentRow(1)
    assert '自检通过' in panel.image_quality.text()
    panel.redo.click()
    assert panel.image_feedback.text() == ''
    panel.redo.click()
    # Older saved candidates only have the merged review state.
    round_id = panel.jobs.images(panel.batch['id'])[-1]['round_id']

    def save_legacy_review(connection):
        result, = connection.execute('SELECT result FROM codex_rounds WHERE id=?', (round_id,)).fetchone()
        saved = json.loads(result)
        saved['image_review'].pop('model_state')
        saved['image_review']['issues'].append('成片画幅 96×128 与原图 120×150 比例不同。')
        connection.execute('UPDATE codex_rounds SET result=? WHERE id=?', (json.dumps(saved), round_id))

    panel.jobs.db.submit(save_legacy_review).result()
    panel.image_signature = None
    panel.refresh()
    panel.gallery.setCurrentRow(0)
    assert '待复核' in panel.image_quality.text()
    assert panel.image_feedback.text() == ''
    slot = panel.selected_slot()['id']
    candidate = panel.versions.currentData()
    panel.redo.click()
    suggestion = panel.image_feedback.text()
    assert '耳环右侧轮廓与商品参考不一致' in suggestion
    assert '保持最初原图的画幅比例' in suggestion
    assert len(panel.jobs.rounds(panel.batch['id'])) == 3
    panel.versions.setCurrentIndex(0)
    assert panel.image_feedback.text() == ''
    panel.versions.setCurrentIndex(panel.versions.findData(candidate))
    assert panel.image_feedback.text() == suggestion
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
