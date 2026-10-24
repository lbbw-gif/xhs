import pytest
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.importers import Candidate
from xhs_assistant.topics import Topics, parse_topics, body_topics, clean_body


def test_topic_parsing():
    assert parse_topics('耳环, 珍珠，耳环；#穿搭[话题]#\n日常') == ['耳环','珍珠','穿搭','日常']
    assert body_topics('正文 #耳环[话题]# #普通符号') == ['耳环']
    assert clean_body('正文 #耳环[话题]#') == '正文'


def test_pool_sync_disabled_and_isolation(tmp_path):
    r = Runtime(tmp_path/'data'); lib = Library(r); svc = Topics(lib)
    try:
        track = lib.save_track('耳饰'); other = lib.save_track('其他')
        lib.import_items(track,[Candidate('note','a','A','正文 #日常[话题]#',topics='耳环,珍珠',source_key='a',fingerprint='1'),
                                Candidate('note','b','B','正文',topics='珍珠,穿搭',source_key='b',fingerprint='1')])
        pool = svc.list(track)
        assert {p['name'] for p in pool} == {'耳环','珍珠','穿搭'}
        assert next(p for p in pool if p['name']=='珍珠')['source_count'] == 2
        key = next(p['id'] for p in pool if p['name']=='珍珠')
        svc.set_enabled(track,key,False)
        lib.import_items(track,[Candidate('note','a','A2','新正文',topics='珍珠,新话题',source_key='a',fingerprint='2')])
        assert not next(p for p in svc.list(track) if p['id']==key)['enabled']
        assert {t['name'] for t in svc.sample(track,10)['items']} == {'穿搭','新话题'}
        assert svc.list(other) == []
        with pytest.raises(ValueError): svc.set_enabled(other,key,True)
        svc.add(track,'手动,手动'); svc.save_quantity(track,3)
        assert svc.quantity(track)==3
        sample=svc.sample(track)
        assert len(sample['items'])==3
        lib.db.submit(lambda c: svc.validate(c,track,sample)).result()
        lib.delete_notes(track,[n['id'] for n in lib.list_notes(track)])
        assert [t['name'] for t in svc.sample(track)['items']] == ['手动']
        archive=lib.backup(tmp_path/'backup.zip')
        lib.restore(archive,tmp_path/'restored')
        restored=Runtime(tmp_path/'restored')
        try: assert Topics(Library(restored)).quantity(track)==3
        finally: restored.close()
    finally: r.close()


def test_schema11_migration_extracts_existing_topics_without_changing_notes(tmp_path):
    r=Runtime(tmp_path/'old');lib=Library(r);track=lib.save_track('耳饰')
    lib.import_items(track,[Candidate('note','old','旧标题','旧正文 #正文话题[话题]#',topics='旧话题',source_key='old',fingerprint='old')])
    before=lib.query('SELECT * FROM note_versions')
    for table in ('skill_attempts','skill_batches','skill_preferences','topic_aliases','topic_sources','topics','topic_preferences','draft_sources'):
        lib.db.submit(lambda c,t=table:c.execute('DROP TABLE '+t)).result()
    lib.db.submit(lambda c:(c.execute('DROP TABLE note_field_sampling'),c.execute('PRAGMA user_version=11'))).result();r.close()
    r=Runtime(tmp_path/'old');lib=Library(r)
    try:
        assert lib.query('SELECT * FROM note_versions')==before
        assert {t['name'] for t in Topics(lib).list(track)}=={'旧话题'}
        from xhs_assistant.storage import SCHEMA_VERSION
        assert list((tmp_path/'old'/'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'))
    finally:r.close()
