import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from test_image_processing import scene, submit, success_runner
from xhs_assistant import qianfan
from xhs_assistant.review import Review
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime
from content_fixtures import reviewed


def ready(scene):
    _, lib, p, processing, track, key, settings = scene
    jobs = submit(scene); processing.run(jobs, settings, runner=success_runner)
    processing.adopt(track, key, p.detail(track, key)['draft']['revision'], jobs[0]['id'])
    return Review(lib), track, key


def test_delete_completed_task_with_review_and_image_history(scene):
    review,track,key=ready(scene);_,lib,p,*_=scene
    from xhs_assistant.note_android_live import DEFAULT_MOTION, NoteAndroidLive
    from xhs_assistant.storage import write_json
    from xhs_assistant.library import sha
    snapshot = review.preview(track,key)['snapshot']
    review.approve(track,key,snapshot)
    assert lib.query('SELECT * FROM image_jobs') and lib.query('SELECT * FROM reviews')
    final = snapshot['images'][0]
    final_path = lib.paths([final['asset_id']])[0]
    assets = [a for a in lib.query('SELECT * FROM assets') if a['id'] != final['asset_id']]
    live = NoteAndroidLive(lib,key)
    live.output.mkdir(parents=True)
    live_file = live.output / '01_MP.jpg'
    live_file.write_bytes(b'synthetic motion photo')
    write_json(live.receipt, {'signature': {'format': 1, 'motion': DEFAULT_MOTION,
               'images': [[final['slot_id'], final['version_id'], final['sha256']]]},
               'files': {live_file.name: sha(live_file)}})
    assert p.delete_tasks(track,[key],report_images=True) == (1, 2, [])
    for table in ('image_jobs','reviews','image_versions','image_slots'):
        assert lib.query('SELECT * FROM '+table)==[]
    assert lib.query('SELECT * FROM assets')==assets
    assert all((lib.root/a['path']).is_file() for a in assets)
    assert not final_path.exists() and not live_file.exists()
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_delete_completed_task_preserves_final_image_shared_with_reference_note(scene):
    review, track, key = ready(scene)
    _, lib, production, *_ = scene
    from xhs_assistant.importers import Candidate, ImageInput
    snapshot = review.preview(track, key)['snapshot']
    review.approve(track, key, snapshot)
    path = lib.paths([snapshot['images'][0]['asset_id']])[0]
    lib.import_items(track, [Candidate('note', 'shared', '对标', '正文', images=[ImageInput(str(path))],
                                       source_key='shared', fingerprint='v1')])

    assert production.delete_tasks(track, [key], report_images=True) == (1, 0, [])
    assert path.is_file()


def test_requires_successful_adoption_and_complete_copy(scene):
    _, lib, p, processing, track, key, settings = scene
    review = Review(lib)
    assert review.preview(track, key)['errors']
    jobs = submit(scene); processing.run(jobs, settings, runner=success_runner)
    assert not review.preview(track, key)['errors']  # successful result is now the current draft image
    processing.adopt(track, key, 1, jobs[0]['id'])
    assert not review.preview(track, key)['errors']
    assert p.list_drafts(track)[0]['review_state'] == '待审核'
    copy = Copywriting(lib); copy.save(track, key, 1, {'title': ' ', 'body': ''})
    assert len(review.preview(track, key)['errors']) == 3  # Content errors plus withdrawn text approval.
    with pytest.raises(ValueError): review.approve(track, key, review.preview(track, key)['snapshot'])


def test_concurrent_repeated_approval_is_idempotent_and_counts_are_distinct(scene, monkeypatch):
    review, track, key = ready(scene); _, lib, p, *_ = scene
    snapshot = review.preview(track, key)['snapshot']
    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(lambda _: review.approve(track, key, snapshot), range(2)))
    assert ids[0] == ids[1] and len(review.history(track, key)) == 1
    product = snapshot['product']['id']
    assert p.statistics(track, product, 5)['published'] is None
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date(2026, 11, 13))
    qianfan.Qianfan(lib).ingest('2026-11-13', '2026-11-13', [], verified=True)
    stats = p.statistics(track, product, 5)
    assert (stats['published'], stats['making'], stats['pending'], stats['available'], stats['suggested']) == (0, 0, 0, 1, 4)


@pytest.mark.parametrize('change', ['copy', 'reorder', 'remove', 'product'])
def test_preview_race_rejected_and_prior_snapshot_preserved(scene, change):
    review, track, key = ready(scene); _, lib, p, *_ = scene
    snapshot = review.preview(track, key)['snapshot']; identity = review.approve(track, key, snapshot)
    if change == 'copy': Copywriting(lib).save(track, key, snapshot['copy_revision'], {'topics': '#新话题'})
    elif change == 'product':
        lib.db.submit(lambda c: c.execute('UPDATE products SET name=? WHERE id=?', ('更新商品', snapshot['product']['id']))).result()
    elif change == 'remove': p.set_active(track, key, snapshot['image_revision'], snapshot['images'][0]['slot_id'], False)
    else: p.reorder(track, key, snapshot['image_revision'], [im['slot_id'] for im in snapshot['images']])
    with pytest.raises(ValueError, match='已变化'): review.approve(track, key, snapshot)
    assert not review.available(track)
    history = review.history(track, key)
    assert history[0]['id'] == identity and not history[0]['valid'] and json.loads(history[0]['snapshot']) == snapshot
    assert p.list_drafts(track)[0]['review_state'] == '待审核'


def test_background_success_or_failure_does_not_invalidate_adopted_snapshot(scene):
    review, track, key = ready(scene); _, lib, p, processing, _, _, settings = scene
    snapshot = review.preview(track, key)['snapshot']; identity = review.approve(track, key, snapshot)
    jobs = submit(scene); processing.run(jobs, settings, runner=lambda *args, **kw: None)
    assert not review.preview(track, key)['errors']
    jobs = submit(scene); processing.run(jobs, settings, runner=success_runner)
    assert review.available(track) == []
    assert review.history(track,key)[0]['id'] == identity
    processing.adopt(track, key, p.detail(track,key)['draft']['revision'], jobs[0]['id'])
    assert review.available(track) == []


def test_corrupt_file_and_wrong_track_cannot_be_approved(scene):
    review, track, key = ready(scene); _, lib, *_ = scene
    snapshot = review.preview(track, key)['snapshot']
    (lib.root / snapshot['images'][0]['path']).write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='损坏'): review.approve(track, key, snapshot)
    with pytest.raises(ValueError, match='赛道'): review.approve('other', key, snapshot)


def test_restart_backup_restore_retains_current_and_old_snapshots(scene, tmp_path):
    review, track, key = ready(scene); runtime, lib, *_ = scene
    first = review.preview(track, key)['snapshot']; review.approve(track, key, first)
    Copywriting(lib).save(track, key, first['copy_revision'], {'body': '新的正文'})
    reviewed(lib,track,key,materialize=False)
    second = review.preview(track, key)['snapshot']; review.approve(track, key, second)
    archive = tmp_path/'review.zip'; lib.backup(archive); restored = tmp_path/'restored'; Library.restore(archive, restored)
    root = lib.root; runtime.close()
    for directory in (root, restored):
        reopened = Runtime(directory)
        try:
            service = Review(Library(reopened))
            assert len(service.history(track, key)) == 2
            assert service.available(track)[0]['content'] == second
            assert not service.preview(track, key)['errors']
        finally: reopened.close()


def test_schema5_upgrade_keeps_content_and_creates_backup(scene):
    runtime, lib, p, _, track, key, _ = scene
    root = lib.root; before = p.detail(track, key); runtime.close()
    c = sqlite3.connect(root/'xhs.sqlite3')
    for name, in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall(): c.execute('DROP TRIGGER '+name)
    c.execute('DROP TABLE track_browser_bindings');c.execute('DROP TABLE operation_events')
    for table in ('skill_attempts','skill_batches','skill_preferences','topic_aliases','topic_sources','topics','topic_preferences','draft_sources'): c.execute('DROP TABLE '+table)
    c.execute('DROP TABLE browser_fill_attempts'); c.execute('DROP TABLE publication_queue'); c.execute('DROP TABLE publication_records'); c.execute('DROP TABLE reviews'); (c.execute('DROP TABLE note_field_sampling'),c.execute('PRAGMA user_version=5')); c.commit(); c.close()
    reopened = Runtime(root)
    try:
        service = Review(Library(reopened))
        assert service.history(track, key) == []
        assert service.preview(track, key)['snapshot']['image_revision'] == before['draft']['revision']
        from xhs_assistant.schema import VERSION
        assert len(list((root/'backups').glob(f'before-v{VERSION}-*.sqlite3'))) == 1
    finally: reopened.close()


def test_restore_rejects_snapshot_that_points_to_wrong_image(scene, tmp_path):
    from zipfile import ZipFile, ZIP_DEFLATED
    from xhs_assistant.library import sha
    review, track, key = ready(scene); _, lib, *_ = scene
    review.approve(track, key, review.preview(track, key)['snapshot'])
    archive = tmp_path/'valid.zip'; lib.backup(archive)
    with ZipFile(archive) as z: files = {name: z.read(name) for name in z.namelist()}
    database = tmp_path/'tampered.sqlite3'; database.write_bytes(files['xhs.sqlite3'])
    c = sqlite3.connect(database)
    snap = json.loads(c.execute('SELECT snapshot FROM reviews').fetchone()[0]); snap['images'][0]['version_id'] = 'wrong'
    c.execute('UPDATE reviews SET snapshot=?', (json.dumps(snap),)); c.commit(); c.close()
    files['xhs.sqlite3'] = database.read_bytes()
    manifest = json.loads(files['manifest.json']); manifest['files']['xhs.sqlite3'] = sha(database)
    files['manifest.json'] = json.dumps(manifest).encode()
    bad = tmp_path/'bad.zip'
    with ZipFile(bad, 'w', ZIP_DEFLATED) as z:
        for name, data in files.items(): z.writestr(name, data)
    with pytest.raises(ValueError, match='审核快照'): Library.restore(bad, tmp_path/'rejected')
