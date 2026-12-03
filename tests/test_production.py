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


def test_delete_tasks_cleans_plan_and_unlocks_product_preserving_files(setup):
    lib,s,track,other,product,photos=setup
    keys=create(s,track,product,2)
    detail=s.detail(track,keys[0])
    s.import_images(track,keys[0],detail['draft']['revision'],photos[:1])
    lib.db.submit(lambda c: c.executemany(
        'INSERT INTO publication_queue VALUES (?,?)', [(key, 'now') for key in keys])).result()
    assets=lib.query('SELECT * FROM assets');notes=lib.list_notes(track)
    files={str(p):p.read_bytes() for p in lib.paths([a['id'] for a in assets])}
    with pytest.raises(ValueError):s.delete_tasks(other,keys)
    with pytest.raises(ValueError):s.delete_tasks(track,[keys[0],'missing'])
    assert len(s.list_drafts(track))==2
    assert s.delete_tasks(track,[keys[0]])==1
    assert len(lib.query('SELECT * FROM plan_items'))==1
    assert len(s.list_drafts(track))==1
    assert s.delete_tasks(track,[keys[1]])==1
    lib.delete_product(track,product)
    for table in ('drafts','plan_items','production_plans','image_slots','image_versions',
                  'copy_drafts','copy_history','draft_revisions','publication_queue'):
        assert lib.query('SELECT * FROM '+table)==[]
    assert lib.list_notes(track)==notes and lib.query('SELECT * FROM assets')==assets
    from pathlib import Path
    assert all(Path(p).read_bytes()==data for p,data in files.items())
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_delete_tasks_refuses_uncertain_publication_and_rolls_back_batch(setup):
    lib,s,track,_,product,_=setup;keys=create(s,track,product,2)
    lib.db.submit(lambda c:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
                                    ('receipt',keys[1],'uncertain','{}','now'))).result()
    with pytest.raises(ValueError,match='发布结果待核实'):s.delete_tasks(track,keys)
    assert len(s.list_drafts(track))==2


@pytest.mark.parametrize('kind',['copy','image'])
def test_delete_tasks_refuses_active_jobs(setup,kind):
    lib,s,track,_,product,_=setup;keys=create(s,track,product,2)
    key=keys[1]
    def seed(c):
        if kind=='copy':
            c.execute("INSERT INTO copy_jobs VALUES ('job',?,'{}','{}','running','','now','now')",(key,))
        else:
            slot=c.execute('SELECT id,source_asset_id FROM image_slots WHERE draft_id=? LIMIT 1',(key,)).fetchone()
            c.execute("INSERT INTO image_jobs VALUES ('job',?,?,?,NULL,NULL,'queued','','{}','now','now')",(key,*slot))
    lib.db.submit(seed).result()
    with pytest.raises(ValueError,match='正在处理'):s.delete_tasks(track,keys)
    assert len(s.list_drafts(track))==2


def test_backup_and_reopen_release_legacy_ownership_preserving_receipts(setup, tmp_path):
    from xhs_assistant.publication_history import PublicationHistory

    lib, production, track, _, product, _ = setup
    pending, published = create(production, track, product, 2)
    snapshot = dict(draft_id=pending, track_id=track, product={'id': product}, images=[])

    def seed(c):
        c.execute('INSERT INTO track_browser_bindings VALUES (?,?)', (track, 7))
        c.execute("INSERT INTO browser_fill_attempts VALUES ('attempt',?,?,'running','','','{}','now','now')",
                  (pending, json.dumps(snapshot)))
        c.executemany("INSERT INTO publication_records VALUES (?,?,?,'{}','now')",
                      [('attempt', pending, 'uncertain'), ('published', published, 'succeeded')])
        c.execute("INSERT INTO publication_plans VALUES ('legacy',?,'running',1,1,0,0,0,0,'now','now')", (track,))
        c.execute("INSERT INTO publication_plan_windows(plan_id,sequence,position,quantity) VALUES ('legacy',1,0,1)")
        c.execute("""INSERT INTO publication_plan_items VALUES
            ('legacy-item','legacy',?,1,0,'legacy snapshot','running','attempt','')""", (pending,))
        c.execute("INSERT INTO publication_execution_owner VALUES (1,'legacy')")
        c.execute("INSERT INTO publication_reservations VALUES (?,'legacy-item')", (pending,))

    lib.db.submit(seed).result()
    evidence = lib.query('SELECT * FROM publication_records ORDER BY id')
    archive = tmp_path / 'legacy.zip'
    lib.backup(archive)
    root = Library.restore(archive, tmp_path / 'restored')
    for _ in range(2):
        runtime = Runtime(root)
        try:
            restored = Library(runtime)
            assert restored.query('SELECT * FROM publication_records ORDER BY id') == evidence
            assert restored.query('SELECT * FROM publication_reservations') == []
            assert restored.query('SELECT * FROM publication_execution_owner') == []
            assert restored.query('SELECT id,state FROM browser_fill_attempts') == [{'id': 'attempt', 'state': 'interrupted'}]
            assert restored.query('SELECT track_id,sequence FROM track_browser_bindings') == [{'track_id': track, 'sequence': 7}]
            assert restored.query('SELECT state,revision FROM publication_plans') == [{'state': 'paused', 'revision': 2}]
            assert restored.query('SELECT state FROM publication_plan_items') == [{'state': 'uncertain'}]
            assert restored.query('PRAGMA foreign_key_check') == []
            assert {r['id']: r['publication_status'] for r in Production(restored).list_drafts(track)} == {
                pending: '待核实', published: '已发布'}
            assert {r['record_id'] for r in PublicationHistory(restored).list(track, state='')} == {'attempt', 'published'}
        finally:
            runtime.close()


def test_schema16_upgrade_keeps_legacy_queue_receipts_and_binding_conflicts(setup):
    lib, production, track, other, product, _ = setup
    draft, = create(production, track, product)

    def seed(c):
        c.execute('INSERT INTO publication_queue VALUES (?,?)', (draft, 'now'))
        c.execute("INSERT INTO publication_records VALUES ('receipt',?,'failed','{}','now')", (draft,))
        c.executemany('INSERT INTO track_browser_bindings VALUES (?,7)', [(track,), (other,)])

    lib.db.submit(seed).result()
    root = lib.runtime.root
    lib.runtime.close()
    with sqlite3.connect(root / 'xhs.sqlite3') as c:
        for table in ('publication_execution_owner', 'publication_item_images', 'publication_draft_targets',
                      'publication_reservations', 'publication_plan_items', 'publication_plan_windows',
                      'publication_plans', 'note_field_sampling'):
            c.execute(f'DROP TABLE {table}')
        c.execute('PRAGMA user_version=16')

    runtime = Runtime(root)
    try:
        restored = Library(runtime)
        assert runtime.db.health().result()['schema_version'] == SCHEMA_VERSION
        assert restored.query('SELECT draft_id FROM publication_queue') == [{'draft_id': draft}]
        assert restored.query('SELECT id FROM publication_records') == [{'id': 'receipt'}]
        assert {r['track_id'] for r in restored.query('SELECT track_id FROM track_browser_bindings WHERE sequence=7')} == {track, other}
        assert not restored.query('SELECT * FROM publication_plans')
        assert not restored.query('PRAGMA foreign_key_check')
        assert list((root / 'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'))
    finally:
        runtime.close()


def test_restore_rejects_rehashed_corrupt_legacy_attempt(setup, tmp_path):
    from contextlib import closing
    from hashlib import sha256
    from xhs_assistant.library import encode
    from xhs_assistant.operation_log import safe_text

    lib, production, track, _, product, _ = setup
    draft, = create(production, track, product)
    snapshot = encode(dict(draft_id=draft, track_id=track, product={'id': product}, images=[]))
    lib.db.submit(lambda c: c.execute(
        "INSERT INTO browser_fill_attempts VALUES ('old-attempt',?,?,'filled','','','{}','now','now')",
        (draft, snapshot))).result()
    archive = tmp_path / 'good.zip'
    lib.backup(archive)
    with ZipFile(archive) as z:
        members = {name: z.read(name) for name in z.namelist()}
    database = tmp_path / 'corrupt.sqlite3'
    database.write_bytes(members['xhs.sqlite3'])
    with closing(sqlite3.connect(database)) as c, c:
        c.create_function('log_safe', 1, safe_text, deterministic=True)
        c.execute("UPDATE browser_fill_attempts SET snapshot=json_set(snapshot,'$.track_id','wrong')")
    members['xhs.sqlite3'] = database.read_bytes()
    manifest = json.loads(members['manifest.json'])
    manifest['files']['xhs.sqlite3'] = sha256(members['xhs.sqlite3']).hexdigest()
    members['manifest.json'] = encode(manifest)
    corrupted = tmp_path / 'corrupt.zip'
    with ZipFile(corrupted, 'w', ZIP_DEFLATED) as z:
        for name, content in members.items():
            z.writestr(name, content)
    with pytest.raises(ValueError, match='填写快照'):
        Library.restore(corrupted, tmp_path / 'rejected')
    assert (tmp_path / 'rejected' / 'RESTORE_FAILED.txt').is_file()


def test_qianfan_daily_dispatch_migration_keeps_legacy_evidence(setup, tmp_path):
    from contextlib import closing
    from xhs_assistant.qianfan import matching_dispatches

    library, production, track, _, product, _ = setup
    draft, = create(production, track, product)
    note_id = 'a' * 24
    library.db.submit(lambda c: c.execute('INSERT INTO qianfan_dispatch VALUES (?,?,?,?,?,?,?)',
        (draft, 'old-version', '123', '000123', '旧标题', '2026-11-19T11:00:00+08:00', '{}'))).result()
    copied_root = tmp_path / 'legacy'
    copied_root.mkdir()
    def make_legacy_copy(c):
        with closing(sqlite3.connect(copied_root / 'xhs.sqlite3')) as target:
            c.backup(target)
            with target:
                target.execute('DROP TABLE qianfan_dispatch_days')
                target.execute('PRAGMA user_version=22')

    library.db.submit(make_legacy_copy).result()

    runtime = Runtime(copied_root)
    try:
        def read(c):
            c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                      (note_id, '123', '测试账号', '旧标题', '2026-11-19T13:00:00+08:00'))
            c.execute('INSERT INTO qianfan_products VALUES (?,?)', (note_id, '000123'))
            note = {'id': note_id, 'account_id': '123', 'account_name': '测试账号',
                    'published_at': '2026-11-19T13:00:00+08:00'}
            return matching_dispatches(c, note, {'测试账号': {'123'}})

        receipt, = runtime.db.submit(read).result()
        assert receipt['draft_id'] == draft and receipt['sent_at'] == '2026-11-19T11:00:00+08:00'
        assert runtime.db.health().result()['schema_version'] == SCHEMA_VERSION
        assert len(list((copied_root / 'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'))) == 1
    finally:
        runtime.close()


def test_qianfan_coverage_zero_and_suggestions_are_distinct(setup, monkeypatch):
    from datetime import date
    from xhs_assistant import qianfan
    lib, s, track, _, product, _ = setup
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date(2026, 11, 14))
    ledger = qianfan.Qianfan(lib)
    ledger.ingest('2026-11-14', '2026-11-13', [], verified=True)
    assert s.statistics(track, product, 5)['published'] is None
    ledger.ingest('2026-11-13', '2026-11-13', [], verified=True)
    assert s.statistics(track, product, 5)['suggested'] is None
    ledger.ingest('2026-11-14', '2026-11-14', [], verified=True)
    assert s.statistics(track, product, 5)['suggested'] == 5
    create(s, track, product, 3)
    assert s.statistics(track, product, 5)['suggested'] == 2


@pytest.mark.parametrize('mode', ['id', 'historical_nickname', 'ambiguous_nickname'])
def test_qianfan_reconciliation_is_idempotent(setup, monkeypatch, mode):
    from datetime import date
    from xhs_assistant import qianfan
    lib, s, track, _, product, _ = setup
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date(2026, 11, 13))
    draft, = create(s, track, product)
    external = 'a' * 24
    published = '2026-11-13T20:33:28'
    title = '鸢尾花'
    snapshot = {'copy': {'title': title}, 'product': {'external_id': external}, 'images': []}
    def seed(c):
        c.execute('UPDATE products SET external_id=? WHERE id=?', (external, product))
        c.execute("INSERT INTO browser_fill_attempts VALUES ('attempt',?,'{}','running','','','{}','now','now')", (draft,))
        c.execute("INSERT INTO publication_plans VALUES ('legacy',?,'running',1,1,0,0,0,0,'now','now')", (track,))
        c.execute("INSERT INTO publication_plan_windows(plan_id,sequence,position,quantity) VALUES ('legacy',1,0,1)")
        c.execute("""INSERT INTO publication_plan_items VALUES
            ('legacy-item','legacy',?,1,0,'{}','running','attempt','')""", (draft,))
        c.execute("INSERT INTO publication_execution_owner VALUES (1,'legacy')")
        c.execute("INSERT INTO publication_reservations VALUES (?,'legacy-item')", (draft,))
        c.execute("INSERT INTO publication_queue VALUES (?,'now')", (draft,))
        c.execute("INSERT INTO publication_draft_targets VALUES (?,1,'legacy-profile',0,'now')", (draft,))
        c.execute('INSERT INTO qianfan_dispatch VALUES (?,?,?,?,?,?,?)',
                  (draft, 'v1', '123', external, title, published, json.dumps(snapshot)))
        if mode != 'id':
            c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                      ('c'*24, '123', 'Sylux', '历史笔记', published))
        if mode == 'ambiguous_nickname':
            c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                      ('d'*24, '456', 'Sylux', '同名账号的笔记', published))
    lib.db.submit(seed).result()
    ledger = qianfan.Qianfan(lib)
    entry = dict(id='b' * 24, account_id='123', account_name='Sylux', title=title,
                 published_at=published, products=[external])
    if mode != 'id':
        del entry['account_id']
    for _ in range(2):
        ledger.ingest('2026-11-13', '2026-11-13', [entry], verified=True)
    if mode == 'ambiguous_nickname':
        assert not lib.query('SELECT * FROM publication_records')
        return
    assert len(lib.query('SELECT * FROM publication_records')) == 1
    assert lib.query('SELECT draft_id FROM publication_queue') == [{'draft_id': draft}]
    assert s.statistics(track, product, 5)['suggested'] == 4
    s.delete_tasks(track, [draft])
    assert lib.query('SELECT draft_id FROM qianfan_notes WHERE id=?', (entry['id'],)) == [{'draft_id': None}]
    assert s.statistics(track, product, 5)['published'] == 1
    for table in ('publication_plans', 'publication_plan_items', 'publication_plan_windows',
                  'publication_draft_targets', 'publication_execution_owner', 'publication_reservations',
                  'browser_fill_attempts', 'publication_queue'):
        assert lib.query(f'SELECT * FROM {table}') == []
    assert lib.query('PRAGMA foreign_key_check') == []


@pytest.mark.parametrize('sent_at,dispatch_title,second_draft,linked', [
    ('2026-11-19T23:55:00+08:00', '星星耳扣', False, True),
    ('2026-11-20T00:09:00+08:00', '星星耳扣', False, False),
    ('2026-11-20T00:21:00+08:00', '星星耳扣', False, False),
    ('2026-11-17T23:59:00+08:00', '星星耳扣', False, False),
    ('2026-11-19T23:55:00+08:00', '星星耳扣✨', False, False),
    ('2026-11-19T23:55:00+08:00', '星星耳扣', True, False),
    ('2026-11-19T23:55:00+08:00', '星星耳扣', 'already_linked', True),
])
def test_qianfan_window_preserves_exact_unique_matching(setup, sent_at, dispatch_title, second_draft, linked):
    from xhs_assistant.qianfan import reconcile, record_dispatch

    library, production, track, _, product, _ = setup
    drafts = create(production, track, product, 2 if second_draft else 1)
    note = 'a' * 24
    external = 'b' * 24

    def seed_and_reconcile(c):
        c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                  (note, '', '账号昵称', '星星耳扣', '2026-11-20T00:05:00'))
        c.execute('INSERT INTO qianfan_products VALUES (?,?)', (note, external))
        record_dispatch(c, drafts[0], 'v1', 'nickname:账号昵称', external, dispatch_title, sent_at, '{}')
        if second_draft:
            record_dispatch(c, drafts[1], 'v1', 'nickname:账号昵称', external, dispatch_title,
                            '2026-11-18T23:55:00+08:00', '{}')
        if second_draft == 'already_linked':
            c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,?)',
                      ('c' * 24, '', '账号昵称', '星星耳扣', '2026-11-19T00:05:00', drafts[1]))
        reconcile(c)

    library.db.submit(seed_and_reconcile).result()
    assert library.query('SELECT draft_id FROM qianfan_notes WHERE id=?', (note,)) == [
        {'draft_id': drafts[0] if linked else None}]


def test_qianfan_recollect_repairs_only_legacy_misread_account(setup, monkeypatch):
    from datetime import date
    from xhs_assistant import qianfan
    lib, *_ = setup
    target = '2026-11-17'
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date.fromisoformat(target))
    note = '6a' * 12
    published = target + 'T15:02:33'
    lib.db.submit(lambda c: c.execute(
        'INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)', (note, '6', '笔记', '标题', published))).result()
    ledger = qianfan.Qianfan(lib)
    entry = dict(id=note, account_id='18483756605', account_name='测试作者', title='标题',
                 published_at=published, products=['c'*24])
    with pytest.raises(ValueError, match='缺少有效'):
        ledger.ingest(target, target, [dict(entry, account_id='6', account_name='笔记')], verified=True)
    without_account_id = {key: value for key, value in entry.items() if key != 'account_id'}
    assert ledger.ingest(target, target, [without_account_id], verified=True) == 1
    assert lib.query('SELECT account_id,account_name FROM qianfan_notes') == [
        {'account_id': '', 'account_name': entry['account_name']}]
    for _ in range(2):
        assert ledger.ingest(target, target, [entry], verified=True) == 1
    with pytest.raises(ValueError, match='账号与已有台账冲突'):
        ledger.ingest(target, target, [dict(entry, account_id='94578757869')], verified=True)
    assert ledger.ingest(target, target, [without_account_id], verified=True) == 1
    assert lib.query('SELECT account_id,account_name FROM qianfan_notes') == [
        {'account_id': entry['account_id'], 'account_name': entry['account_name']}]


def test_qianfan_small_title_edit_accepts_short_word_change_but_not_just_the_product_type():
    from xhs_assistant.qianfan import small_title_edit

    assert small_title_edit('红色方形耳钉', '复古方形耳钉')
    assert not small_title_edit('星星耳扣', '月亮耳扣')


@pytest.mark.parametrize('title,author,duplicate,accepted', [
    ('这对银色星星耳扣戴上特别显脸小', '测试作者', False, True),
    ('这对银色星星耳扣戴上真的显脸小', '测试作者', False, True),
    ('这款银色星星耳扣戴上真的显脸小', '测试作者', False, True),
    ('耳洞打多了真的会破财吗', '测试作者', False, False),
    ('这对银色星星耳扣戴上特别显脸小', '不同账号', False, False),
    ('这对银色星星耳扣戴上真的显脸小', '测试作者', True, False),
    ('这对银色星星耳扣戴上特别显脸小', '测试作者', 'near', True),
])
def test_qianfan_only_registers_blue_links_with_unique_local_draft(setup, monkeypatch, title, author, duplicate, accepted):
    from datetime import date
    from xhs_assistant import qianfan
    from xhs_assistant.mobile_distribution import ACCOUNTS
    from xhs_assistant.qianfan_ads import QianfanAds
    from xhs_assistant.qianfan_featured import FeaturedLedger

    library, production, track, _, product, _ = setup
    drafts = create(production, track, product, 2 if duplicate else 1)
    product_id, note_id, goods_id = 'a'*24, 'b'*24, 'c'*24
    target = '2026-11-20'
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date.fromisoformat(target))
    local_title = '这对银色星星耳扣戴上特别显脸小✨'
    snapshot = {'product': {'external_id': product_id}, 'copy': {'title': local_title}}
    library.db.set(ACCOUNTS, json.dumps([{'id': 'phone', 'platform_name': '测试作者', 'platform_id': '1234'}]))

    def seed(c):
        for index, draft in enumerate(drafts):
            version_title = local_title.replace('特别', '真的') if index and duplicate == 'near' else local_title
            qianfan.record_dispatch(c, draft, 'v1', '1234', product_id, version_title,
                                    '2026-11-19T22:00:00+08:00', json.dumps(snapshot))

    library.db.submit(seed).result()
    entry = dict(id=note_id, account_name=author, title=title, published_at=target+'T10:00:00',
                 kind='blue_link', products=[])
    # Despite the ISO date, this timestamp is on 21 November in Beijing.
    wrong_day = dict(entry, id='d'*24, published_at='2026-11-20T21:00:00-05:00')
    goods = dict(id=goods_id, account_name='测试作者', title='普通商品笔记', published_at=entry['published_at'],
                 products=[product_id])
    ledger = qianfan.Qianfan(library)
    assert ledger.ingest(target, target, [goods, entry], goods_verified=True, reason='普通笔记待补采') == 1
    assert library.query('SELECT state FROM qianfan_runs') == [{'state': 'goods_only'}]
    assert library.query('SELECT note_id FROM qianfan_blue_links') == []
    assert library.query('SELECT id FROM qianfan_ordinary_candidates') == []
    for _ in range(2):
        assert ledger.ingest(target, target, [goods, entry, wrong_day], verified=True) == 1 + accepted
    assert library.query('SELECT note_id FROM qianfan_blue_links') == ([{'note_id': note_id}] if accepted else [])
    assert {row['id'] for row in library.query('SELECT id FROM qianfan_notes')} == (
        {goods_id, note_id} if accepted else {goods_id})
    receipts = library.query('SELECT draft_id,evidence FROM publication_records')
    if accepted:
        receipt, = receipts
        assert receipt['draft_id'] == drafts[0]
        assert json.loads(receipt['evidence'])['message'] == '千帆蓝链笔记已确认'
        promoted, = QianfanAds(library).ledger_entries(search=note_id)
        assert promoted['product_id'] == product_id
    else:
        assert receipts == []
    run = FeaturedLedger(library).start()
    featured = library.query('SELECT local_notes FROM qianfan_featured_runs WHERE id=?', (run['id'],))
    assert json.loads(featured[0]['local_notes']) == {product_id: [goods_id]}


@pytest.mark.parametrize('second_draft', [False, True])
def test_qianfan_goods_match_takes_priority_over_same_title_ordinary_note(setup, monkeypatch, second_draft):
    from datetime import date
    from xhs_assistant import qianfan

    library, production, track, _, product, _ = setup
    drafts = create(production, track, product, 2 if second_draft else 1)
    target = '2026-11-20'
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date.fromisoformat(target))
    product_id, goods_id, ordinary_id = 'a'*24, 'b'*24, 'c'*24
    title = '红色方形耳钉'

    def seed(c):
        for index, draft in enumerate(drafts):
            sent_title = '复古方形耳钉' if index else title
            snapshot = {'product': {'external_id': product_id}, 'copy': {'title': sent_title}}
            qianfan.record_dispatch(c, draft, 'v1', 'nickname:测试作者', product_id, sent_title,
                                    '2026-11-20T08:00:00+08:00', json.dumps(snapshot))

    library.db.submit(seed).result()
    goods = dict(id=goods_id, account_name='测试作者', title=title, published_at=target+'T10:00:00',
                 products=[product_id])
    ordinary = dict(goods, id=ordinary_id, kind='blue_link', products=[])
    ledger = qianfan.Qianfan(library)
    expected = [{'id': goods_id, 'draft_id': drafts[0]}]
    if second_draft:
        expected.append({'id': ordinary_id, 'draft_id': drafts[1]})
    for _ in range(2):
        assert ledger.ingest(target, target, [ordinary, goods], verified=True) == len(expected)
        assert library.query('SELECT id,draft_id FROM qianfan_notes ORDER BY id') == expected
        assert len(library.query('SELECT id FROM publication_records')) == len(expected)


def test_qianfan_ordinary_note_is_reconciled_when_dispatch_arrives_after_collection(setup, monkeypatch):
    from datetime import date
    from xhs_assistant import qianfan
    from xhs_assistant.mobile_distribution import MobileDistribution

    library, production, track, _, product, _ = setup
    draft, = create(production, track, product)
    target = '2026-11-20'
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date.fromisoformat(target))
    title = '红色方形耳钉'
    note_id, product_id = 'a'*24, 'b'*24
    entry = dict(id=note_id, account_id='1234', account_name='只有普通笔记的作者',
                 title=title, published_at=target+'T10:00:00', kind='blue_link', products=[])
    assert qianfan.Qianfan(library).ingest(target, target, [entry], verified=True) == 0
    assert library.query('SELECT id FROM qianfan_ordinary_candidates') == [{'id': note_id}]
    assert library.query('SELECT id FROM qianfan_notes') == []
    assert library.query('SELECT state,count FROM qianfan_runs') == [{'state': 'complete', 'count': 0}]

    distribution = MobileDistribution(library)
    phone = distribution.save_account('测试手机')
    distribution.bind_qianfan(phone['id'], nickname=entry['account_name'])
    phone, = distribution.accounts()
    assert phone['platform_id'] == '1234'

    snapshot = {'product': {'external_id': product_id}, 'copy': {'title': title}}
    for _ in range(2):
        library.db.submit(lambda c: distribution._record_qianfan_dispatch(
            c, draft, 'v1', phone, product_id, snapshot, target+'T08:00:00+08:00')).result()
    assert library.query('SELECT note_id FROM qianfan_blue_links') == [{'note_id': note_id}]
    assert library.query('SELECT id,draft_id FROM qianfan_notes') == [{'id': note_id, 'draft_id': draft}]
    assert library.query('SELECT id FROM qianfan_ordinary_candidates') == []
    assert len(library.query('SELECT id FROM publication_records')) == 1


@pytest.mark.parametrize('previous_version', [33, 34, 35])
def test_qianfan_migration_rechecks_old_coverage_without_losing_goods(setup, tmp_path, monkeypatch, previous_version):
    from contextlib import closing
    from datetime import datetime
    from xhs_assistant import qianfan
    from xhs_assistant.qianfan_edge import due

    library, *_ = setup
    target = qianfan.START
    day = target.isoformat()
    moment = datetime.fromisoformat('2026-11-14T13:00:00+08:00')
    monkeypatch.setattr(qianfan, 'yesterday', lambda: target)
    monkeypatch.setattr(qianfan, 'now', lambda: moment.isoformat())
    note = dict(id='a'*24, account_name='测试作者', title='商品笔记', published_at=day+'T10:00:00',
                products=['b'*24])
    qianfan.Qianfan(library).ingest(day, day, [note], verified=True)
    copied = tmp_path/'legacy-coverage'
    copied.mkdir()

    def snapshot(c):
        with closing(sqlite3.connect(copied/'xhs.sqlite3')) as backup:
            c.backup(backup)
            with backup:
                backup.execute('DROP TABLE qianfan_ordinary_candidates')
                if previous_version == 33:
                    backup.execute('DROP TABLE qianfan_blue_links')
                backup.execute(f'PRAGMA user_version={previous_version}')

    library.db.submit(snapshot).result()
    runtime = Runtime(copied)
    try:
        restored = Library(runtime)
        assert restored.query('SELECT state,count FROM qianfan_runs') == [{'state': 'goods_only', 'count': 1}]
        assert restored.db.submit(lambda c: qianfan.missing(c, target)).result() == [target]
        assert restored.db.submit(lambda c: qianfan.statistics(c, note['products'][0])).result() == (1, None, False)
        assert restored.db.submit(lambda c: due(c, moment)).result() == target
        qianfan.Qianfan(restored).ingest(day, day, [note], verified=True)
        assert restored.db.submit(lambda c: qianfan.missing(c, target)).result() == []
        assert restored.db.submit(lambda c: qianfan.statistics(c, note['products'][0])).result() == (1, day, True)
        assert restored.db.submit(lambda c: due(c, moment)).result() is None
    finally:
        runtime.close()


def test_qianfan_recollect_keeps_linked_legacy_row_and_saves_other_notes(setup, monkeypatch):
    from datetime import date
    from xhs_assistant import qianfan

    lib, production, track, _, product, _ = setup
    draft, = create(production, track, product)
    target = '2026-11-17'
    published = target + 'T15:02:33'
    legacy_note = '6a'*12
    monkeypatch.setattr(qianfan, 'yesterday', lambda: date.fromisoformat(target))

    def seed(c):
        c.execute('INSERT INTO qianfan_notes VALUES (?,?,?,?,?,NULL)',
                  (legacy_note, '6', '笔记', '旧笔记', published))
        qianfan.associate(c, dict(id=legacy_note, account_id='6', account_name='笔记',
                                  published_at=published, draft_id=None), draft, {'copy': {'title': '旧笔记'}})
    lib.db.submit(seed).result()
    evidence = lib.query('SELECT * FROM publication_records')
    entries = [
        dict(id='b'*24, account_name='新作者', title='新笔记', published_at=published, products=['c'*24]),
        dict(id=legacy_note, account_name='已识别作者', title='旧笔记', published_at=published, products=['c'*24]),
    ]
    assert qianfan.Qianfan(lib).ingest(target, target, entries, verified=True) == 2
    assert lib.query('SELECT state,count FROM qianfan_runs') == [{'state': 'complete', 'count': 2}]
    assert lib.query('SELECT account_name,draft_id FROM qianfan_notes ORDER BY id') == [
        {'account_name': '笔记', 'draft_id': draft}, {'account_name': '新作者', 'draft_id': None}]
    assert lib.query('SELECT * FROM publication_records') == evidence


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
    c.execute('DROP TABLE track_browser_bindings');c.execute('DROP TABLE operation_events')
    for table in ['browser_fill_attempts','publication_queue','publication_records','reviews','image_jobs','copy_jobs','copy_history','copy_drafts','copy_preferences','draft_revisions','image_versions','image_slots','drafts','plan_items','production_plans','publication_baselines']:
        c.execute('DROP TABLE '+table)
    for table in ('skill_attempts','skill_batches','skill_preferences','topic_aliases','topic_sources','topics','topic_preferences','draft_sources','note_field_sampling'): c.execute('DROP TABLE '+table)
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
