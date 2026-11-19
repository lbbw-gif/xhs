import json

import pytest
from PIL import Image

from xhs_assistant import image_creative
from xhs_assistant.codex_runtime import attached_images, prompt, session_prompt
from xhs_assistant.content_unified_ui import ImageCreativeControls
from test_codex_formal import sample, wait
from test_codex_image_handoff import setup
from test_codex_shared_sessions import task
from test_content_workflow_stages import finish_images, workspace
from test_production_ui import APP


def test_image_options_drive_current_round_and_keep_handoff(sample, tmp_path):
    lib, track, draft, jobs, batch, runner, slot = setup(sample, tmp_path)
    other, _ = task(lib, track, 2)
    model = tmp_path / 'model.png'
    Image.new('RGB', (48, 60), 'green').save(model)
    original_request = batch['request_sha']
    assert image_creative.preferences(lib, draft) == image_creative.DEFAULT
    image_creative.save_levels(lib, 2, 0)
    image_creative.save(lib, track, draft, dict(image_creative.DEFAULT, person='uploaded'), model)
    saved = image_creative.snapshot(lib, draft)
    assert image_creative.preferences(lib, other) == dict(image_creative.DEFAULT, camera=2)
    runner.start(batch['id'], 'image', slot=slot, creative=saved)
    wait(runner)

    record = jobs.rounds(batch['id'])[0]
    assert record['state'] == 'succeeded', record['error']
    payload = json.loads(record['request'])
    assert payload['image_creative'] == dict(camera=2, background=0, person='uploaded')
    assert payload['source_display_size'] == [80, 100]
    assert [a.get('role') for a in attached_images(payload)] == ['product', 'model', None]
    assert payload['references'][-1]['sha256'] == saved['model_asset']
    assert jobs.batch(batch['id'])['request_sha'] == original_request
    rendered = session_prompt(payload, jobs.directory(batch['id']), False)
    assert '明显重组姿势' in rendered and '保留原场景' in rendered and '指定模特图（仅人物外观）' in rendered
    assert '4:5' in rendered and '只为本轮允许变化的项目确定具体改法' in rendered
    assert '方案只写进工具指令' in rendered and '做一次视觉自检' in rendered
    review = jobs.images(batch['id'])[0]['image_review']
    assert review['state'] == 'needs_review' and any('比例不同' in issue for issue in review['issues'])

    lib.db.set(image_creative.KEY + draft, json.dumps(dict(image_creative.DEFAULT, camera=1, background=1)))
    image_creative.save_levels(lib, 0, 0)
    assert image_creative.preferences(lib, draft) == image_creative.DEFAULT
    runner.start(batch['id'], 'image', slot=slot)
    wait(runner)
    second = jobs.rounds(batch['id'])[-1]
    assert second['state'] == 'succeeded', second['error']
    payload = json.loads(second['request'])
    assert 'image_creative' not in payload and [r['role'] for r in payload['references']] == ['product']
    rendered = session_prompt(payload, jobs.directory(batch['id']), False)
    assert '确认替换位置后直接编辑' in rendered and '本轮图片创作设置' not in rendered
    assert len(jobs.images(batch['id'])) == 2


def test_medium_camera_and_background_keep_original_light_color_and_skin(workspace):
    _, _, _, panel = workspace
    for field in ('camera', 'background'):
        control = panel.creative_controls.choices[field]
        control.setCurrentIndex(control.findData(2))
    panel.generate.click()
    wait(panel.runtime)
    panel.confirm_generate.click()
    finish_images(panel)

    batch_id = panel.batch['id']
    record = panel.jobs.rounds(batch_id)[1]
    payload = json.loads(record['request'])
    directory = panel.jobs.directory(batch_id)
    round_dir = directory / 'rounds' / f"{record['ordinal']:04d}-image"
    sent_prompt = (round_dir / 'prompt.txt').read_text(encoding='utf-8')
    assert payload['image_creative'] == dict(camera=2, background=2, person='keep')
    for image_prompt in (sent_prompt, prompt(payload, directory), session_prompt(payload, directory, True)):
        assert '明显重组姿势' in image_prompt and '调整景物布局' in image_prompt
        assert '沿用原图的曝光、白平衡、反差、饱和度和主光方向及软硬' in image_prompt
        assert '保留仍可见部位的毛孔、细纹、肤色起伏和发际碎发' in image_prompt
        assert '不做全脸或全身磨皮、美颜' in image_prompt
        assert '对照原图核对三项设置、画幅、光色和可见皮肤纹理' in image_prompt
    only_replace_product = {k: v for k, v in payload.items() if k != 'image_creative'}
    assert '不做全脸或全身磨皮' not in prompt(only_replace_product, directory)


def test_inline_model_controls_preserve_note_and_missing_upload_blocks_round(sample, tmp_path):
    lib, track, draft, jobs, batch, runner, slot = setup(sample, tmp_path)
    other, _ = task(lib, track, 2)
    controls = ImageCreativeControls()
    controls.set_draft(lib, jobs.production.detail(track, draft)['draft'])
    controls.choices['person'].setCurrentIndex(controls.choices['person'].findData('uploaded'))
    assert not controls.model_panel.isHidden()
    levels = controls.choices['background']
    assert [levels.itemData(i) for i in range(levels.count())] == [0, 2, 3]
    levels.setCurrentIndex(levels.findData(3))
    controls.set_draft(lib, jobs.production.detail(track, other)['draft'])
    assert levels.currentData() == 3
    assert controls.choices['person'].currentData() == 'keep'
    assert controls.model_panel.isHidden()
    controls.set_draft(lib, jobs.production.detail(track, draft)['draft'])
    assert levels.currentData() == 3
    assert controls.choices['person'].currentData() == 'uploaded'
    with pytest.raises(ValueError, match='上传一张指定模特图'):
        runner.start(batch['id'], 'image', slot=slot)
    assert jobs.rounds(batch['id']) == []


def test_creative_settings_are_visible_above_image_preview(workspace):
    window, _, _, panel = workspace
    window.resize(1180, 800)
    APP.processEvents()
    controls = panel.creative_controls
    assert controls.isVisible() and controls.isEnabled()
    assert controls.geometry().bottom() < panel.photo.geometry().top()
    assert all(combo.isVisible() for combo in controls.choices.values())


def test_measured_aspect_ratio_warning_is_visible_in_candidate_review(workspace):
    _, _, _, panel = workspace
    camera = panel.creative_controls.choices['camera']
    camera.setCurrentIndex(camera.findData(2))
    panel.generate.click()
    wait(panel.runtime)
    panel.confirm_generate.click()
    finish_images(panel)
    panel.gallery.setCurrentRow(0)
    panel.show_photo()
    warning = '成片画幅 96×128 与原图 70×80 比例不同。'
    assert not panel.image_quality.isHidden()
    assert warning in panel.image_quality.text()
    assert warning in panel.image_quality.toolTip()
    assert not panel.workflow_state()['images']
