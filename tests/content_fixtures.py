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


def visible_content_actions(panel):
    """The fixed native dock exposes exactly one main action for its current state."""
    return [b for b in (panel.generate,panel.confirm_generate,panel.adopt_images_button,
                       panel.recover_image,panel.flow.primary) if not b.isHidden()]
