"""Regression for the user's two-target/three-attachment failure and stage gating."""
import json,time
from pathlib import Path
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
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
    while (p.queue or p.runtime.running or p.bulk.pending) and time.monotonic()<deadline:APP.processEvents();time.sleep(.01)
    APP.processEvents();assert not p.queue and not p.runtime.running and not p.bulk.pending


def test_title_line_cannot_scroll_out_of_view_after_preparing_new_package(workspace):
    _, _, ui, panel = workspace
    title = ui.copy.editors['title']
    expected = '申请成为你的新耳钉'
    title.setPlainText(expected)
    assert ui.copy.flush()
    panel.new_batch()
    old_package = panel.batch['id']
    panel.new_batch()
    APP.processEvents()
    assert panel.batch['id'] != old_package
    assert ui.copy.service.get(ui.copy.track, ui.copy.key)['current']['title'] == expected
    assert title.toPlainText() == expected
    assert '标题 9/20' in ui.copy.title_count.text()
    # A hidden scrollbar still responds to wheel/trackpad scrolling.
    scroll = title.verticalScrollBar()
    scroll.setValue(scroll.maximum())
    assert title.firstVisibleBlock().text() == expected
    assert scroll.maximum() == 0


def test_initial_generation_review_image_approval_and_invalidated_copy(workspace):
    w,h,ui,p=workspace
    w.resize(1180, 800)
    APP.processEvents()
    scroll = p.stage_scroll.verticalScrollBar()
    scroll.setValue(scroll.maximum())
    assert len(p.slots)==2 and p.generate.isVisible() and p.generate.isEnabled()
    assert not p.stage_scroll.isAncestorOf(p.generate)
    assert p.generate.geometry().top() > p.stage_scroll.geometry().bottom()
    assert p.generate.objectName() == 'flowPrimary'
    assert p.copy_versions_button.isHidden() and p.history.isHidden()
    assert p.confirm_generate.isHidden() and p.adopt_images_button.isHidden()
    p.generate_images() # Direct calls cannot silently approve original copy.
    assert p.batch is None and not p.runtime.running
    assert '请先生成' in p.flow.message.text()
    QTest.mouseClick(p.generate, Qt.LeftButton)
    wait(p.runtime)
    assert p.candidate and not p.confirm_generate.isHidden()
    assert p.adopt_images_button.isHidden() and not p.copy_versions_button.isHidden()
    assert p.stage_scroll.isAncestorOf(p.copy_versions_button)
    assert p.confirm_generate.objectName() == 'flowPrimary'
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
    assert p.adopt_images_button.objectName() == 'flowPrimary'
    p.adopt_images_button.click();APP.processEvents()
    assert p.flow.state['copy'] and p.flow.state['images'] and p.flow.primary.isEnabled()
    assert p.adopt_images_button.isHidden()
    assert p.generate.isEnabled() and p.generate.objectName() == 'flowTextAction'
    assert p.flow.primary.text() == '进入去暗水印' and p.flow.primary.objectName() == 'flowPrimary'
    QTest.mouseClick(p.flow.primary, Qt.LeftButton)
    assert p.flow.index == 2
    p.flow.switch(0)
    ui.copy.editors['body'].setPlainText('手动改稿后需要重新确认');ui.copy.flush();p.flow.refresh()
    assert not p.workflow_state()['copy'] and p.confirm_generate.isHidden()
    assert p.confirm_edited.objectName() == 'flowPrimary'
    count=len(p.jobs.rounds(p.batch['id']));p.generate_images()
    assert len(p.jobs.rounds(p.batch['id']))==count and not p.runtime.running


def test_waiting_bundle_blocks_current_copy_confirmation(workspace, monkeypatch):
    _, _, ui, panel = workspace
    ui.copy.editors['title'].setPlainText('等待图文生成')
    assert ui.copy.flush()
    panel.status()
    assert panel.confirm_edited.isHidden()
    assert panel.generate.isEnabled() and panel.generate.objectName() == 'flowPrimary'
    panel.generate.click()
    wait(panel.runtime)
    assert panel.confirm_edited.isEnabled()
    item = dict(mode='bundle', state='waiting', done=0, rounds=[dict(kind='copy')])
    monkeypatch.setattr(panel.bulk, 'state_for', lambda key: item)
    panel.status()
    assert panel.confirm_edited.isHidden() and not panel.confirm_edited.isEnabled()
    assert not panel.approve_all_next.isEnabled()
    panel.confirm_current_copy()
    assert not panel.workflow_state()['copy']
    item['state'] = 'succeeded'
    panel.status()
    assert panel.confirm_edited.isVisible() and panel.confirm_edited.isEnabled()


def test_explicit_use_current_copy_is_the_only_skip_path(workspace):
    _,_,ui,p=workspace
    assert p.confirm_generate.isHidden()
    p.confirm_current_copy();APP.processEvents()
    assert p.workflow_state()['copy'] and not p.confirm_generate.isHidden()
    assert p.confirm_generate.text()=='生成图片' and p.batch is None
    p.confirm_generate.click();finish_images(p)
    rounds=p.jobs.rounds(p.batch['id'])
    assert len(rounds)==2 and all(r['kind']=='image' for r in rounds)


@pytest.mark.parametrize('change', ['manual', 'sampled'])
def test_current_title_can_be_confirmed_after_codex_copy_without_another_request(workspace, change):
    _, host, ui, panel = workspace
    panel.generate.click()
    wait(panel.runtime)
    batch = panel.batch['id']
    copies = panel.jobs.copies(batch)
    assert panel.candidate and panel.confirm_edited.isVisible()
    if change == 'sampled':
        from xhs_assistant.material_sampling import MaterialSampling
        panel.confirm_candidate_only.click()
        before = ui.copy.values()
        sampler = MaterialSampling(ui.service)
        candidate = sampler.candidate(ui.copy.track, ui.copy.key, 'title')
        sampler.adopt(ui.copy.track, ui.copy.key, candidate)
        ui.show_task()
        settle(host)
        expected = dict(before, title=candidate['values']['title'])
    else:
        before = ui.copy.values()
        ui.copy.editors['title'].setPlainText('中' * 21)
        assert ui.copy.flush()
        assert panel.confirm_edited.isVisible() and not panel.confirm_edited.isEnabled()
        ui.copy.editors['title'].setPlainText('手动修改的标题')
        assert ui.copy.flush()
        expected = dict(before, title='手动修改的标题')

    assert ui.copy.values() == expected
    assert panel.confirm_edited.isVisible() and panel.confirm_edited.isEnabled()
    panel.confirm_edited.click()
    assert panel.workflow_state()['copy'] and ui.copy.values() == expected
    assert not panel.runtime.running and not panel.bulk.pending
    assert [row['kind'] for row in panel.jobs.rounds(batch)] == ['copy']
    assert [row['id'] for row in panel.jobs.copies(batch)] == [row['id'] for row in copies]


def test_edit_during_redo_keeps_queue_and_requires_only_copy_reconfirmation(workspace):
    _, _, ui, p = workspace
    p.generate.click()
    wait(p.runtime)
    p.confirm_generate.click()
    finish_images(p)
    batch = p.batch['id']
    first, second = [s['id'] for s in p.slots]
    prior = {v['slot_id']: v['selected_id'] for v in p.jobs.choices(batch)}
    p.jobs.select_image(batch, first, redo=True)
    p.jobs.select_image(batch, second, redo=True)
    p.redo_images()
    assert p.runtime.running and p.queue == [second]
    body = '手动修正原有文案'
    ui.copy.editors['body'].setPlainText(body)
    assert ui.copy.flush() and p.runtime.running and p.queue == [second]
    finish_images(p)
    assert p.batch['id'] == batch
    assert [r['kind'] for r in p.jobs.rounds(batch)] == ['copy', 'image', 'image', 'image', 'image']
    assert all(r['state']=='succeeded' for r in p.jobs.rounds(batch))
    assert all(not v['redo'] and v['selected_id'] != prior[v['slot_id']] for v in p.jobs.choices(batch))
    assert ui.copy.values()['body'] == body and not p.flow.primary.isEnabled()
    p.adopt_images_button.click()
    assert p.workflow_state()['images'] and not p.flow.primary.isEnabled()
    assert p.confirm_edited.isVisible()
    p.confirm_edited.click()
    assert p.flow.primary.isEnabled() and ui.copy.values()['body'] == body


def test_recover_empty_replacement_preserves_previous_candidates_and_targeted_redo(workspace):
    _, _, ui, p = workspace
    p.confirm_current_copy()
    p.confirm_generate.click()
    finish_images(p)
    old = p.batch['id']
    first, second = [s['id'] for s in p.slots]
    p.jobs.select_image(old, second, redo=True, feedback='只重做这一张')
    choices = {v['slot_id']: v for v in p.jobs.choices(old)}
    ui.copy.editors['title'].setPlainText('手动改过的标题')
    p.new_batch()
    assert p.batch['id'] != old and not p.jobs.images(p.batch['id'])
    p.update_restore_images_action()
    assert p.restore_images_action.isVisible()
    p.restore_images_action.trigger()
    assert p.batch['id'] == old and ui.copy.values()['title'] == '手动改过的标题'
    assert {v['slot_id']: v for v in p.jobs.choices(old)} == choices
    p.redo_images()
    finish_images(p)
    after = {v['slot_id']: v for v in p.jobs.choices(old)}
    assert after[first] == choices[first]
    assert after[second]['selected_id'] != choices[second]['selected_id']
    assert p.jobs.rounds(old)[-1]['slot_id'] == second


@pytest.mark.parametrize('already_adopted', [False, True])
def test_removing_cover_reuses_remaining_candidate_after_reload(workspace, already_adopted):
    _, h, ui, p = workspace
    p.confirm_current_copy()
    p.confirm_generate.click()
    finish_images(p)
    key = p.batch['id']
    removed, kept = [slot['id'] for slot in p.slots]
    kept_image = next(v for v in p.jobs.images(key) if v['slot_id'] == kept)
    round_ids = [r['id'] for r in p.jobs.rounds(key)]
    if already_adopted:
        p.adopt_images_button.click()
        assert p.flow.primary.isEnabled()
    p.jobs.select_image(key, removed, redo=True)
    p.gallery.setCurrentRow(0)
    p.media_action('remove')
    settle(h)
    ui.reload(p.key)
    settle(h)
    assert [s['id'] for s in p.slots] == [kept]
    assert p.flow.state['copy'] and not p.flow.primary.isEnabled()
    assert p.workflow_state()['marked'] == 0
    QTest.mouseClick(p.adopt_images_button, Qt.LeftButton)
    assert p.flow.primary.isEnabled()
    assert Path(p.slots[0]['path']) == h.service.paths([kept_image['asset_id']])[0]
    assert [r['id'] for r in p.jobs.rounds(key)] == round_ids
    QTest.mouseClick(p.flow.primary, Qt.LeftButton)
    assert p.flow.index == 2


@pytest.mark.parametrize('change', ['remove_before_start', 'remove_during_queue', 'replace_reference',
                                    'replace_reference_with_candidate'])
def test_single_generation_reuses_deleted_subset_or_rebuilds_replaced_package(workspace, change):
    _, _, ui, panel = workspace
    candidate = change == 'replace_reference_with_candidate'
    replacing = change.startswith('replace_reference')
    if candidate:
        panel.generate.click()
        wait(panel.runtime)
        expected_title = panel.candidates['title'].toPlainText()
    else:
        panel.confirm_current_copy()
        panel.new_batch()
    old = panel.batch['id']
    first, second = [slot['id'] for slot in panel.slots]
    track, draft = ui.copy.track, ui.copy.key

    if change == 'remove_during_queue':
        panel.confirm_generate.click()
        assert panel.runtime.running and panel.queue == [second]
    detail = ui.service.detail(track, draft)
    if replacing:
        ui.service.change_reference(track, draft, detail['draft']['revision'], detail['source']['id'],
                                    [slot['source_asset_id'] for slot in reversed(panel.slots)])
    else:
        ui.service.set_active(track, draft, detail['draft']['revision'],
                              second if change == 'remove_during_queue' else first, False)
    ui.render_detail(ui.service.detail(track, draft))
    assert panel.workflow_state()['reviewing' if candidate else 'copy']
    if change != 'remove_during_queue':
        panel.confirm_generate.click()
    finish_images(panel)
    batch = panel.batch['id']
    assert not panel.action_error
    if replacing:
        assert batch != old and not panel.jobs.batch(old)['active']
        expected = [slot['id'] for slot in panel.slots]
        assert first not in expected and second not in expected
    else:
        assert batch == old
        expected = [first if change == 'remove_during_queue' else second]
    assert [record['slot_id'] for record in panel.jobs.rounds(batch)] == expected
    assert all(record['state'] == 'succeeded' for record in panel.jobs.rounds(batch))
    assert panel.workflow_state()['ready']
    if candidate:
        assert panel.workflow_state()['copy'] and ui.copy.values()['title'] == expected_title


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
