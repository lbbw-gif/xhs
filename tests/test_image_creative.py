import json

import pytest
from PIL import Image

from xhs_assistant import image_creative
from xhs_assistant.codex_runtime import attached_images, prompt, session_prompt
from xhs_assistant.content_unified_ui import ImageCreativeControls
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime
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
    assert image_creative.snapshot(lib, other) == dict(image_creative.DEFAULT, camera=2)
    image_creative.save(lib, track, other, dict(image_creative.DEFAULT, person='new'))
    assert image_creative.snapshot(lib, draft) == saved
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
    assert '上传模特图只提供原图可见部位的外观' in rendered
    assert '也要维持这个露出范围' in rendered
    assert '4:5' in rendered and '只为本轮允许变化的项目确定具体改法' in rendered
    assert '方案只写进工具指令' in rendered and '出图后直接返回规定的交接 JSON' in rendered
    assert jobs.images(batch['id'])[0]['image_review'] is None

    image_creative.save(lib, track, draft, image_creative.DEFAULT)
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
    assert '原图未露五官就保持不露脸' in rendered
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
        assert '把本轮要保留的光色和可见皮肤细节写进本次图像工具指令' in image_prompt
        assert '只露半脸、侧脸或局部时，只呈现原图可见的部位' in image_prompt
    only_replace_product = {k: v for k, v in payload.items() if k != 'image_creative'}
    assert '不做全脸或全身磨皮' not in prompt(only_replace_product, directory)


def test_inline_model_controls_preserve_note_and_missing_upload_blocks_round(sample, tmp_path):
    runtime = sample[0]
    lib, track, draft, jobs, batch, runner, slot = setup(sample, tmp_path)
    other, _ = task(lib, track, 2)
    lib.db.set(image_creative.KEY + draft, json.dumps(dict(person='new', model_asset=None)))
    controls = ImageCreativeControls()
    controls.set_draft(lib, jobs.production.detail(track, draft)['draft'])
    person = controls.choices['person']
    assert person.currentData() == 'new'
    person.setCurrentIndex(person.findData('uploaded'))
    assert not controls.model_panel.isHidden()
    levels = controls.choices['background']
    assert [levels.itemData(i) for i in range(levels.count())] == [0, 2, 3]
    levels.setCurrentIndex(levels.findData(3))
    controls.set_draft(lib, jobs.production.detail(track, other)['draft'])
    assert levels.currentData() == 3
    assert person.currentData() == 'keep'
    assert controls.model_panel.isHidden()
    controls.set_draft(lib, jobs.production.detail(track, draft)['draft'])
    assert levels.currentData() == 3
    assert person.currentData() == 'uploaded'
    with pytest.raises(ValueError, match='上传一张指定模特图'):
        runner.start(batch['id'], 'image', slot=slot)
    assert jobs.rounds(batch['id']) == []

    person.setCurrentIndex(person.findData('new'))
    other_draft = jobs.production.detail(track, other)['draft']
    runtime.close()
    reopened = Runtime(runtime.root)
    try:
        reopened_controls = ImageCreativeControls()
        reopened_controls.set_draft(Library(reopened), other_draft)
        assert reopened_controls.choices['person'].currentData() == 'new'
    finally:
        reopened.close()


def test_creative_settings_are_visible_above_image_preview(workspace):
    window, _, _, panel = workspace
    window.resize(1180, 800)
    APP.processEvents()
    controls = panel.creative_controls
    assert controls.isVisible() and controls.isEnabled()
    assert controls.geometry().bottom() < panel.photo.geometry().top()
    assert all(combo.isVisible() for combo in controls.choices.values())


def test_different_aspect_ratio_can_be_manually_reviewed(workspace):
    _, _, _, panel = workspace
    camera = panel.creative_controls.choices['camera']
    camera.setCurrentIndex(camera.findData(2))
    panel.generate.click()
    wait(panel.runtime)
    panel.confirm_generate.click()
    finish_images(panel)
    panel.gallery.setCurrentRow(0)
    panel.show_photo()
    assert panel.photo.comparison and panel.adopt_images_button.isEnabled()
    assert not panel.workflow_state()['images']


def test_new_model_keeps_people_actions_and_element_roles_in_each_view(workspace):
    _, _, _, panel = workspace
    choices = panel.creative_controls.choices
    choices['person'].setCurrentIndex(choices['person'].findData('new'))
    choices['camera'].setCurrentIndex(choices['camera'].findData(2))
    panel.generate.click()
    wait(panel.runtime)
    panel.confirm_generate.click()
    finish_images(panel)

    batch_id = panel.batch['id']
    record = panel.jobs.rounds(batch_id)[1]
    directory = panel.jobs.directory(batch_id)
    payload = json.loads(record['request'])
    assert payload['image_creative'] == dict(camera=2, background=0, person='new')
    round_dir = directory / 'rounds' / f"{record['ordinal']:04d}-image"
    sent = (round_dir / 'prompt.txt').read_text(encoding='utf-8')
    for rendered in (sent, prompt(payload, directory), session_prompt(payload, directory, True)):
        assert '拼图逐个画面拆解，保留原有分区和顺序' in rendered
        assert '合影保持为同样人数的合影，无人画面保持无人' in rendered
        assert '自然调整五官或轮廓等身份特征' in rendered
        assert '保留人物动作、姿势和互动' in rendered
        assert '保留这些元素的类别、作用和使用关系' in rendered
        assert '换用风格协调的同类款式' in rendered
        assert '每张清晰可见的脸作为独立的局部重绘区域' in rendered
        assert '合影同一画面内逐人定位和描述' in rendered
        assert '把必做编辑放在同一次图像工具指令的开头' in rendered
        assert '纯商品展示和手持图也分别写清旧商品的替换位置、件数和新商品款式' in rendered
        assert '写明新的形态和变化方向' in rendered
        assert '写出新款可见的轮廓、结构、材质或配色变化' in rendered
        assert '逐一核对已列出的脸和商品位置都写了实际改法' in rendered
        assert '不补全另一侧或缺失的五官' in rendered
        assert '明显重组姿势' not in rendered
        assert '优先调整动作' not in rendered

    for camera, expected in ((0, '保持原姿势、机位、景别'), (3, '可明显调整机位、景别和留白')):
        options = {**payload['image_creative'], 'camera': camera}
        rendered = session_prompt({**payload, 'image_creative': options}, directory, False)
        assert expected in rendered and '重新安排动作' not in rendered
