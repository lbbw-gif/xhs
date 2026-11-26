"""Explicit user approval setup for engine/publication tests, never an app bypass."""
from uuid import uuid4
from xhs_assistant.library import now
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.production import Production
from xhs_assistant.copywriting import Copywriting


def reviewed(library,track,key,*,materialize=True):
    """Seed already imported products, then exercise both real confirmation services."""
    if materialize:
        def prepare(c):
            for slot,asset in c.execute('SELECT id,source_asset_id FROM image_slots WHERE draft_id=? AND active=1 AND adopted_version_id IS NULL',(key,)).fetchall():
                version=uuid4().hex
                c.execute('INSERT INTO image_versions VALUES (?,?,?,?,?)',(version,slot,asset,now(),'测试导入成品'))
                c.execute('UPDATE image_slots SET adopted_version_id=? WHERE id=?',(version,slot))
        library.db.submit(prepare).result()
    progress=ContentProgress(library)
    current=Copywriting(library).get(track,key)['current']
    progress.confirm(track,key,'copy',current['revision'])
    detail=Production(library).detail(track,key)
    progress.confirm(track,key,'image',detail['draft']['revision'])


def live_ready(library, track, key, motion='缓慢放大', *, profile=None):
    """Supply a synthetic completed batch for tests of other production screens."""
    from io import BytesIO
    from PIL import Image
    from xhs_assistant.android_motion import write_motion_photo
    from xhs_assistant.content_audits import media
    from xhs_assistant.importers import sha
    from xhs_assistant.note_android_live import NoteAndroidLive
    from xhs_assistant.photo_location import note_anchor
    from xhs_assistant.storage import write_json

    service = NoteAndroidLive(library, key)
    slots = library.db.submit(lambda c: media(c, key)).result()
    service.output.mkdir(parents=True, exist_ok=True)
    for path in service.output.glob('*_MP.jpg'):
        path.unlink()
    files = {}
    for i, slot in enumerate(slots, 1):
        buffer = BytesIO()
        with Image.open(library.root / slot['path']) as image:
            image.convert('RGB').save(buffer, 'JPEG')
        write_motion_photo(service.output, f'{i:02d}', profile or 'universal', buffer.getvalue(),
                           b'\x00\x00\x00\x08ftyp', 3, None)
        name = f'{i:02d}_MP.jpg'
        files[name] = sha(service.output / name)
    signature = {'format': 1, 'motion': motion,
                 'images': [[row['id'], row['adopted_version_id'], row['sha256']] for row in slots]}
    if profile:
        signature['profile'] = profile
    anchor = note_anchor(library, key)
    if anchor is not None:
        signature['location'] = anchor
    write_json(service.receipt, {'signature': signature, 'files': files})
    return service.output
