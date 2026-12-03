import json
import sqlite3

import pytest

from xhs_assistant.ai_settings import crypt
from xhs_assistant.copywriting import Copywriting, FIELDS
from xhs_assistant.importers import Candidate
from xhs_assistant.library import Library
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime


@pytest.fixture
def setup(tmp_path):
    r = Runtime(tmp_path/'data'); lib = Library(r); s = Copywriting(lib)
    track = lib.save_track('耳饰'); other = lib.save_track('项链')
    product = lib.save_product(track, '00001', name='商品', features='银色')
    for t in (track, other):
        lib.import_items(t, [Candidate('note', str(i), f'标题{i}✨', f'正文{i}。', f'#话题{i}', source_key=str(i), fingerprint=str(i)) for i in range(3)])
    keys = Production(lib).create_plan(Production(lib).preview(track, product, 'spread', 5, 2))
    yield lib, s, track, other, product, keys
    r.close()


@pytest.mark.parametrize('mask', range(1, 8))
def test_random_selected_fields_and_sources_only(setup, mask):
    lib, s, track, other, _, keys = setup
    key = keys[0]
    selected = [f for i, f in enumerate(FIELDS) if mask & (1 << i)]
    s.save(track, key, 1, {f: '手动-'+f for f in FIELDS})
    before = s.get(track, key)['current']; old_sources = json.loads(before['sources'])
    preview = s.random_preview(track, selected)
    assert set(preview['values']) == set(selected) and len(set(preview['sources'].values())) == 1
    s.adopt_reference(track, key, 2, preview)
    after = s.get(track, key)['current']; sources = json.loads(after['sources'])
    for f in FIELDS:
        assert after[f] == (preview['values'][f] if f in selected else before[f])
        assert sources[f] == (preview['sources'][f] if f in selected else old_sources[f])
    with pytest.raises(ValueError): s.adopt_reference(track, key, 3, s.random_preview(other, selected))
    with pytest.raises(ValueError): s.get(other, key)


def test_random_empty_invalid_repeat_and_stale_preview(setup):
    lib, s, track, other, _, keys = setup
    for fields in ([], ['unknown'], ['title', 'title']):
        with pytest.raises(ValueError): s.random_preview(track, fields)
    preview = s.random_preview(track, ['title'])
    again = s.random_preview(track, ['title'], preview['sources']['title'])
    assert again['sources'] != preview['sources']
    s.save(track, keys[0], 1, {'body': '预览后修改'})
    with pytest.raises(ValueError, match='草稿已变化'): s.adopt_reference(track, keys[0], 1, preview)
    assert s.get(track, keys[0])['current']['body'] == '预览后修改'
    empty_track = lib.save_track('无参考')
    with pytest.raises(ValueError, match='没有'): s.random_preview(empty_track, ['title'])
    lib.import_items(empty_track, [Candidate('note', 'empty', '只有标题', '', '', source_key='empty', fingerprint='empty')])
    assert s.random_preview(empty_track, ['title'])['only_one']
    with pytest.raises(ValueError, match='没有'): s.random_preview(empty_track, ['body'])


def test_restart_backup_rules_and_sources(setup, tmp_path):
    lib, s, track, _, _, keys = setup; key = keys[0]
    prefs = s.preferences(track); prefs['mode'] = 'separate'; prefs['fields'] = ['title', 'body']
    s.save_preferences(track, prefs)
    s.adopt_reference(track, key, 1, s.random_preview(track, list(FIELDS)))
    s.save(track, key, 2, {'body': '保存的正文'})
    archive = tmp_path/'backup.zip'; lib.backup(archive); lib.runtime.close()
    restored = tmp_path/'restored'; Library.restore(archive, restored)
    for root in (lib.root, restored):
        r = Runtime(root)
        try:
            new = Copywriting(Library(r)); state = new.get(track, key)
            assert state['current']['body'] == '保存的正文' and len(state['history']) == 3
            assert new.preferences(track) == {'mode': 'separate', 'fields': ['title', 'body']}
        finally: r.close()


def test_upgrade_schema3_preserves_images_and_seeds_text(setup, tmp_path):
    lib, s, track, _, _, keys = setup
    target = tmp_path/'old'; target.mkdir(); path = target/'xhs.sqlite3'
    def backup(c):
        out = sqlite3.connect(path)
        try: c.backup(out)
        finally: out.close()
    lib.db.submit(backup).result()
    c = sqlite3.connect(path)
    for name, in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall(): c.execute('DROP TRIGGER '+name)
    c.execute('DROP TABLE operation_events')
    for table in ('track_browser_bindings', 'browser_fill_attempts', 'publication_queue', 'publication_records', 'reviews', 'image_jobs', 'copy_jobs', 'copy_history', 'copy_drafts', 'copy_preferences'): c.execute('DROP TABLE '+table)
    for table in ('skill_attempts','skill_batches','skill_preferences','topic_aliases','topic_sources','topics','topic_preferences','draft_sources','note_field_sampling'): c.execute('DROP TABLE '+table)
    c.execute('PRAGMA user_version=3'); c.commit(); c.close()
    r = Runtime(target)
    try:
        fresh = Copywriting(Library(r)).get(track, keys[0])
        assert fresh['current']['title'].startswith('标题') and fresh['current']['revision'] == 1
        assert len(Production(Library(r)).list_drafts(track)) == 2
        from xhs_assistant.schema import VERSION
        assert len(list((target/'backups').glob(f'before-v{VERSION}-*.sqlite3'))) == 1
    finally: r.close()


def test_dpapi_crypt_roundtrip():
    token = crypt('synthetic-secret')
    assert token and token != 'synthetic-secret'
    assert crypt(token, decrypt=True) == 'synthetic-secret'
