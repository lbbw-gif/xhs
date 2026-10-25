"""Regression for the user's two-target/three-attachment failure and stage gating."""
import json,time
from pathlib import Path
import pytest
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.skill_jobs import SkillJobs
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait


@pytest.fixture
def workspace(tmp_path):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production
    t,_,product,photos=seed(h,tmp_path)
    SkillJobs(h.service).save_references(t,product,dict(product_paths=[photos[0]],wearing_paths=[photos[1]],instructions='替换耳饰'))
    key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
    ui.reload(key);settle(h);h.navigate('任务编排');w.show();APP.processEvents();p=ui.content_flow.panel
    p.runtime.override,p.runtime.generated_root=fake(tmp_path)
    yield w,h,ui,p
    w.close();h.close_service()


def finish_images(p):
    deadline=time.monotonic()+10
    while (p.queue or p.runtime.running) and time.monotonic()<deadline:APP.processEvents();time.sleep(.01)
    APP.processEvents();assert not p.queue and not p.runtime.running


def test_initial_generation_review_image_approval_and_invalidated_copy(workspace):
    _,h,ui,p=workspace
    assert len(p.slots)==2 and not p.generate.isHidden()
    assert p.copy_versions_button.isHidden() and p.history.isHidden()
    assert p.confirm_generate.isHidden() and p.adopt_images_button.isHidden()
    p.generate_images() # Direct calls cannot silently approve original copy.
    assert p.batch is None and not p.runtime.running
    assert '请先生成' in p.flow.message.text()
    p.generate.click();wait(p.runtime)
    assert p.candidate and not p.confirm_generate.isHidden()
    assert p.adopt_images_button.isHidden() and not p.copy_versions_button.isHidden()
    # Version controls belong to copy; the only main action stays in the fixed dock.
    from content_fixtures import visible_content_actions
    assert visible_content_actions(p)==[p.confirm_generate]
    assert p.copy_versions_button.parentWidget() is not p.confirm_generate.parentWidget()
    topics=ui.copy.editors['topics'];APP.processEvents()
    assert topics.chips.geometry().bottom()<topics.hint.geometry().top()
    request=json.loads(p.jobs.rounds(p.batch['id'])[0]['request'])
    assert request['kind']=='copy' and len(request['references'])==2 and len(p.slots)==2
    assert not p.runtime.generated_root.exists()
    p.confirm_generate.click()
    assert p.confirm_generate.isHidden() and p.adopt_images_button.isHidden()
    finish_images(p)
    assert len(p.jobs.images(p.batch['id']))==2
    assert p.confirm_generate.isHidden() and not p.adopt_images_button.isHidden()
    p.adopt_images_button.click();APP.processEvents()
    assert p.flow.state['copy'] and p.flow.state['images'] and p.flow.primary.isEnabled()
    assert p.adopt_images_button.isHidden()
    ui.copy.editors['body'].setPlainText('手动改稿后需要重新确认');ui.copy.flush();p.flow.refresh()
    assert not p.workflow_state()['copy'] and p.confirm_generate.isHidden()
    count=len(p.jobs.rounds(p.batch['id']));p.generate_images()
    assert len(p.jobs.rounds(p.batch['id']))==count and not p.runtime.running


def test_explicit_use_current_copy_is_the_only_skip_path(workspace):
    _,_,ui,p=workspace
    assert p.confirm_generate.isHidden()
    p.confirm_current_copy();APP.processEvents()
    assert p.workflow_state()['copy'] and not p.confirm_generate.isHidden()
    assert p.confirm_generate.text().startswith('继续生成') and p.batch is None
    p.confirm_generate.click();finish_images(p)
    rounds=p.jobs.rounds(p.batch['id'])
    assert len(rounds)==2 and all(r['kind']=='image' for r in rounds)


@pytest.mark.parametrize('mode',['merged_observations','blank_observation','extra_observation'])
def test_three_reference_images_reject_bad_observations_without_retry_or_losing_raw_text(workspace,tmp_path,mode):
    _,_,ui,p=workspace;p.runtime.override,p.runtime.generated_root=fake(tmp_path,mode)
    before=ui.copy.values();p.generate.click();wait(p.runtime)
    record=p.jobs.rounds(p.batch['id'])[0];assert record['state']=='failed'
    assert len(p.jobs.rounds(p.batch['id']))==1 and not p.jobs.copies(p.batch['id'])
    assert ui.copy.values()==before and not p.runtime.generated_root.exists() and len(p.slots)==2
    assert '本轮提供 3 张' in record['error'] and '本轮不生成图片' in record['error']
    assert '未自动重试' in record['error'] and p.confirm_generate.isHidden() and p.adopt_images_button.isHidden()
    directory=p.jobs.directory(p.batch['id'])/'rounds/0001-copy'
    result=json.loads((directory/'result.json').read_text(encoding='utf-8'))
    assert result['title']=='候选title' # Rejected text still retained in the raw result.
    prompt=(directory/'prompt.txt').read_text(encoding='utf-8')
    assert '附图 1：商品参考图' in prompt and '附图 2：佩戴参考图' in prompt and '附图 3：当前目标原图' in prompt
    schema=json.loads((directory/'schema.json').read_text(encoding='utf-8'))['properties']['visual_observations']
    assert schema['minItems']==schema['maxItems']==3


def test_copy_running_status_never_implies_image_generation(workspace,tmp_path):
    _,_,_,p=workspace;p.runtime.override,p.runtime.generated_root=fake(tmp_path,'hang')
    p.generate.click();APP.processEvents()
    assert '正在生成文案' in p.status_label.text() and '本轮不生成图片' in p.status_label.text()
    assert '剩余' not in p.status_label.text()
    assert p.confirm_generate.isHidden() and p.adopt_images_button.isHidden()
    p.stop();wait(p.runtime)
    assert not p.runtime.generated_root.exists() and not p.generate.isHidden()
