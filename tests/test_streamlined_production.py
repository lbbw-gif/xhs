import json
from pathlib import Path

import pytest
from PIL import Image
from test_image_processing import scene, submit, success_runner
from xhs_assistant.importers import ImageInput
from xhs_assistant.review import Review
from content_fixtures import live_ready, reviewed


def test_five_images_need_no_adoption_and_finish_once(scene):
    _, lib, production, processing, track, key, settings = scene
    source = production.detail(track, key)['slots'][0]['path']
    production.import_images(track, key, 1, [ImageInput(str(source))]*4)
    reviewed(lib,track,key)
    jobs = processing.submit_checked(track, production.detail(track, key)['product']['id'], [key], settings)['jobs']
    processing.run(jobs, settings, runner=success_runner)
    detail = production.detail(track, key)
    assert len(detail['slots']) == 5 and all(s['adopted_version_id'] for s in detail['slots'])
    assert all('已更新当前图片' in j['message'] for j in processing.jobs(track, key))
    review = Review(lib)
    with pytest.raises(ValueError, match='安卓 Live'):
        review.finish(track, key, detail['draft']['revision'], 1)
    live_ready(lib, track, key)
    identity = review.finish(track, key, detail['draft']['revision'], 1)
    assert len(review.available(track)) == 1
    assert review.finish(track, key, detail['draft']['revision'], 1) == identity


def test_manual_aba_choice_prevents_automatic_overwrite(scene):
    _, lib, p, s, t, d, settings = scene
    s.run(submit(scene), settings, runner=success_runner)
    first = p.detail(t, d)['slots'][0]; first_version = first['adopted_version_id']
    s.run(submit(scene), settings, runner=success_runner)
    second = p.detail(t, d); second_version = second['slots'][0]['adopted_version_id']
    pending = submit(scene)
    p.adopt(t, d, second['draft']['revision'], first['id'], first_version)
    p.adopt(t, d, p.detail(t,d)['draft']['revision'], first['id'], second_version)
    s.run(pending, settings, runner=success_runner)
    assert p.detail(t,d)['slots'][0]['adopted_version_id'] == second_version
    assert '未应用' in s.jobs(t,d)[0]['message']


def test_explicit_redo_updates_current_even_after_prior_review(scene):
    _, lib, p, s, t, d, settings = scene
    s.run(submit(scene), settings, runner=success_runner)
    review = Review(lib); preview = review.preview(t,d)['snapshot']; review.approve(t,d,preview)
    pending = submit(scene)
    from xhs_assistant.copywriting import Copywriting
    Copywriting(lib).save(t,d,1,{'body':'修改正文'})
    s.run(pending, settings, runner=success_runner)
    assert p.detail(t,d)['slots'][0]['adopted_version_id'] != preview['images'][0]['version_id']
    assert not review.available(t)


def test_old_jobs_are_not_auto_applied_but_one_note_can_use_existing_results(scene):
    _, lib, p, s, t, d, settings = scene
    jobs = submit(scene)
    parameters = {k:v for k,v in jobs[0]['parameters'].items() if k != 'auto_guard'}
    lib.db.submit(lambda c:c.execute('UPDATE image_jobs SET parameters=? WHERE id=?', (json.dumps(parameters), jobs[0]['id']))).result()
    s.run(jobs, settings, runner=success_runner)
    assert p.detail(t,d)['slots'][0]['adopted_version_id']==jobs[0]['input_version']
    review = Review(lib)
    with pytest.raises(ValueError, match='当前用图'): review.finish(t,d,1,1)
    s.use_ready(t,d,1)
    reviewed(lib,t,d,materialize=False)
    assert not review.preview(t,d)['errors']
    assert p.detail(t,d)['slots'][0]['adopted_version_id'] == s.jobs(t,d)[0]['output_version']


def test_completion_is_idempotent_and_failed_redo_preserves_current(scene, tmp_path):
    _, lib, p, s, t, d, settings = scene
    jobs = submit(scene); s.run(jobs,settings,runner=success_runner)
    before = p.detail(t,d); versions = len(before['slots'][0]['versions'])
    output = tmp_path/'duplicate.png'; Image.new('RGB',(64,80),'yellow').save(output)
    s._complete(jobs[0]['id'], output, [])
    assert len(p.detail(t,d)['slots'][0]['versions']) == versions
    assert p.detail(t,d)['draft']['revision'] == before['draft']['revision']
    s.run(submit(scene),settings,runner=lambda *args,**kw:None)
    assert p.detail(t,d)['slots'][0]['adopted_version_id'] == before['slots'][0]['adopted_version_id']
    assert not Review(lib).preview(t,d)['errors']


def test_only_current_notes_pending_jobs_block_finish(scene):
    _, lib, p, s, t, d, settings = scene
    s.run(submit(scene), settings, runner=success_runner)
    review = Review(lib); before = review.preview(t,d)['snapshot']; jobs = submit(scene)
    with pytest.raises(ValueError, match='仍在处理'): review.approve(t,d,before)
    s.run(jobs, settings, runner=lambda *args,**kw:None)
    other = p.create_plan(p.preview(t,before['product']['id'],'boost',None,1))[0]
    reviewed(lib,t,other)
    detail = p.detail(t,other); s.submit(t,other,1,[detail['slots'][0]['id']],settings)
    assert review.approve(t,d,before)


def test_picture_remove_restore_during_processing_preserves_manual_selection(scene):
    _, _, p, s, t, d, settings = scene
    jobs = submit(scene); slot = p.detail(t,d)['slots'][0]
    p.set_active(t,d,1,slot['id'],False); p.set_active(t,d,2,slot['id'],True)
    s.run(jobs,settings,runner=success_runner)
    assert p.detail(t,d)['slots'][0]['adopted_version_id']==jobs[0]['input_version']


def test_auto_applied_image_can_be_replaced_and_redone_from_new_original(scene,tmp_path):
    _, _, p, s, t, d, settings = scene
    s.run(submit(scene), settings, runner=success_runner)
    previous = p.detail(t,d); slot = previous['slots'][0]
    path=tmp_path/'new-original.png'; Image.new('RGB',(64,80),'pink').save(path)
    p.import_images(t,d,previous['draft']['revision'],[ImageInput(str(path))],[slot['id']])
    original = p.detail(t,d)['slots'][0]['adopted_version_id']
    jobs=submit(scene); assert jobs[0]['parameters']['original_version'] == original
    s.run(jobs,settings,runner=success_runner)
    latest=p.detail(t,d); assert latest['slots'][0]['adopted_version_id'] != original
    p.adopt(t,d,latest['draft']['revision'],slot['id'],slot['adopted_version_id'])
    assert p.detail(t,d)['slots'][0]['adopted_version_id'] == slot['adopted_version_id']
