import json
import sqlite3
from zipfile import ZipFile, ZIP_DEFLATED

import pytest
from PIL import Image

from xhs_assistant.importers import Candidate, ImageInput
from xhs_assistant.library import Library, sha
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime, SCHEMA_VERSION


@pytest.fixture
def setup(tmp_path):
    runtime = Runtime(tmp_path/'data'); library = Library(runtime)
    track = library.save_track('耳饰'); other = library.save_track('项链')
    product = library.save_product(track, '000123', name='银色耳饰')
    photos = []
    for i, color in enumerate(['red', 'blue', 'green']):
        path = tmp_path/f'{i}.png'; Image.new('RGB', (50, 60), color).save(path); photos.append(ImageInput(str(path)))
    for t in (track, other):
        library.import_items(t, [Candidate('note', 'n1', '参考标题', '正文', images=photos[:2], source_key='n1', fingerprint='v1')])
    yield library, Production(library), track, other, product, photos
    runtime.close()


def create(service, track, product, count=1):
    return service.create_plan(service.preview(track, product, 'spread', 5, count))


def test_unknown_baseline_zero_and_suggestions_are_distinct(setup):
    lib, s, track, _, product, _ = setup
    unknown = s.statistics(track, product, 5)
    assert unknown['published'] is None and unknown['suggested'] is None
    s.save_baseline(track, product, 0, '2026-09-22')
    assert s.statistics(track, product, 5)['suggested'] == 5
    create(s, track, product, 3)
    assert s.statistics(track, product, 5)['suggested'] == 2
    s.save_baseline(track, product, 2, '2026-09-22')
    stats = s.statistics(track, product, 5)
    assert stats['gap'] == 3 and stats['suggested'] == 0 and stats['making'] == 3
    s.save_baseline(track, product, None, '2026-09-22')
    assert s.statistics(track, product, 5)['published'] is None
    assert len(lib.query('SELECT * FROM publication_baselines')) == 3


def test_thirty_tasks_reuse_references_and_no_publication_capacity(setup):
    lib, s, track, other, product, _ = setup
    keys = create(s, track, product, 30)
    assert len(set(keys)) == 30 and len(s.list_drafts(track)) == 30 and s.list_drafts(other) == []
    assert len({s.detail(track, k)['draft']['source_version_id'] for k in keys}) == 1
    assert s.statistics(track, product)['making'] == 30
    assert s.statistics(track, product)['available'] == 0
    boost = s.preview(track, product, 'boost', None, 7); s.create_plan(boost)
    assert s.statistics(track, product)['making'] == 37
    assert all(r['mode'] == 'boost' for r in s.list_drafts(track)[:7])
    with pytest.raises(ValueError): s.detail(other, keys[0])


def test_bad_cross_track_plan_rolls_back_all_items(setup):
    lib, s, track, other, product, _ = setup
    preview = s.preview(track, product, 'spread', 5, 2)
    preview['entries'][1]['source_version_id'] = s.references(other)[0]['id']
    with pytest.raises(ValueError): s.create_plan(preview)
    assert s.list_drafts(track) == [] and lib.query('SELECT * FROM production_plans') == []


def test_manual_versions_order_removal_restart_and_backup(setup, tmp_path):
    lib, s, track, _, product, photos = setup
    before = [Path(i.location).read_bytes() for i in photos]
    key = create(s, track, product)[0]; detail = s.detail(track, key)
    slots = [slot['id'] for slot in detail['slots']]
    s.import_images(track, key, 1, photos[:2], slots)
    old = s.detail(track, key); first_version = old['slots'][0]['adopted_version_id']
    untouched = old['slots'][1]['adopted_version_id']
    s.import_images(track, key, 2, [photos[2]], [slots[0]])
    new = s.detail(track, key)
    assert len(new['slots'][0]['versions']) == 2
    assert new['slots'][1]['adopted_version_id'] == untouched
    s.reorder(track, key, 3, slots[::-1])
    s.adopt(track, key, 4, slots[0], first_version)
    s.set_active(track, key, 5, slots[1], False)
    assert s.list_drafts(track)[0]['image_count'] == 1
    s.set_active(track, key, 6, slots[1], True)
    assert s.statistics(track, product)['making'] == 1 and s.statistics(track, product)['available'] == 0
    expected = s.detail(track, key)
    assert len(expected['revisions']) == 7
    archive = tmp_path/'backup.zip'; lib.backup(archive)
    restored = tmp_path/'restored'; Library.restore(archive, restored)
    lib.runtime.close()
    for root in (lib.root, restored):
        r = Runtime(root)
        try:
            saved = Production(Library(r)).detail(track, key)
            assert saved['draft']['product_id'] == product and saved['product']['external_id'] == '000123'
            assert saved['draft']['revision'] == 7
            assert [x['adopted_version_id'] for x in saved['slots']] == [x['adopted_version_id'] for x in expected['slots']]
            assert len(saved['revisions']) == 7 and Library(r).audit_assets()['damaged'] == []
        finally: r.close()
    assert [Path(i.location).read_bytes() for i in photos] == before


from pathlib import Path


def test_stale_revisions_cross_slot_versions_and_invalid_images(setup, tmp_path):
    lib, s, track, _, product, photos = setup
    a, b = create(s, track, product, 2)
    slot_a = s.detail(track, a)['slots'][0]['id']; slot_b = s.detail(track, b)['slots'][0]['id']
    s.import_images(track, a, 1, [photos[2]], [slot_a])
    with pytest.raises(ValueError): s.reorder(track, a, 1, [])
    with pytest.raises(ValueError): s.import_images(track, b, 1, [photos[2]], [slot_a])
    version = s.detail(track, a)['slots'][0]['adopted_version_id']
    with pytest.raises(ValueError): s.adopt(track, b, 1, slot_b, version)
    bad = tmp_path/'bad.png'; bad.write_text('not image')
    with pytest.raises(Exception): s.import_images(track, b, 1, [photos[2], ImageInput(str(bad))])
    assert s.detail(track, b)['draft']['revision'] == 1
    assert all(not x['versions'] for x in s.detail(track, b)['slots'])


def test_direct_import_unknown_source_and_reference_change_preserves_results(setup):
    lib, s, track, _, product, photos = setup
    preview = s.preview(track, product, 'spread', 5, 1)
    preview['entries'][0] = {'source_version_id': None, 'images': []}
    key = s.create_plan(preview)[0]
    s.import_images(track, key, 1, photos)
    assert s.detail(track, key)['source'] is None
    ref = s.references(track)[0]
    s.change_reference(track, key, 2, ref['id'], json.loads(ref['images'])[::-1])
    detail = s.detail(track, key)
    assert sum(x['active'] for x in detail['slots']) == 2
    assert sum(bool(x['versions']) for x in detail['slots']) == 3
    assert all(x['adopted_version_id'] is None for x in detail['slots'] if x['active'])


def test_m1_backup_restore_and_upgrade_preserve_original(setup, tmp_path):
    lib, _, track, _, product, _ = setup
    # Construct a genuine schema-2 snapshot containing only M1 tables.
    archive = tmp_path/'current.zip'; lib.backup(archive)
    with ZipFile(archive) as z: content = {n: z.read(n) for n in z.namelist()}
    dbpath = tmp_path/'old.sqlite3'; dbpath.write_bytes(content['xhs.sqlite3'])
    c = sqlite3.connect(dbpath)
    for name, in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall(): c.execute('DROP TRIGGER '+name)
    c.execute('DROP TABLE operation_events')
    for table in ['browser_fill_attempts','publication_queue','publication_records','reviews','image_jobs','copy_jobs','copy_history','copy_drafts','copy_preferences','draft_revisions','image_versions','image_slots','drafts','plan_items','production_plans','publication_baselines']:
        c.execute('DROP TABLE '+table)
    c.execute('PRAGMA user_version=2'); c.commit(); c.close()
    content['xhs.sqlite3'] = dbpath.read_bytes()
    manifest = json.loads(content['manifest.json']); manifest['schema'] = 2; manifest['files']['xhs.sqlite3'] = sha(dbpath)
    content['manifest.json'] = json.dumps(manifest).encode()
    old = tmp_path/'m1.zip'
    with ZipFile(old, 'w', ZIP_DEFLATED) as z:
        for name, data in content.items(): z.writestr(name, data)
    original = old.read_bytes(); target = tmp_path/'upgraded'
    Library.restore(old, target); r = Runtime(target)
    try:
        assert r.db.health().result()['schema_version'] == SCHEMA_VERSION
        assert Library(r).list_products(track)[0]['id'] == product
        assert len(list((target/'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'))) == 1
    finally: r.close()
    assert old.read_bytes() == original
