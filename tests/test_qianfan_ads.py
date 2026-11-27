from datetime import datetime, timedelta
import json
import sqlite3

import pytest

from xhs_assistant import qianfan_edge as edge
from xhs_assistant.library import Library
from xhs_assistant.qianfan import BEIJING
from xhs_assistant.qianfan_ads import (
    BATCH_ACTION_APPEND,
    BATCH_ACTION_CREATE,
    PLUS_STRATEGY_SINGLE,
    PLUS_STRATEGY_SPLIT,
    QianfanAds,
    build_append_preview,
    build_plan_preview,
    build_plus_plan_preview,
    default_standard_config,
    format_plan_name,
    is_low_bid,
    validate_package_config,
)
from xhs_assistant.storage import Runtime


def _seed_ledger(lib):
    track_id = lib.save_track('饰品')
    p1 = '6b03c2ba7f46d50015481f84'
    p2 = '6af5b8f0de1d8200152f6e7b'
    lib.save_product(track_id, p1, '冰川魅蓝水晶耳钉')
    lib.save_product(track_id, p2, '简约藤蔓缠绕耳环')

    def insert_notes(c):
        for i in range(1, 8):
            nid = f'6b06974c000000002a00e00{i}'
            c.execute(
                'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                (nid, '', 'Sylux.寻光', f'耳钉笔记{i}', f'2026-11-25T10:0{i}:00+08:00'),
            )
            c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', (nid, p1))
        for i in range(1, 4):
            nid = f'6b05279f0000000023010c0{i}'
            c.execute(
                'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                (nid, '', 'Sylux.寻光', f'藤蔓笔记{i}', f'2026-11-24T12:0{i}:00+08:00'),
            )
            c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', (nid, p2))

    lib.db.submit(insert_notes).result()
    return p1, p2


def test_validate_package_config_enforces_cascades_and_limits():
    cfg = validate_package_config(default_standard_config())
    assert cfg['delivery_mode'] == '托管plus'
    assert cfg['max_products_per_plan'] == 1

    with pytest.raises(ValueError, match='托管plus'):
        validate_package_config({**cfg, 'delivery_mode': '托管plus', 'max_products_per_plan': 2})

    managed = validate_package_config({**cfg, 'delivery_mode': '托管', 'max_products_per_plan': 5})
    assert managed['max_products_per_plan'] == 5

    with pytest.raises(ValueError, match='托管'):
        validate_package_config({**cfg, 'delivery_mode': '托管', 'max_products_per_plan': 19})

    # Fixed baseline fields are always normalized to 商品推广 / 日常销售 / 通投广告
    normalized = validate_package_config({
        **cfg,
        'marketing_goal': '直播推广',
        'marketing_scene': '笔记加热',
        'ad_type': '搜索广告',
    })
    assert normalized['marketing_goal'] == '商品推广'
    assert normalized['marketing_scene'] == '日常销售'
    assert normalized['ad_type'] == '通投广告'

    with pytest.raises(ValueError, match='推广目标'):
        validate_package_config({**cfg, 'promote_goal': '互动量'})

    with pytest.raises(ValueError, match='小数点最多 2 位'):
        validate_package_config({**cfg, 'default_bid': '4.123'})
    assert validate_package_config({**cfg, 'default_bid': '3.55'})['default_bid'] == '3.55'
    assert validate_package_config({**cfg, 'delivery_time_mode': '设置开始与结束日期'})['delivery_time_mode'] == '从今天起长期投放'
    assert is_low_bid('1.99') is True
    assert is_low_bid('2.0') is False

    volume = validate_package_config({**cfg, 'bidding_way': '放量投放', 'default_bid': ''})
    assert volume['default_bid'] == ''

    with pytest.raises(ValueError, match='年龄段'):
        validate_package_config({**cfg, 'age_mode': '自定义', 'ages': []})


def test_build_plan_preview_splits_single_and_multi_product_and_truncates_name():
    p1 = '6b03c2ba7f46d50015481f84'
    p2 = '6af5b8f0de1d8200152f6e7b'
    entries = [
        {'product_id': p1, 'product_name': '超长商品名称' * 12, 'note_id': f'6b06974c000000002a00e00{i}'}
        for i in range(1, 8)
    ] + [
        {'product_id': p2, 'product_name': '藤蔓耳环', 'note_id': f'6b05279f0000000023010c0{i}'}
        for i in range(1, 4)
    ]
    moment = datetime(2026, 11, 26, 18, 30, 0, tzinfo=BEIJING)

    # 托管plus: 1 product per plan, 3 notes per product => p1 splits 3+3+1, p2 stays 3 => 4 plans
    plus_plans = build_plan_preview(
        '日常ROI',
        default_standard_config(),
        entries,
        max_notes_per_product=3,
        moment=moment,
    )
    assert [p['note_count'] for p in plus_plans] == [3, 3, 1, 3]
    assert all(p['product_count'] == 1 for p in plus_plans)
    assert all(len(p['plan_name']) <= 50 for p in plus_plans)

    # 托管: 2 products per plan, 3 notes per product, max 6 notes per plan => p1(3)+p2(3) packed together, p1(3), p1(1)
    managed_cfg = {**default_standard_config(), 'delivery_mode': '托管', 'max_products_per_plan': 2}
    managed_plans = build_plan_preview(
        '托管多品',
        managed_cfg,
        entries,
        max_products_per_plan=2,
        max_notes_per_product=3,
        max_notes_per_plan=6,
        moment=moment,
    )
    assert len(managed_plans) == 3
    assert managed_plans[0]['product_count'] == 2
    assert managed_plans[0]['note_count'] == 6
    assert {item['product_id'] for item in managed_plans[0]['items']} == {p1, p2}
    assert [p['note_count'] for p in managed_plans[1:]] == [3, 1]

    # Skip promoted notes
    skipped = build_plan_preview(
        '日常ROI',
        default_standard_config(),
        entries,
        promoted_notes={'6b06974c000000002a00e001', '6b06974c000000002a00e002'},
        skip_promoted=True,
        max_notes_per_product=3,
        moment=moment,
    )
    assert [p['note_count'] for p in skipped] == [3, 2, 3]


def test_build_plus_plan_preview_split_single_cap_and_history_warning(tmp_path):
    p1 = '6b03c2ba7f46d50015481f84'
    p2 = '6af5b8f0de1d8200152f6e7b'
    entries = [
        {'product_id': p1, 'product_name': '冰川耳钉', 'note_id': f'6b06974c000000002a00e00{i}'}
        for i in range(1, 8)
    ] + [
        {'product_id': p2, 'product_name': '藤蔓耳环', 'note_id': f'6b05279f0000000023010c0{i}'}
        for i in range(1, 4)
    ]
    moment = datetime(2026, 11, 26, 20, 30, 0, tzinfo=BEIJING)
    cfg = default_standard_config()

    # 1) Split multi-plan with remainder kept as separate plan (7 -> 3+3+1, 3 -> 3)
    res_split = build_plus_plan_preview(
        '托管plus包', cfg, entries,
        strategy=PLUS_STRATEGY_SPLIT, notes_per_plan=3, max_plans_per_product=5, moment=moment,
    )
    assert [p['note_count'] for p in res_split['plans']] == [3, 3, 1, 3]
    assert all(p['product_count'] == 1 for p in res_split['plans'])
    assert res_split['warnings'] == []
    assert res_split['overflow'] == []

    # 2) Split capped at max_plans_per_product=2 leaves overflow notes & emits warning
    res_capped = build_plus_plan_preview(
        '托管plus包', cfg, entries[:7],
        strategy=PLUS_STRATEGY_SPLIT, notes_per_plan=2, max_plans_per_product=2, moment=moment,
    )
    assert [p['note_count'] for p in res_capped['plans']] == [2, 2]
    assert len(res_capped['overflow']) == 1
    assert len(res_capped['overflow'][0]['note_ids']) == 3
    assert any('剩余 3 篇笔记未排入' in w for w in res_capped['warnings'])

    # 3) Single plan all-in packs all notes per product into 1 plan each
    res_single = build_plus_plan_preview(
        '托管plus包', cfg, entries,
        strategy=PLUS_STRATEGY_SINGLE, moment=moment,
    )
    assert [p['note_count'] for p in res_single['plans']] == [7, 3]
    assert [p['items'][0]['product_id'] for p in res_single['plans']] == [p1, p2]
    assert res_single['warnings'] == []

    # 4) Soft warning when existing published plus plans + new plans > 5 (does not block)
    res_warn = build_plus_plan_preview(
        '托管plus包', cfg, entries[:7],
        strategy=PLUS_STRATEGY_SPLIT, notes_per_plan=3, max_plans_per_product=5,
        existing_plus_plan_counts={p1: 4}, moment=moment,
    )
    assert len(res_warn['plans']) == 3
    assert any('已发布过 4 条托管plus计划' in w for w in res_warn['warnings'])

    # 5) DB published_plus_plan_counts counts only published 托管plus plans
    rt = Runtime(tmp_path)
    try:
        lib = Library(rt)
        svc = QianfanAds(lib)
        plus_pkg = svc.save_package('P包', cfg)
        managed_cfg = {**cfg, 'delivery_mode': '托管', 'max_products_per_plan': 2}
        managed_pkg = svc.save_package('M包', managed_cfg)
        _, plus_ids = svc.create_batch(plus_pkg, 'P包', cfg, res_split['plans'][:2])
        svc.record_plan_result(plus_ids[0], 'published', message='ok')
        svc.record_plan_result(plus_ids[1], 'failed', message='fail')
        _, m_ids = svc.create_batch(managed_pkg, 'M包', managed_cfg, res_split['plans'][:1])
        svc.record_plan_result(m_ids[0], 'published', message='ok')
        assert svc.published_plus_plan_counts() == {p1: 1}
    finally:
        rt.close()


def test_package_crud_batches_and_promoted_note_tracking(tmp_path):
    rt = Runtime(tmp_path)
    try:
        lib = Library(rt)
        p1, p2 = _seed_ledger(lib)
        svc = QianfanAds(lib)

        pkg_id = svc.save_package('日常3笔记', default_standard_config())
        copy_id = svc.duplicate_package(pkg_id)
        assert len(svc.list_packages()) == 2
        assert svc.get_package(copy_id)['name'].endswith('-副本')

        rows = svc.ledger_entries()
        assert len(rows) == 10
        plans = build_plan_preview('日常3笔记', svc.get_package(pkg_id)['config'], rows[:4], max_notes_per_product=2)
        batch_id, plan_ids = svc.create_batch(pkg_id, '日常3笔记', svc.get_package(pkg_id)['config'], plans)
        assert len(plan_ids) == 2

        svc.mark_plan_running(plan_ids[0])
        svc.record_plan_result(plan_ids[0], 'published', message='发布成功', evidence={'ok': True})
        svc.record_plan_result(plan_ids[1], 'failed', message='模拟失败')

        counts = svc.promoted_note_counts()
        assert len(counts) == 2
        unpromoted = svc.ledger_entries(only_unpromoted=True)
        assert len(unpromoted) == 8

        batches = svc.list_batches()
        assert batches[0]['id'] == batch_id
        assert batches[0]['published_count'] == 1
        assert batches[0]['failed_count'] == 1
        assert batches[0]['state'] == 'completed'

        svc.reset_plan_for_retry(plan_ids[1])
        assert svc.get_plan(plan_ids[1])['state'] == 'queued'
        svc.cancel_batch(batch_id)
        assert svc.get_plan(plan_ids[1])['state'] == 'cancelled'

        svc.delete_package(copy_id)
        assert len(svc.list_packages()) == 1
    finally:
        rt.close()


def test_ad_plan_bridge_mailbox_isolation_and_offline_guard(tmp_path, monkeypatch):
    extension = 'a' * 32
    binding, other = '1' * 32, '2' * 32
    settings = dict(extension=extension, binding=binding, edge='offline-edge.exe', profile='Default')
    launches = []
    monkeypatch.setattr(edge, 'mailbox', lambda: tmp_path)
    monkeypatch.setattr(edge.subprocess, 'Popen', lambda args, **_: launches.append(args))
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)

    payload = dict(
        plan_id='plan-1',
        plan_name='测试计划',
        bid='4.2',
        config=default_standard_config(),
        items=[{'product_id': '6b03c2ba7f46d50015481f84', 'note_ids': ['6b06974c000000002a00e001']}],
        submit=True,
    )
    job = edge.enqueue_ad_plan(payload, settings)
    assert launches == [['offline-edge.exe', '--profile-directory=Default']]
    assert edge.request(tmp_path, extension, other, {'method': 'ad_next'}) == {}

    fetched = edge.request(tmp_path, extension, binding, {'method': 'ad_next'})
    assert fetched['id'] == job['id']
    assert fetched['kind'] == 'ad_plan'
    assert 'binding' not in fetched

    res = edge.request(tmp_path, extension, binding, {'method': 'ad_result', 'id': job['id'], 'result': {'state': 'published'}})
    assert res == {'accepted': True}
    assert json.loads(edge.ad_result_path(tmp_path, job['id']).read_text(encoding='utf-8')) == {'state': 'published'}
    edge.release_ad_plan(job)

    monkeypatch.setenv('XHS_OFFLINE_SERVICES', '1')
    with pytest.raises(ValueError, match='离线模式'):
        edge.enqueue_ad_plan(payload, settings)


def test_review_fixes_name_truncation_pair_promotion_volume_bid_recovery_and_bridge_guards(tmp_path, monkeypatch):
    # #3: Long package name + {商品ID} must preserve trailing _{序号} and produce unique names <= 50 chars
    p1 = '6b03c2ba7f46d50015481f84'
    p2 = '6af5b8f0de1d8200152f6e7b'
    moment = datetime(2026, 11, 26, 20, 0, 0, tzinfo=BEIJING)
    cfg = default_standard_config()
    items = [{'product_id': p1, 'product_name': '测试商品', 'note_ids': ['6b06974c000000002a00e001']}]
    name1 = format_plan_name(
        '{计划包}_{商品ID}_{日期}_{序号}',
        package_name='日常ROI-托管plus-爆品测图测试计划包',
        items=items,
        config=cfg,
        index=1,
        moment=moment,
    )
    name2 = format_plan_name(
        '{计划包}_{商品ID}_{日期}_{序号}',
        package_name='日常ROI-托管plus-爆品测图测试计划包',
        items=items,
        config=cfg,
        index=2,
        moment=moment,
    )
    assert len(name1) <= 50 and len(name2) <= 50
    assert name1.endswith('_01') and name2.endswith('_02')
    assert p1 in name1 and name1 != name2

    rt = Runtime(tmp_path / 'data')
    try:
        lib = Library(rt)
        svc = QianfanAds(lib)
        p1, p2 = _seed_ledger(lib)

        # #9: Duplicating a 60-character package name stays within 60 chars
        long_name = 'A' * 60
        long_id = svc.save_package(long_name, cfg)
        dup_id = svc.duplicate_package(long_id)
        assert len(svc.get_package(dup_id)['name']) <= 60
        assert svc.get_package(dup_id)['name'].endswith('-副本')

        # #2: 放量投放 forces empty default_bid and empty plan bid even if stale bid was provided
        vol_cfg = validate_package_config({**cfg, 'bidding_way': '放量投放', 'default_bid': '4.5'})
        assert vol_cfg['default_bid'] == ''
        vol_pkg = svc.save_package('放量包', vol_cfg)
        _, vol_plans = svc.create_batch(
            vol_pkg, '放量包', vol_cfg,
            [{'plan_name': '放量计划1', 'bid': '5.0', 'items': [{'product_id': p1, 'note_ids': ['6b06974c000000002a00e001']}]}],
        )
        assert svc.get_plan(vol_plans[0])['bid'] == ''

        # #7a: Crash recovery transitions stuck running plans to uncertain and updates batch state
        svc.mark_plan_running(vol_plans[0])
        assert svc.recover_interrupted() == 1
        assert svc.get_plan(vol_plans[0])['state'] == 'uncertain'
        assert svc.list_batches()[0]['state'] == 'completed'

        # #8c: Multi-product note promoted under p1 remains unpromoted under p2
        shared_note = '6b06974c000000002a00e001'
        lib.db.submit(lambda c: c.execute(
            'INSERT OR IGNORE INTO qianfan_products(note_id,product_id) VALUES (?,?)',
            (shared_note, p2),
        )).result()
        svc.record_plan_result(vol_plans[0], 'published', message='ok')
        counts = svc.promoted_note_counts()
        assert counts.get((p1, shared_note)) == 1
        assert (p2, shared_note) not in counts
        unpromoted_p2 = svc.ledger_entries(product_id=p2, only_unpromoted=True)
        assert any(r['note_id'] == shared_note for r in unpromoted_p2)
    finally:
        rt.close()

    # #1 & #6: Corrupt ad-job.json, missing edge/profile, and ad_result grace window after expires
    mailbox = tmp_path / 'mailbox'
    mailbox.mkdir()
    extension = 'a' * 32
    binding = '1' * 32
    monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    (mailbox / edge.AD_JOB_FILE).write_text('{corrupt json', encoding='utf-8')
    assert edge.pending_ad(mailbox, extension, binding) == {}

    payload = dict(
        plan_id='plan-x',
        plan_name='测试计划',
        bid='4.2',
        config=cfg,
        items=[{'product_id': p1, 'note_ids': ['6b06974c000000002a00e001']}],
        submit=True,
    )
    with pytest.raises(ValueError, match='Edge 路径'):
        edge.enqueue_ad_plan(payload, dict(extension=extension, binding=binding))

    monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
    job = edge.enqueue_ad_plan(payload, dict(extension=extension, binding=binding, edge='edge.exe', profile='Default'))
    # Grace window allows ad_result shortly after expires even though ad_next no longer dispatches it
    just_expired = {**job, 'expires': (datetime.now(BEIJING) - timedelta(seconds=30)).isoformat()}
    edge.write_json(mailbox / edge.AD_JOB_FILE, just_expired)
    assert edge.request(mailbox, extension, binding, {'method': 'ad_next'}) == {}
    assert edge.request(mailbox, extension, binding, {'method': 'ad_result', 'id': job['id'], 'result': 'bad'}) == {}
    assert edge.request(mailbox, extension, binding, {'method': 'ad_result', 'id': job['id'], 'result': {'state': 'published'}}) == {'accepted': True}
    edge.release_ad_plan(job)


def test_remote_plan_sync_append_preview_batch_and_bridge(tmp_path, monkeypatch):
    rt = Runtime(tmp_path / 'data')
    try:
        lib = Library(rt)
        svc = QianfanAds(lib)
        p1, p2 = _seed_ledger(lib)
        cfg = default_standard_config()
        pkg_id = svc.save_package('托管plus默认包', {**cfg, 'pin_comment_component': True})

        # Seed 1 locally published create plan for p1 (with note e001)
        b_create, p_create = svc.create_batch(
            pkg_id, '托管plus默认包', {**cfg, 'pin_comment_component': True},
            [{'plan_name': '通投-托管plus__20261126_01', 'bid': '4.5',
              'items': [{'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_ids': ['6b06974c000000002a00e001']}]}],
        )
        svc.record_plan_result(p_create[0], 'published', message='ok')
        assert svc.published_plus_plan_counts() == {p1: 1}

        # Sync remote plans: 1 active plan (missing product_id -> enriched from local plan_name) + 1 paused plan for p1
        saved = svc.save_remote_plans([
            {
                'remote_plan_id': '238764762',
                'plan_name': '通投-托管plus__20261126_01',
                'product_id': '',
                'delivery_mode': '托管plus',
                'status': '有效',
                'note_ids': ['6b06974c000000002a00e001'],
                'note_count': 1,
                'created_at': '2026-11-26 21:51:10',
            },
            {
                'remote_plan_id': '238764700',
                'plan_name': '通投-托管plus__20261125_01',
                'product_id': p1,
                'delivery_mode': '托管plus',
                'status': '已暂停',
                'note_ids': [],
                'note_count': 0,
                'created_at': '2026-11-25 10:00:00',
            },
        ])
        assert saved == 2
        synced = svc.list_remote_plans()
        assert len(synced) == 2
        assert synced[0]['remote_plan_id'] == '238764762'
        assert synced[0]['product_id'] == p1
        assert synced[0]['product_name'] == '冰川魅蓝水晶耳钉'
        assert svc.remote_plans_synced_at() != ''

        # build_append_preview: p1 matches 2 plans (active ranked first, e001 deduped); p2 missing
        entries = [
            {'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_id': '6b06974c000000002a00e001'},
            {'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_id': '6b06974c000000002a00e002'},
            {'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_id': '6b06974c000000002a00e003'},
            {'product_id': p2, 'product_name': '简约藤蔓缠绕耳环', 'note_id': '6b05279f0000000023010c01'},
        ]
        preview = build_append_preview(entries, synced)
        assert len(preview['plans']) == 2
        t1, t2 = preview['plans']
        assert t1['match_status'] == 'multiple'
        assert t1['remote_plan_id'] == '238764762'
        assert t1['items'][0]['note_ids'] == ['6b06974c000000002a00e002', '6b06974c000000002a00e003']
        assert t1['skipped_existing_count'] == 1
        assert t2['match_status'] == 'missing'
        assert any('自动去重' in w for w in preview['warnings'])
        assert any('未找到已同步' in w for w in preview['warnings'])

        # Create & publish append batch: marks notes promoted, does NOT increment published_plus_plan_counts
        b_app, p_app = svc.create_append_batch(
            pkg_id, '托管plus默认包', {**cfg, 'pin_comment_component': True}, [t1],
        )
        svc.record_plan_result(p_app[0], 'published', message='已追加')
        svc.mark_remote_plan_notes_appended('238764762', ['6b06974c000000002a00e002', '6b06974c000000002a00e003'])

        assert svc.published_plus_plan_counts() == {p1: 1}
        promoted = svc.promoted_note_counts()
        assert promoted[(p1, '6b06974c000000002a00e002')] == 1
        assert promoted[(p1, '6b06974c000000002a00e003')] == 1
        updated_remote = next(r for r in svc.list_remote_plans() if r['remote_plan_id'] == '238764762')
        assert updated_remote['note_count'] == 3
        assert set(updated_remote['note_ids']) == {
            '6b06974c000000002a00e001',
            '6b06974c000000002a00e002',
            '6b06974c000000002a00e003',
        }
        batches = svc.list_batches()
        assert batches[0]['id'] == b_app and batches[0]['action_type'] == BATCH_ACTION_APPEND
        assert batches[1]['id'] == b_create and batches[1]['action_type'] == BATCH_ACTION_CREATE
    finally:
        rt.close()

    # Bridge sync & append jobs + offline guard
    mailbox = tmp_path / 'mailbox_sync'
    mailbox.mkdir()
    extension = 'a' * 32
    binding = '1' * 32
    settings = dict(extension=extension, binding=binding, edge='edge.exe', profile='Default', store='Sylux.寻光的店')
    monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
    monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)

    sync_job = edge.enqueue_ad_sync(settings)
    fetched_sync = edge.request(mailbox, extension, binding, {'method': 'ad_next'})
    assert fetched_sync['kind'] == 'ad_sync_plans'
    edge.release_ad_plan(sync_job)

    append_job = edge.enqueue_ad_append(
        {
            'plan_id': 'local-plan-1',
            'remote_plan_id': '238764762',
            'plan_name': '通投-托管plus__20261126_01',
            'items': [{'product_id': p1, 'note_ids': ['6b06974c000000002a00e002']}],
            'pin_comment_component': True,
            'submit': True,
        },
        settings,
    )
    fetched_append = edge.request(mailbox, extension, binding, {'method': 'ad_next'})
    assert fetched_append['kind'] == 'ad_append_notes'
    assert fetched_append['remote_plan_id'] == '238764762'
    assert fetched_append['edit_url'] == 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764762?from=manage'
    assert fetched_append['pin_comment_component'] is True
    edge.release_ad_plan(append_job)

    monkeypatch.setenv('XHS_OFFLINE_SERVICES', '1')
    with pytest.raises(ValueError, match='离线模式'):
        edge.enqueue_ad_sync(settings)


def test_schema_v26_to_v27_migration_adds_remote_plans_and_append_columns(tmp_path):
    from xhs_assistant.schema import VERSION, migrate

    db_path = tmp_path / 'legacy.sqlite3'
    conn = sqlite3.connect(db_path)
    try:
        conn.execute('CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        conn.execute('''CREATE TABLE qianfan_ad_batches (
            id TEXT PRIMARY KEY,
            package_id TEXT,
            package_name TEXT NOT NULL,
            package_snapshot TEXT NOT NULL,
            execution_mode TEXT NOT NULL,
            state TEXT NOT NULL,
            created TEXT NOT NULL,
            updated TEXT NOT NULL)''')
        conn.execute('''CREATE TABLE qianfan_ad_plans (
            id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            plan_name TEXT NOT NULL,
            bid TEXT NOT NULL,
            items_json TEXT NOT NULL,
            state TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '{}',
            created TEXT NOT NULL,
            updated TEXT NOT NULL)''')
        conn.execute('PRAGMA user_version=26')
        conn.commit()

        migrate(conn, db_path, 26)
        assert conn.execute('PRAGMA user_version').fetchone()[0] == VERSION
        batch_cols = {row[1] for row in conn.execute('PRAGMA table_info(qianfan_ad_batches)')}
        plan_cols = {row[1] for row in conn.execute('PRAGMA table_info(qianfan_ad_plans)')}
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert 'action_type' in batch_cols
        assert 'remote_plan_id' in plan_cols
        assert 'qianfan_ad_remote_plans' in tables
    finally:
        conn.close()


def test_append_filters_non_appendable_plans_preserves_detail_fallback_and_excludes_missing_notes(tmp_path):
    rt = Runtime(tmp_path / 'data')
    try:
        lib = Library(rt)
        svc = QianfanAds(lib)
        p1, _ = _seed_ledger(lib)
        cfg = default_standard_config()
        pkg_id = svc.save_package('托管plus默认包', cfg)

        # 1) Non-appendable remote plans (已删除 / 已结束) must be excluded by build_append_preview
        svc.save_remote_plans([
            {
                'remote_plan_id': '300001',
                'plan_name': '已删除旧计划',
                'product_id': p1,
                'delivery_mode': '托管plus',
                'status': '已删除',
                'note_ids': ['6b06974c000000002a00e001'],
                'note_count': 1,
                'detail_ok': True,
            },
            {
                'remote_plan_id': '300002',
                'plan_name': '已结束旧计划',
                'product_id': p1,
                'delivery_mode': '托管plus',
                'status': '已结束',
                'note_ids': [],
                'note_count': 0,
                'detail_ok': True,
            },
            {
                'remote_plan_id': '300003',
                'plan_name': '在投有效计划',
                'product_id': p1,
                'delivery_mode': '托管plus',
                'status': '有效',
                'note_ids': ['6b06974c000000002a00e001'],
                'note_count': 1,
                'detail_ok': True,
            },
        ])
        entries = [
            {'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_id': '6b06974c000000002a00e002'},
        ]
        preview = build_append_preview(entries, svc.list_remote_plans())
        assert len(preview['plans']) == 1
        assert preview['plans'][0]['remote_plan_id'] == '300003'
        assert preview['plans'][0]['match_status'] == 'matched'
        assert [c['remote_plan_id'] for c in preview['plans'][0]['candidate_plans']] == ['300003']

        # 2) Partial detail_ok=False sync preserves previously cached product_id / note_ids / note_count
        svc.save_remote_plans([
            {
                'remote_plan_id': '300003',
                'plan_name': '在投有效计划',
                'product_id': '',
                'delivery_mode': '托管plus',
                'status': '有效',
                'note_ids': [],
                'note_count': 0,
                'detail_ok': False,
            },
        ])
        cached = next(r for r in svc.list_remote_plans() if r['remote_plan_id'] == '300003')
        assert cached['product_id'] == p1
        assert cached['note_ids'] == ['6b06974c000000002a00e001']
        assert cached['note_count'] == 1

        # 3) record_plan_result deletes missing notes from qianfan_ad_plan_notes when published
        n_ok = '6b06974c000000002a00e002'
        n_miss = '6b06974c000000002a00e003'
        _, p_ids = svc.create_append_batch(
            pkg_id, '托管plus默认包', cfg,
            [{
                'remote_plan_id': '300003',
                'plan_name': '在投有效计划',
                'items': [{'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_ids': [n_ok, n_miss]}],
            }],
        )
        svc.record_plan_result(
            p_ids[0],
            'published',
            message='已保存（有 1 篇未命中）',
            evidence={
                'notes': [{
                    'product_id': p1,
                    'requested': 2,
                    'matched': [n_ok],
                    'missing': [n_miss],
                    'matched_count': 1,
                    'missing_count': 1,
                }],
            },
        )
        promoted = svc.promoted_note_counts()
        assert promoted.get((p1, n_ok)) == 1
        assert (p1, n_miss) not in promoted
    finally:
        rt.close()


def test_empty_sync_timestamp_numeric_id_ranking_preview_cap_and_url_validation(tmp_path, monkeypatch):
    rt = Runtime(tmp_path / 'data')
    try:
        lib = Library(rt)
        svc = QianfanAds(lib)
        p1, _ = _seed_ledger(lib)
        cfg = default_standard_config()
        pkg_id = svc.save_package('托管plus默认包', cfg)

        # 1) Empty sync still persists remote_plans_synced_at()
        assert svc.save_remote_plans([]) == 0
        assert svc.remote_plans_synced_at() != ''

        # 2) Numeric remote_plan_id ranking ('100000000' > '99999999' when created_at ties)
        svc.save_remote_plans([
            {
                'remote_plan_id': '99999999',
                'plan_name': '旧编号计划',
                'product_id': p1,
                'delivery_mode': '托管plus',
                'status': '有效',
                'created_at': '2026-11-26 20:00:00',
            },
            {
                'remote_plan_id': '100000000',
                'plan_name': '新编号计划',
                'product_id': p1,
                'delivery_mode': '托管plus',
                'status': '有效',
                'created_at': '2026-11-26 20:00:00',
            },
        ])
        synced = svc.list_remote_plans()
        assert [r['remote_plan_id'] for r in synced] == ['100000000', '99999999']

        # 3) build_append_preview caps >100 fresh notes to MAX_NOTES_BATCH with warning
        many_entries = [
            {'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_id': f'6b06974c000000002a00{i:04x}'}
            for i in range(105)
        ]
        preview = build_append_preview(many_entries, synced)
        assert preview['plans'][0]['remote_plan_id'] == '100000000'
        assert preview['plans'][0]['note_count'] == 100
        assert any('已自动截断为前 100 篇' in w for w in preview['warnings'])

        # 4) create_append_batch & edge.enqueue_ad_append reject non-numeric remote_plan_id and sanitize untrusted edit_url
        with pytest.raises(ValueError, match='目标线上计划 ID 无效'):
            svc.create_append_batch(
                pkg_id, '托管plus默认包', cfg,
                [{
                    'remote_plan_id': 'bad-id/../../evil',
                    'plan_name': '坏ID',
                    'items': [{'product_id': p1, 'note_ids': ['6b06974c000000002a00e001']}],
                }],
            )
        _, p_ids = svc.create_append_batch(
            pkg_id, '托管plus默认包', cfg,
            [{
                'remote_plan_id': '100000000',
                'plan_name': '新编号计划',
                'edit_url': 'https://evil.example.com/steal',
                'items': [{'product_id': p1, 'note_ids': ['6b06974c000000002a00e001']}],
            }],
        )
        saved_plan = svc.get_plan(p_ids[0])
        assert saved_plan['evidence']['edit_url'] == 'https://chengfeng.xiaohongshu.com/cf/ad/create/100000000?from=manage'
    finally:
        rt.close()

    mailbox = tmp_path / 'mailbox_validate'
    mailbox.mkdir()
    settings = dict(extension='a' * 32, binding='1' * 32, edge='edge.exe', profile='Default', store='Sylux.寻光的店')
    monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
    monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    with pytest.raises(ValueError, match='目标线上计划 ID 无效'):
        edge.enqueue_ad_append(
            {'plan_id': 'p1', 'remote_plan_id': 'abc', 'items': [{'product_id': p1, 'note_ids': ['6b06974c000000002a00e001']}]},
            settings,
        )
    job = edge.enqueue_ad_append(
        {
            'plan_id': 'p1',
            'remote_plan_id': '100000000',
            'edit_url': 'https://evil.example.com/phish',
            'items': [{'product_id': p1, 'note_ids': ['6b06974c000000002a00e001']}],
        },
        settings,
    )
    assert job['edit_url'] == 'https://chengfeng.xiaohongshu.com/cf/ad/create/100000000?from=manage'
    edge.release_ad_plan(job)
