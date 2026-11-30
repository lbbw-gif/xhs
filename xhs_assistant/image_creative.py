"""Shared image variation settings and per-note model references."""
import json
import os
import shutil
from uuid import uuid4

from PIL import Image

from .importers import ImageInput
from .library import encode
from .skill_jobs import safe_path, verify_image


KEY = 'image_creative:'
LEVELS_KEY = 'image_creative_levels'
PERSON_KEY = 'image_creative_person'
# Keep persisted medium and high values stable for notes created by older builds.
LEVELS = {0: '不变', 2: '中幅', 3: '大幅'}
PEOPLE = {
    'keep': '沿用参考人物',
    'new': '生成新模特并沿用风格',
    'uploaded': '使用上传模特',
}
DEFAULT = dict(camera=0, background=0, person='keep', model_asset=None)


def preferences(library, draft):
    note_key = KEY + draft
    values = {row['key']: json.loads(row['value']) for row in library.query(
        'SELECT key,value FROM app_meta WHERE key IN (?,?,?)', (LEVELS_KEY, PERSON_KEY, note_key)
    )}
    levels = values.get(LEVELS_KEY, {})
    note = values.get(note_key, {})
    global_person = values.get(PERSON_KEY)
    note_person = note.get('person')
    if note_person == 'uploaded' or (note_person is None and note.get('model_asset')):
        # Older records stored the uploaded model without a per-note mode.
        person = 'uploaded'
    elif global_person in ('keep', 'new'):
        person = global_person
    else:
        person = note_person or DEFAULT['person']
    return normalize({
        **DEFAULT,
        **{key: levels[key] for key in ('camera', 'background') if key in levels},
        'person': person,
        'model_asset': note.get('model_asset'),
    })


def normalize(value):
    result = {key: value[key] for key in DEFAULT}
    for key in ('camera', 'background'):
        level = value[key]
        if type(level) is not int or (level != 1 and level not in LEVELS):
            raise ValueError('图片创作设置无效。')
        result[key] = 0 if level == 1 else level
    if result['person'] not in PEOPLE:
        raise ValueError('图片创作设置无效。')
    return result


def save_levels(library, camera, background):
    value = normalize({**DEFAULT, 'camera': camera, 'background': background})
    library.db.set(LEVELS_KEY, encode({key: value[key] for key in ('camera', 'background')}))


def save(library, track, draft, value, upload=None):
    value = normalize(value)
    with library.lock:
        if upload:
            verify_image(upload)
        asset = library.stage_asset(ImageInput(str(upload))) if upload else None
        if asset:
            value['model_asset'] = asset['id']

        def persist(c):
            if not c.execute('SELECT 1 FROM drafts WHERE id=? AND track_id=?', (draft, track)).fetchone():
                raise ValueError('笔记已不存在或不属于当前赛道。')
            if asset:
                library.register(c, [asset])
            changes = [(KEY + draft, encode({
                'person': value['person'], 'model_asset': value['model_asset'],
            }))]
            if value['person'] != 'uploaded':
                changes.append((PERSON_KEY, encode(value['person'])))
            c.executemany('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', changes)

        library.db.submit(persist).result()


def model_path(library, value):
    asset = value['model_asset']
    if not asset:
        raise ValueError('请在创作设置里上传一张指定模特图。')
    rows = library.query('SELECT path,sha256 FROM assets WHERE id=?', (asset,))
    if not rows:
        raise ValueError('指定模特图已丢失，请重新上传。')
    try:
        path = safe_path(library.root, rows[0]['path'])
        verify_image(path, rows[0]['sha256'])
    except (OSError, ValueError) as exc:
        raise ValueError('指定模特图无法读取或校验失败，请重新上传。') from exc
    return path


def snapshot(library, draft):
    value = preferences(library, draft)
    if value['person'] == 'uploaded':
        model_path(library, value)
    return value


def freeze_model(library, root, value):
    source = model_path(library, value)
    digest = value['model_asset']
    relative = f'input/model-{digest}{source.suffix.lower()}'
    target = safe_path(root, relative)
    if not target.exists():
        temp = target.with_name('.model-' + uuid4().hex + '.tmp')
        try:
            shutil.copyfile(source, temp)
            verify_image(temp, digest)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    verify_image(target, digest)
    return dict(role='model', path=relative, sha256=digest)


def display_size(path):
    with Image.open(path) as image:
        width, height = image.size
        return (height, width) if image.getexif().get(274) in (5, 6, 7, 8) else (width, height)


def changed(value):
    return bool(value['camera'] or value['background'] or value['person'] != 'keep')
