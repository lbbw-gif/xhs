import json
import sqlite3
from pathlib import Path

import pytest

from xhs_assistant.ai_client import ChatClient, DEFAULT_CONFIG, endpoint
from xhs_assistant.ai_settings import AISettings, crypt
from xhs_assistant.copywriting import Copywriting, FIELDS
from xhs_assistant.importers import Candidate
from xhs_assistant.library import Library
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime

CONFIG = {**DEFAULT_CONFIG, 'api_key': 'synthetic-secret', 'json_mode': True, 'temperature': .7}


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


class Reply:
    def __init__(self, value): self.raw = json.dumps(value, ensure_ascii=False).encode('utf-8')
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, limit): return self.raw[:limit]


class RecordingOpener:
    def __init__(self): self.requests = []
    def open(self, req, timeout):
        payload = json.loads(req.data); self.requests.append((req, payload))
        user = payload['messages'][1]['content']
        field = next(f for f in FIELDS if f'{{"{f}":"改写结果"}}' in user)
        return Reply({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({field: '新'+field})}}]})


@pytest.mark.parametrize('mask', range(1, 8))
def test_each_field_is_separate_latest_draft_and_unselected_unchanged(setup, mask):
    lib, s, track, _, _, keys = setup; key = keys[0]
    row = s.get(track, key)['current']
    values = {f: '最新-'+f for f in FIELDS}; s.save(track, key, row['revision'], values)
    selected = [f for i, f in enumerate(FIELDS) if mask & (1 << i)]
    prompts = {f: '只改'+f for f in FIELDS}
    opener = RecordingOpener(); client = ChatClient(CONFIG, opener)
    job, payload = s.start_job(track, key, selected, prompts, CONFIG)
    s.run_job(job, payload, CONFIG, client)
    assert len(opener.requests) == len(selected)
    for (req, body), f in zip(opener.requests, selected):
        assert req.full_url.endswith('/v1/chat/completions')
        assert req.get_header('Authorization') == 'Bearer synthetic-secret'
        assert body['response_format'] == {'type': 'json_object'} and body['temperature'] == .7
        from xhs_assistant.content_policies import topic_rule
        assert body['messages'][0]['content'] == (topic_rule(prompts[f]) if f=='topics' else prompts[f])
        assert values[f] in body['messages'][1]['content']
        assert all(values[other] not in body['messages'][1]['content'] for other in FIELDS if other != f)
    assert {f: s.get(track, key)['current'][f] for f in FIELDS} == values
    s.adopt_job(track, key, 2, job)
    updated = s.get(track, key)['current']
    assert all(updated[f] == ('新'+f if f in selected else values[f]) for f in FIELDS)
    assert 'synthetic-secret' not in lib.query('SELECT input FROM copy_jobs')[0]['input']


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


def test_manual_edit_and_product_change_require_explicit_conflict_adoption(setup):
    lib, s, track, _, product, keys = setup; key = keys[0]
    job, payload = s.start_job(track, key, ['title'], s.preferences(track)['prompts'], CONFIG)
    s.save(track, key, 1, {'title': '手工标题', 'body': '手工正文'})
    s.run_job(job, payload, CONFIG, ChatClient(CONFIG, RecordingOpener()))
    with pytest.raises(ValueError, match='生成后草稿'): s.adopt_job(track, key, 2, job)
    s.adopt_job(track, key, 2, job, force=True)
    assert s.get(track, key)['current']['body'] == '手工正文'
    job, payload = s.start_job(track, key, ['title'], s.preferences(track)['prompts'], CONFIG)
    lib.save_product(track, '00001', name='商品新特征', product_id=product)
    s.run_job(job, payload, CONFIG, ChatClient(CONFIG, RecordingOpener()))
    with pytest.raises(ValueError, match='生成后草稿'): s.adopt_job(track, key, 3, job)


def test_failure_partial_result_never_adopted_and_no_retry(setup):
    lib, s, track, _, _, keys = setup; key = keys[0]
    class Fails:
        calls = []
        def rewrite(self, f, *args):
            self.calls.append(f)
            if f == 'body': raise ValueError('模拟失败 synthetic-secret')
            return '结果'
    client = Fails(); job, payload = s.start_job(track, key, list(FIELDS), s.preferences(track)['prompts'], CONFIG)
    s.run_job(job, payload, CONFIG, client)
    assert client.calls == ['title', 'body']
    record = s.get(track, key)['jobs'][0]; assert record['state'] == 'failed' and 'synthetic-secret' not in record['error']
    with pytest.raises(ValueError): s.adopt_job(track, key, 1, job)
    assert s.get(track, key)['current']['revision'] == 1


def test_adopting_old_candidate_restores_only_its_actual_field_sources(setup):
    lib, s, track, _, _, keys = setup; key = keys[0]
    job, payload = s.start_job(track, key, ['title'], s.preferences(track)['prompts'], CONFIG)
    s.run_job(job, payload, CONFIG, ChatClient(CONFIG, RecordingOpener()))
    old_source = payload['sources']['title']
    note = next(n for n in lib.list_notes(track) if lib.note_versions(n['id'])[0]['id'] != old_source)
    source = lib.note_versions(note['id'])[0]
    preview = {'values': {f: source[f] for f in FIELDS}, 'sources': {f: source['id'] for f in FIELDS}}
    s.adopt_reference(track, key, 1, preview)
    s.adopt_job(track, key, 2, job, force=True)
    sources = json.loads(s.get(track, key)['current']['sources'])
    assert sources['title'] == old_source and sources['body'] == source['id'] and sources['topics'] == source['id']


def test_restart_backup_jobs_rules_sources_and_unfinished_never_auto_resume(setup, tmp_path):
    lib, s, track, _, _, keys = setup; key = keys[0]
    prefs = s.preferences(track); prefs['mode'] = 'separate'; prefs['prompts']['body'] = '保持原文'
    s.save_preferences(track, prefs)
    s.adopt_reference(track, key, 1, s.random_preview(track, list(FIELDS)))
    s.save(track, key, 2, {'body': '保存的正文'})
    job, payload = s.start_job(track, key, ['body'], prefs['prompts'], CONFIG)
    with pytest.raises(ValueError): s.start_job(track, key, ['title'], prefs['prompts'], CONFIG)
    archive = tmp_path/'backup.zip'; lib.backup(archive); lib.runtime.close()
    restored = tmp_path/'restored'; Library.restore(archive, restored)
    for root in (lib.root, restored):
        r = Runtime(root)
        try:
            new = Copywriting(Library(r)); state = new.get(track, key)
            assert state['current']['body'] == '保存的正文' and len(state['history']) == 3
            assert state['jobs'][0]['state'] == 'interrupted'
            assert new.preferences(track)['prompts']['body'] == '保持原文'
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


@pytest.mark.parametrize('reply', [
    {}, {'choices': []}, {'choices': [{'finish_reason': 'length', 'message': {'content': '{"title":"截断"}'}}]},
    {'choices': [{'message': {'content': '{"title":""}'}}]},
    {'choices': [{'message': {'content': '{"title":"标题","body":"越界"}'}}]},
])
def test_malformed_and_truncated_results_are_rejected(reply):
    class Opener:
        def open(self, *args, **kwargs): return Reply(reply)
    with pytest.raises(ValueError): ChatClient(CONFIG, Opener()).rewrite('title', '原文', '规则', {})


def test_endpoint_compatibility_optional_parameters_and_dpapi(tmp_path):
    assert endpoint('https://test.invalid/v1/') == endpoint('https://test.invalid/v1/chat/completions')
    opener = RecordingOpener(); ChatClient({**CONFIG, 'json_mode': False, 'temperature': None}, opener).rewrite('title', '原文', '规则', {})
    assert 'response_format' not in opener.requests[0][1] and 'temperature' not in opener.requests[0][1]
    store = AISettings(tmp_path); store.save(CONFIG)
    assert 'synthetic-secret' not in store.path.read_text(encoding='utf-8')
    assert store.load() == CONFIG
    old = tmp_path/'old-settings.json'
    old.write_text(json.dumps({'BaseUrl': CONFIG['base_url'], 'Model': CONFIG['model'], 'ApiKeyEncrypted': crypt(CONFIG['api_key']), 'TitlePrompt': '保留标题'}), encoding='utf-8')
    before = old.read_bytes(); imported, prompts = store.import_old(old)
    assert imported['api_key'] == CONFIG['api_key'] and prompts['title'] == '保留标题' and old.read_bytes() == before


def test_timeout_is_reported_without_repeated_paid_request():
    class TimeoutOpener:
        count = 0
        def open(self, *args, **kwargs):
            self.count += 1
            raise TimeoutError('untrusted provider details')
    opener = TimeoutOpener()
    with pytest.raises(ValueError, match='未自动重试'):
        ChatClient(CONFIG, opener).rewrite('title', '原文', '规则', {})
    assert opener.count == 1
