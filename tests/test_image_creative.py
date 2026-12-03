import json

import pytest
from PIL import Image

from xhs_assistant import image_creative
from xhs_assistant.codex_records_ui import round_view
from xhs_assistant.codex_runtime import attached_images, prompt, schema, session_prompt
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
    assert '【拍摄中幅·必做项】' in rendered and '保留原场景' in rendered and '指定模特图（仅人物外观）' in rendered
    assert '上传模特图只提供原图可见部位的外观' in rendered
    assert '也要维持这个露出范围' in rendered
    assert '4:5' in rendered and '为本轮启用的每一项必做变化确定具体改法' in rendered
    assert '方案只写进工具指令' in rendered and '出图后直接返回规定的交接 JSON' in rendered
    assert 'creative_plan' in rendered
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
        assert '商品生活照创作重拍规则（非局部修图）' in image_prompt
        assert '【拍摄中幅·必做项】' in image_prompt and '机位角度偏移' in image_prompt
        assert '【背景中幅·必做项】' in image_prompt and '第一步（强制元素拆解）' in image_prompt
        assert '第二步（逐项同类换新）' in image_prompt and '直接承载商品的陈列道具与场景文字' in image_prompt
        assert '按本轮目标新商品自然修正' in image_prompt
        assert '简单背景兜底' in image_prompt and '绝不乱塞抢戏的杂物' in image_prompt
        assert '每张图按当前原图独立拆解，不强求跨图背景一致' in image_prompt
        assert '沿用原图的曝光、白平衡、反差、饱和度和主光方向及软硬' in image_prompt
        assert '保留仍可见部位的毛孔、细纹、肤色起伏和发际碎发' in image_prompt
        assert '不做全脸或全身磨皮、美颜' in image_prompt
        assert '把本轮要保留的光色和可见皮肤细节写进本次图像工具指令' in image_prompt
        assert '只露半脸、侧脸或局部时，只呈现原图可见的部位' in image_prompt
    only_replace_product = {k: v for k, v in payload.items() if k != 'image_creative'}
    plain_prompt = prompt(only_replace_product, directory)
    assert '不做全脸或全身磨皮' not in plain_prompt
    assert '修图执行规则（依据“小红书应用修图助手”）' in plain_prompt
    assert '商品生活照创作重拍规则' not in plain_prompt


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
        assert '拼图按自然阅读顺序逐格拆解，保留原有格数、顺序、分隔线与各格用途' in rendered
        assert '合影保留原人数与互动关系，无人画面和无人格保持无人' in rendered
        assert '明显重绘脸型骨相轮廓，并改变眼、眉、鼻、唇中 2–3 处核心结构比例' in rendered
        assert '主体发型与衣着尽量贴近原图' in rendered
        assert '逐人编号（人物A、人物B等）' in rendered
        assert '同一人物跨格或出现在镜面倒影中时始终对应同一张新脸' in rendered
        assert '任何一格中的清晰人脸都不得漏换' in rendered
        assert '各张 target 独立处理，无需跨图沿用同一新脸' in rendered
        assert '仅自然微调已可见的局部五官、侧脸或颌缘轮廓' in rendered
        assert '仅露耳朵、手部或背面时，沿用原人物形态、发型、衣袖与美甲' in rendered
        assert '不大改原有姿势关系' in rendered
        assert '换用风格协调的同类款式' not in rendered
        assert '写清新的形态与变化方向' in rendered
        assert '严禁锁住旧人的五官、痣、发际线或脸部原像素' in rendered
        assert '不补全另一侧或缺失的五官' in rendered
        assert '【拍摄中幅·必做项】' in rendered
        assert '可适度调整取景或摄影机位' not in rendered

    for camera, expected in ((0, '保持原姿势、机位、景别'), (3, '【拍摄大幅·必做项】')):
        options = {**payload['image_creative'], 'camera': camera}
        rendered = session_prompt({**payload, 'image_creative': options}, directory, False)
        assert expected in rendered


def creative_payload(camera, background, person):
    references = [{'role': 'product', 'path': 'product.png'}]
    if person == 'uploaded':
        references.append({'role': 'model', 'path': 'model.png'})
    return dict(kind='image', references=references, target={'path': 'target.png'},
                image_creative=dict(camera=camera, background=background, person=person),
                source_display_size=[80, 100])


@pytest.mark.parametrize('person', ['new', 'uploaded'])
def test_person_only_round_overrides_seed_face_lock(person, tmp_path):
    payload = creative_payload(0, 0, person)
    seeded = session_prompt(payload, tmp_path, True)
    assert '包括拍摄、背景非不变，或人物选择生成新模特／使用上传模特' in seeded
    for rendered in (prompt(payload, tmp_path), seeded, session_prompt(payload, tmp_path, False)):
        assert '锁定原机位、构图、背景与主体发型穿搭' in rendered
        assert '覆盖对原人物身份与面部像素的默认锁定' in rendered
        assert '商品生活照创作重拍规则' not in rendered
        assert '本轮只编辑指定 target 一张图' not in rendered
        goods = rendered.index('1）目标商品的精确替换')
        face = rendered.index('2）本轮人物换脸／模特替换方案')
        preserve = rendered.index('3）保留原机位、构图、背景')
        assert goods < face < preserve
        assert '清晰人脸的逐人／跨格换脸或上传模特替换要点与露脸维持情况' in rendered


def test_uploaded_model_maps_visible_identity_and_requires_explicit_wearing_request(tmp_path):
    payload = creative_payload(0, 0, 'uploaded')
    payload.update(image_guidance='保留手持展示', feedback='请让上传模特佩戴')
    assert [item.get('role') for item in attached_images(payload)] == ['product', 'model', None]
    rendered = prompt(payload, tmp_path)
    assert 'model 角色上传图只提供指定模特的五官与长相，同一指定模特跨图沿用' in rendered
    assert '不提供露脸角度、姿势、穿搭或构图' in rendered
    assert '不得用上传照的姿势、景别、背景、衣物或额外饰品覆盖 target' in rendered
    assert '仅映射上传图可支撑的可见五官或轮廓' in rendered
    assert '纯商品陈列图、文字卡、拼图无人格或纯手持图，默认保持无人或原手持形态' in rendered
    assert '仅当本轮 image_guidance 或 feedback 明确要求让上传模特佩戴' in rendered
    assert '以 feedback 为准' in rendered
    assert '优先只替换最明确佩戴或展示目标商品的主体面部' in rendered
    assert '优先尽力自然出图供人工审核' in rendered
    assert '仅在模特参考完全无法辨认或缺少关键商品依据时返回 unavailable' in rendered


@pytest.mark.parametrize('camera', [0, 2, 3])
@pytest.mark.parametrize('background', [0, 2, 3])
@pytest.mark.parametrize('person', ['keep', 'new', 'uploaded'])
def test_creative_lighting_and_face_policy_matrix(camera, background, person, tmp_path):
    payload = creative_payload(camera, background, person)
    if (camera, background, person) == (0, 0, 'keep'):
        del payload['image_creative']  # Default settings are omitted in real requests.
    rendered = session_prompt(payload, tmp_path, False)
    assert 'creative_plan' in rendered and '不超过 300 字' in rendered
    if 'image_creative' not in payload:
        assert '确认替换位置后直接编辑' in rendered
        assert '不做全脸或全身磨皮' not in rendered
        return

    if camera or background:
        steps = ('1）目标商品的精确替换', '2）本轮人物换脸／模特替换方案',
                 '3）本轮拍摄机位与构图', '4）本轮背景逐项换新', '最后写保留项')
        positions = [rendered.index(step) for step in steps]
        assert positions == sorted(positions)
        assert '严禁在保留段重新锁定本轮待改的人脸区域、机位或背景元素' in rendered
    if camera == 3:
        assert '改用同侧机位偏移、俯仰与景别留白，不强行转身露脸' in rendered
    if background == 2:
        assert '主体佩戴模特本人的发型与穿搭不在此替换范围' in rendered

    assert ('沿用原图的曝光、白平衡' in rendered) == (background != 3)
    assert ('跟随新场景自然重建' in rendered) == (background == 3)
    if person == 'keep':
        assert '保留原图已有的皮肤质地' in rendered
        assert '严禁锁住旧人的五官' not in rendered
    else:
        assert '保留原图已有的皮肤质地' not in rendered
        assert '新面部自然重建真实毛孔、肤色层次与发际碎发' in rendered
        assert '严禁锁住旧人的五官、痣、发际线或脸部原像素' in rendered
        assert ('新面部自然融入 target 原图的主光方向' in rendered) == (background != 3)
        assert ('新面部受光与阴影跟随新环境光线自然重建' in rendered) == (background == 3)


def test_large_background_relaxes_original_lighting_and_creative_plan_schema(workspace):
    _, _, _, panel = workspace
    choices = panel.creative_controls.choices
    choices['camera'].setCurrentIndex(choices['camera'].findData(3))
    choices['background'].setCurrentIndex(choices['background'].findData(3))
    choices['person'].setCurrentIndex(choices['person'].findData('new'))
    panel.generate.click()
    wait(panel.runtime)
    panel.confirm_generate.click()
    finish_images(panel)

    batch_id = panel.batch['id']
    record = panel.jobs.rounds(batch_id)[1]
    directory = panel.jobs.directory(batch_id)
    round_dir = directory / 'rounds' / f"{record['ordinal']:04d}-image"
    payload = json.loads(record['request'])
    sent = (round_dir / 'prompt.txt').read_text(encoding='utf-8')
    assert payload['image_creative'] == dict(camera=3, background=3, person='new')
    assert '【拍摄大幅·必做项】' in sent
    assert '【背景大幅·必做项】' in sent
    assert '跟随新场景自然重建' in sent
    assert '严格保持自然手机日常实拍质感' in sent
    assert '沿用原图的曝光、白平衡、反差、饱和度和主光方向及软硬' not in sent

    image_schema = schema(2, 'image')
    assert image_schema['properties']['creative_plan'] == {'type': ['string', 'null']}
    assert 'creative_plan' in image_schema['required']
    copy_schema = schema(2, 'copy')
    assert 'creative_plan' not in copy_schema['properties']

    # Verify creative_plan is displayed in diagnostic round_view when returned by Codex.
    agent_payload = json.loads((round_dir / 'result.json').read_text(encoding='utf-8'))
    agent_payload['creative_plan'] = '机位略向右偏并微拉远；座椅换浅米灰皮质，挂袋换米白帆布，司机外套换浅卡其夹克。'
    (round_dir / 'events.jsonl').write_text(
        json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(agent_payload, ensure_ascii=False)}}, ensure_ascii=False) + '\n',
        encoding='utf-8',
    )
    view = round_view(round_dir)
    assert '创作改写摘要：机位略向右偏并微拉远' in view['chat']
