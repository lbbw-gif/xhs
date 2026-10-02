import json
from threading import Event
from test_image_processing import scene
from test_publication import setup,PublisherPage
from xhs_assistant.publication_history import PublicationHistory
from xhs_assistant.publication import PublicationResult
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime


def test_history_uses_frozen_product_copy_account_and_survives_restore(scene,tmp_path):
    service,attempt=setup(scene);lib=scene[1];track,key=scene[4:6]
    service.run(attempt,PublisherPage(lib,PublicationResult('succeeded','000012345678901234567890')),Event())
    history=PublicationHistory(lib);before=history.list(track)[0]
    assert before['note_id']=='000012345678901234567890' and before['product_id']=='1'
    product=attempt['snapshot']['product'];lib.save_product(track,'000999999999999999999999',product_id=product['id'],name='已修改商品')
    Copywriting(lib).save(track,key,attempt['snapshot']['copy_revision'],{'title':'已修改标题'})
    after=history.list(track)[0]
    assert before==after
    assert history.list(track,query='000012345678901234567890')[0]==before
    assert not history.list(track,query='已修改商品') and not history.list('other-track')
    target=tmp_path/'mapping.json';history.export(target,[before]);export=json.loads(target.read_text('utf-8'))
    assert export['records'][0]['note_id']==before['note_id']
    archive=tmp_path/'backup.zip';lib.backup(archive);Library.restore(archive,tmp_path/'restored')
    r=Runtime(tmp_path/'restored')
    try:assert PublicationHistory(Library(r)).list(track)==[before]
    finally:r.close()


def test_history_missing_snapshot_never_guesses_current_product_and_hides_simulations(scene):
    service,attempt=setup(scene);lib=scene[1];track,key=scene[4:6]
    service.run(attempt,PublisherPage(lib,PublicationResult('uncertain')),Event())
    h=PublicationHistory(lib);assert not h.list(track)
    assert h.list(track,state='uncertain')[0]['note_id']==''
    lib.db.submit(lambda c:c.execute("UPDATE browser_fill_attempts SET snapshot='{}' WHERE id=?",(attempt['id'],))).result()
    row=h.list(track,state='')[0];assert row['product_id']=='' and row['title']=='' and not row['association_complete']
    lib.db.submit(lambda c:c.execute('UPDATE publication_records SET evidence=? WHERE id=?',(json.dumps({'simulation':True}),attempt['id']))).result()
    assert not h.list(track,state='') and len(h.list(track,state='',include_simulated=True))==1
