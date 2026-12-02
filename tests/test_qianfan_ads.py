from datetime import datetime, timedelta
import json
import sqlite3

import pytest

from xhs_assistant import qianfan_edge as edge
from xhs_assistant.library import Library
from xhs_assistant.qianfan import BEIJING
from xhs_assistant.qianfan_ads import (
    AD_MODE_R2,
    AD_MODE_STANDARD,
    BATCH_ACTION_APPEND,
    BATCH_ACTION_CREATE,
    MANAGED_MAX_PRODUCTS,
    MANAGED_STRATEGY_MULTI,
    MANAGED_STRATEGY_SINGLE_ALL,
    MANAGED_STRATEGY_SINGLE_SPLIT,
    PLUS_STRATEGY_SINGLE,
    PLUS_STRATEGY_SPLIT,
    R2_DELIVERY_MODE,
    R2_MAX_NOTES_BATCH,
    SYNC_SCOPE_R2,
    SYNC_SCOPE_STANDARD,
    QianfanAds,
    build_append_preview,
    build_managed_plan_preview,
    build_plan_preview,
    build_plus_plan_preview,
    build_r2_plan_preview,
    build_smart_plan_preview,
    classify_entries_by_remote_plans,
    default_r2_config,
    default_standard_config,
    format_plan_name,
    is_low_bid,
    max_notes_for_mode,
    merge_append_tasks,
    normalize_remote_delivery_mode,
    sanitize_ad_edit_url,
    validate_package_config,
)
from xhs_assistant.storage import Runtime


@pytest.fixture
def smart_preview_entries():
    return [
        {'product_id': product * 24, 'product_name': f'商品{product}', 'note_id': f'{product}{i:023x}'}
        for product in 'abc'
        for i in range(1, 5)
    ]


def test_classify_entries_and_smart_plan_preview_plus(smart_preview_entries):
    plans = [
        {'remote_plan_id': '10', 'product_id': 'a' * 24, 'delivery_mode': '托管plus', 'status': '有效'},
        {'remote_plan_id': '20', 'product_id': 'a' * 24, 'delivery_mode': '托管plus', 'status': '暂停'},
        {'remote_plan_id': '30', 'product_id': 'b' * 24, 'delivery_mode': '托管plus', 'status': '已删除'},
        {'remote_plan_id': '40', 'product_id': 'c' * 24, 'delivery_mode': '托管', 'status': '有效'},
    ]
    entries = [*smart_preview_entries, smart_preview_entries[0], {'product_id': 'invalid', 'note_id': 'invalid'}]
    split = classify_entries_by_remote_plans(entries, plans, delivery_mode='托管 PLUS')
    assert split['append_entries'] == smart_preview_entries[:4]
    assert split['create_entries'] == smart_preview_entries[4:]
    assert [p['remote_plan_id'] for p in split['remote_by_product']['a' * 24]] == ['10', '20']

    result = build_smart_plan_preview('包', default_standard_config(), entries, plans)
    assert (result['append_count'], result['create_count']) == (1, 4)
    assert [p['task_action'] for p in result['plans']] == [BATCH_ACTION_APPEND] + [BATCH_ACTION_CREATE] * 4
    assert [p['position'] for p in result['plans']] == [1, 2, 3, 4, 5]
    assert [p['note_count'] for p in result['plans']] == [4, 3, 1, 3, 1]


@pytest.mark.parametrize('mode', ['托管', R2_DELIVERY_MODE])
def test_smart_plan_preview_managed_and_r2(smart_preview_entries, mode):
    config = default_r2_config() if mode == R2_DELIVERY_MODE else {
        **default_standard_config(), 'delivery_mode': '托管',
    }
    plans = [{
        'remote_plan_id': '10', 'product_id': 'a' * 24, 'delivery_mode': mode, 'status': '有效',
    }]
    result = build_smart_plan_preview('包', config, smart_preview_entries, plans)
    append, *create = result['plans']
    assert append['task_action'] == BATCH_ACTION_APPEND
    assert append['remote_plan_id'] == '10'
    assert append['delivery_mode'] == mode
    assert append['note_count'] == 4
    assert all(p['task_action'] == BATCH_ACTION_CREATE for p in create)
    assert [p['product_count'] for p in create] == ([2] if mode == '托管' else [1, 1])
    assert [item['product_id'] for p in create for item in p['items']] == ['b' * 24, 'c' * 24]


def test_smart_plan_preview_skips_fully_duplicated_append_without_blocking_creates(smart_preview_entries):
    plans = [{
        'remote_plan_id': rid, 'product_id': 'a' * 24, 'delivery_mode': '托管plus', 'status': '有效',
        'note_ids': [entry['note_id'] for entry in smart_preview_entries[:4]],
    } for rid in ('10', '20')]
    result = build_smart_plan_preview(
        '包', default_standard_config(), smart_preview_entries, plans, plus_strategy=PLUS_STRATEGY_SINGLE,
    )
    assert (result['append_count'], result['create_count']) == (0, 2)
    assert [p['task_action'] for p in result['plans']] == [BATCH_ACTION_CREATE] * 2
    assert any('已自动跳过' in warning for warning in result['warnings'])

    plans[0]['note_ids'] = []
    result = build_smart_plan_preview('包', default_standard_config(), smart_preview_entries, plans)
    append = result['plans'][0]
    assert append['remote_plan_id'] == '20' and append['note_count'] == 0
    assert result['append_count'] == 0
    assert [p['remote_plan_id'] for p in append['candidate_plans']] == ['20', '10']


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
    assert cfg['ad_mode'] == AD_MODE_STANDARD
    assert cfg['delivery_mode'] == '托管plus'
    assert cfg['max_products_per_plan'] == 1
    with pytest.raises(ValueError, match='仅支持标准推广'):
        validate_package_config({**cfg, 'ad_mode': 'unknown'})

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
    assert edge.request(tmp_path, extension, binding, {'method': 'ad_next'}) == {}

    res = edge.request(tmp_path, extension, binding, {'method': 'ad_result', 'id': job['id'], 'result': {'state': 'published'}})
    assert res == {'accepted': True}
    # Idempotent retry if the {accepted: True} reply was lost after the receipt was persisted
    retry_res = edge.request(tmp_path, extension, binding, {'method': 'ad_result', 'id': job['id'], 'result': {'state': 'failed'}})
    assert retry_res == {'accepted': True}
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
            'delivery_mode': '托管',
            'edit_url': 'https://evil.example.com/phish',
            'items': [{'product_id': p1, 'note_ids': ['6b06974c000000002a00e001']}],
        },
        settings,
    )
    assert job['delivery_mode'] == '托管'
    assert job['edit_url'] == 'https://chengfeng.xiaohongshu.com/cf/ad/create/100000000?from=manage'
    edge.release_ad_plan(job)


def test_managed_create_strategies_naming_sync_manual_append_and_merge(tmp_path):
    p1 = '6b03c2ba7f46d50015481f84'
    p2 = '6af5b8f0de1d8200152f6e7b'
    p3 = '6af5b8f0de1d8200152f6e7c'
    moment = datetime(2026, 11, 27, 15, 0, 0, tzinfo=BEIJING)
    managed_cfg = validate_package_config({**default_standard_config(), 'delivery_mode': '托管'})

    # 1) format_plan_name renders {商品ID} -> N品 only when >1 products in a plan
    single_name = format_plan_name(
        '{计划包}_{商品ID}_{日期}_{序号}',
        package_name='普通托管包',
        items=[{'product_id': p1, 'product_name': '品1', 'note_ids': ['6b06974c000000002a00e001']}],
        config=managed_cfg,
        index=1,
        moment=moment,
    )
    multi_name = format_plan_name(
        '{计划包}_{商品ID}_{日期}_{序号}',
        package_name='普通托管包',
        items=[
            {'product_id': p1, 'product_name': '品1', 'note_ids': ['6b06974c000000002a00e001']},
            {'product_id': p2, 'product_name': '品2', 'note_ids': ['6b05279f0000000023010c01']},
        ],
        config=managed_cfg,
        index=1,
        moment=moment,
    )
    assert single_name == f'普通托管包_{p1}_20261127_01'
    assert multi_name == '普通托管包_2品_20261127_01'

    # 2) build_managed_plan_preview: multi-product packing (18-product rollover + 100-note rollover),
    #    single-product all-in (>100 split), and single-product unlimited split
    entries = [
        {'product_id': p1, 'product_name': '耳钉1', 'note_id': f'6b06974c000000002a00e0{i:02x}'}
        for i in range(1, 5)
    ] + [
        {'product_id': p2, 'product_name': '耳环2', 'note_id': f'6b05279f0000000023010c{i:02x}'}
        for i in range(1, 3)
    ]
    res_multi = build_managed_plan_preview(
        '普通托管包', managed_cfg, entries,
        strategy=MANAGED_STRATEGY_MULTI, max_products_per_plan=18, max_notes_per_product=0, moment=moment,
    )
    assert len(res_multi['plans']) == 1
    assert res_multi['plans'][0]['product_count'] == 2
    assert res_multi['plans'][0]['note_count'] == 6
    assert '_2品_' in res_multi['plans'][0]['plan_name']

    # Rollover on 19 products (>18) -> Plan 1 has 18, Plan 2 has 1
    many_prod_entries = [
        {'product_id': f'6b03c2ba7f46d5001548{i:04x}', 'product_name': f'品{i}', 'note_id': f'6b06974c000000002a01{i:04x}'}
        for i in range(19)
    ]
    res_roll_prod = build_managed_plan_preview(
        '普通托管包', managed_cfg, many_prod_entries,
        strategy=MANAGED_STRATEGY_MULTI, max_products_per_plan=MANAGED_MAX_PRODUCTS, max_notes_per_product=0, moment=moment,
    )
    assert [p['product_count'] for p in res_roll_prod['plans']] == [18, 1]
    assert res_roll_prod['warnings']

    # Rollover on total notes >100 across products
    heavy_entries = [
        {'product_id': p1, 'product_name': '品1', 'note_id': f'6b06974c000000002a02{i:04x}'}
        for i in range(60)
    ] + [
        {'product_id': p2, 'product_name': '品2', 'note_id': f'6b06974c000000002a03{i:04x}'}
        for i in range(60)
    ]
    res_roll_notes = build_managed_plan_preview(
        '普通托管包', managed_cfg, heavy_entries,
        strategy=MANAGED_STRATEGY_MULTI, max_products_per_plan=18, max_notes_per_product=0, moment=moment,
    )
    assert [p['note_count'] for p in res_roll_notes['plans']] == [60, 60]

    # Single-product all-in with 105 notes splits 100 + 5 with warning
    single_heavy = [
        {'product_id': p1, 'product_name': '耳钉1', 'note_id': f'6b06974c000000002a04{i:04x}'}
        for i in range(105)
    ]
    res_single_all = build_managed_plan_preview(
        '普通托管包', managed_cfg, single_heavy,
        strategy=MANAGED_STRATEGY_SINGLE_ALL, moment=moment,
    )
    assert [p['note_count'] for p in res_single_all['plans']] == [100, 5]
    assert any('100 篇上限' in w for w in res_single_all['warnings'])

    # Single-product unlimited split (13 notes @ 2 per plan -> 7 plans, no 5-plan cap)
    split_13 = [
        {'product_id': p1, 'product_name': '耳钉1', 'note_id': f'6b06974c000000002a05{i:04x}'}
        for i in range(13)
    ]
    res_single_split = build_managed_plan_preview(
        '普通托管包', managed_cfg, split_13,
        strategy=MANAGED_STRATEGY_SINGLE_SPLIT, notes_per_plan=2, moment=moment,
    )
    assert [p['note_count'] for p in res_single_split['plans']] == [2, 2, 2, 2, 2, 2, 1]

    # 3) Multi-product remote plan sync, detail_ok=False fallback, mode-isolated append preview,
    #    manual_select, and merge_append_tasks
    rt = Runtime(tmp_path / 'managed_data')
    try:
        lib = Library(rt)
        svc = QianfanAds(lib)
        p1_s, p2_s = _seed_ledger(lib)
        p3_s = p3
        track_id = lib.query('SELECT id FROM tracks LIMIT 1')[0]['id']
        lib.save_product(track_id, p3_s, '新品蝴蝶耳骨夹')
        pkg_managed_id = svc.save_package('普通托管包', managed_cfg)

        assert normalize_remote_delivery_mode('托管 plus') == '托管plus'
        assert normalize_remote_delivery_mode(' 托管 ') == '托管'

        full_18_pids = [f'6af5b8f0de1d8200152f{i:04x}' for i in range(18)]
        svc.save_remote_plans([
            {
                'remote_plan_id': '800001',
                'plan_name': 'plus干扰计划',
                'product_id': p1_s,
                'delivery_mode': '托管plus',
                'status': '有效',
                'note_ids': ['6b06974c000000002a00e001'],
                'note_count': 1,
                'detail_ok': True,
            },
            {
                'remote_plan_id': '900001',
                'plan_name': '托管2品计划',
                'product_ids': [p1_s, p2_s],
                'product_notes': {
                    p1_s: ['6b06974c000000002a00e001'],
                    p2_s: ['6b05279f0000000023010c01'],
                },
                'delivery_mode': '托管',
                'status': '有效',
                'note_ids': ['6b06974c000000002a00e001', '6b05279f0000000023010c01'],
                'note_count': 2,
                'created_at': '2026-11-27 10:00:00',
                'detail_ok': True,
            },
            {
                'remote_plan_id': '900002',
                'plan_name': '托管已满18品计划',
                'product_ids': full_18_pids,
                'delivery_mode': '托管',
                'status': '有效',
                'note_ids': ['6b06974c000000002a00e009'],
                'note_count': 1,
                'created_at': '2026-11-26 10:00:00',
                'detail_ok': True,
            },
        ])

        all_remote = svc.list_remote_plans(delivery_mode=None)
        assert len(all_remote) == 3
        managed_only = svc.list_remote_plans(delivery_mode='托管')
        assert [r['remote_plan_id'] for r in managed_only] == ['900001', '900002']
        assert managed_only[0]['product_count'] == 2
        assert managed_only[0]['product_ids'] == [p1_s, p2_s]

        # detail_ok=False fallback preserves product_ids & product_notes
        svc.save_remote_plans([
            {
                'remote_plan_id': '900001',
                'plan_name': '托管2品计划',
                'product_id': '',
                'product_ids': [],
                'delivery_mode': '托管',
                'status': '有效',
                'note_ids': [],
                'note_count': 0,
                'detail_ok': False,
            },
        ])
        preserved = svc.list_remote_plans(delivery_mode='托管')[0]
        assert preserved['product_ids'] == [p1_s, p2_s]
        assert preserved['product_notes'][p2_s] == ['6b05279f0000000023010c01']

        # build_append_preview in '托管' mode: p2 matched to 900001, p3 gets manual_select with ONLY <18 plans (900001, not 900002)
        append_entries = [
            {'product_id': p2_s, 'product_name': '简约藤蔓缠绕耳环', 'note_id': '6b05279f0000000023010c01'},
            {'product_id': p2_s, 'product_name': '简约藤蔓缠绕耳环', 'note_id': '6b05279f0000000023010c02'},
            {'product_id': p3_s, 'product_name': '新品蝴蝶耳骨夹', 'note_id': '6b06974c000000002a00f001'},
        ]
        preview = build_append_preview(append_entries, managed_only, delivery_mode='托管')
        assert len(preview['plans']) == 2
        row_p2, row_p3 = preview['plans']
        assert row_p2['match_status'] == 'matched'
        assert row_p2['remote_plan_id'] == '900001'
        assert row_p2['items'][0]['note_ids'] == ['6b05279f0000000023010c02']
        assert row_p3['match_status'] == 'manual_select'
        assert row_p3['remote_plan_id'] == ''
        assert [c['remote_plan_id'] for c in row_p3['candidate_plans']] == ['900001']

        # Plus-mode append preview ignores 托管 plans
        plus_preview = build_append_preview(append_entries, all_remote, delivery_mode='托管plus')
        assert all(t['match_status'] == 'missing' for t in plus_preview['plans'])

        # Merge p2 + manually assigned p3 targeting 900001 -> 1 task with 2 items
        remote_by_id = {r['remote_plan_id']: r for r in all_remote}
        merged = merge_append_tasks(
            [
                {'row_index': 0, **row_p2},
                {'row_index': 1, 'remote_plan_id': '900001', 'plan_name': '托管2品计划', 'items': row_p3['items']},
            ],
            delivery_mode='托管',
            remote_plans_by_id=remote_by_id,
        )
        assert len(merged) == 1
        assert merged[0]['row_indices'] == [0, 1]
        assert [it['product_id'] for it in merged[0]['items']] == [p2_s, p3_s]

        # Exceeding 18 products raises ValueError before batch creation
        with pytest.raises(ValueError, match='超出上限 18 个'):
            merge_append_tasks(
                [{'row_index': 0, 'remote_plan_id': '900002', 'plan_name': '托管已满18品计划', 'items': row_p3['items']}],
                delivery_mode='托管',
                remote_plans_by_id=remote_by_id,
            )

        # Save multi-item append batch & update remote cache
        _, append_pids = svc.create_append_batch(pkg_managed_id, '普通托管包', managed_cfg, merged)
        svc.record_plan_result(append_pids[0], 'published', message='已追加')
        svc.mark_remote_plan_notes_appended('900001', ['6b05279f0000000023010c02', '6b06974c000000002a00f001'], items=merged[0]['items'])
        refreshed = next(r for r in svc.list_remote_plans(delivery_mode='托管') if r['remote_plan_id'] == '900001')
        assert refreshed['product_count'] == 3
        assert p3_s in refreshed['product_ids']
        assert '6b06974c000000002a00f001' in refreshed['product_notes'][p3_s]
    finally:
        rt.close()


def test_schema_v27_to_v28_migration_adds_remote_product_columns(tmp_path):
    from xhs_assistant.schema import VERSION, migrate

    db_path = tmp_path / 'v27.sqlite3'
    conn = sqlite3.connect(db_path)
    p1 = '6b03c2ba7f46d50015481f84'
    n1 = '6b06974c000000002a00e001'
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
            updated TEXT NOT NULL,
            action_type TEXT NOT NULL DEFAULT 'create')''')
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
            updated TEXT NOT NULL,
            remote_plan_id TEXT NOT NULL DEFAULT '')''')
        conn.execute('''CREATE TABLE qianfan_ad_remote_plans (
            remote_plan_id TEXT PRIMARY KEY,
            plan_name TEXT NOT NULL,
            product_id TEXT NOT NULL DEFAULT '',
            product_name TEXT NOT NULL DEFAULT '',
            delivery_mode TEXT NOT NULL DEFAULT '托管plus',
            status TEXT NOT NULL DEFAULT '',
            note_ids_json TEXT NOT NULL DEFAULT '[]',
            note_count INTEGER NOT NULL DEFAULT 0,
            edit_url TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            raw_json TEXT NOT NULL DEFAULT '{}',
            synced_at TEXT NOT NULL)''')
        conn.execute(
            '''INSERT INTO qianfan_ad_remote_plans(
                   remote_plan_id, plan_name, product_id, delivery_mode, status, note_ids_json, note_count, synced_at
               ) VALUES (?,?,?,?,?,?,?,?)''',
            ('238764762', '旧计划', p1, '托管plus', '有效', json.dumps([n1]), 1, '2026-11-26T20:00:00+08:00'),
        )
        conn.execute('PRAGMA user_version=27')
        conn.commit()

        migrate(conn, db_path, 27)
        assert conn.execute('PRAGMA user_version').fetchone()[0] == VERSION
        cols = {row[1] for row in conn.execute('PRAGMA table_info(qianfan_ad_remote_plans)')}
        assert 'product_ids_json' in cols
        assert 'product_notes_json' in cols
        pids_raw, pnotes_raw = conn.execute(
            'SELECT product_ids_json, product_notes_json FROM qianfan_ad_remote_plans WHERE remote_plan_id=?',
            ('238764762',),
        ).fetchone()
        assert json.loads(pids_raw) == [p1]
        assert json.loads(pnotes_raw) == {p1: [n1]}
    finally:
        conn.close()


def test_manual_select_caps_over_100_notes_and_save_remote_merges_local_fallback(tmp_path):
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        svc = QianfanAds(lib)
        p1 = '6b03c2ba7f46d50015481f84'
        p2 = '6af5b8f0de1d8200152f6e7b'
        p3 = '6af5b8f0de1d8200152f6e7c'
        managed_cfg = validate_package_config({**default_standard_config(), 'delivery_mode': '托管'})
        pkg_id = svc.save_package('普通托管包', managed_cfg)

        # 1) build_append_preview manual_select caps > 100 notes and emits warning
        remote_plans = [{
            'remote_plan_id': '900099',
            'plan_name': '托管多品计划',
            'product_id': p1,
            'product_ids': [p1, p2],
            'delivery_mode': '托管',
            'status': '有效',
            'note_ids': ['6b06974c000000002a00e001'],
            'note_count': 1,
        }]
        many_entries = [
            {'product_id': p3, 'product_name': '新蝴蝶品', 'note_id': f'6b06974c000000002a01{i:04x}'}
            for i in range(105)
        ]
        preview = build_append_preview(many_entries, remote_plans, delivery_mode='托管')
        assert len(preview['plans']) == 1
        task = preview['plans'][0]
        assert task['match_status'] == 'manual_select'
        assert task['note_count'] == 100
        assert len(task['items'][0]['note_ids']) == 100
        assert len(task['requested_note_ids']) == 105
        assert any('100' in w and '截断' in w for w in preview['warnings'])

        # 2) save_remote_plans merges create + append published local plans chronologically when detail_ok=False
        _, create_pids = svc.create_batch(
            pkg_id,
            '普通托管包',
            managed_cfg,
            [{
                'plan_name': '托管多品计划',
                'bid': '4.0',
                'items': [
                    {'product_id': p1, 'product_name': '品1', 'note_ids': ['6b06974c000000002a00e001']},
                    {'product_id': p2, 'product_name': '品2', 'note_ids': ['6b05279f0000000023010c01']},
                ],
            }],
        )
        svc.record_plan_result(create_pids[0], 'published', message='已发布')

        _, append_pids = svc.create_append_batch(
            pkg_id,
            '普通托管包',
            managed_cfg,
            [{
                'remote_plan_id': '900099',
                'plan_name': '托管多品计划',
                'items': [
                    {'product_id': p3, 'product_name': '品3', 'note_ids': ['6b06974c000000002a00f001']},
                ],
            }],
        )
        svc.record_plan_result(append_pids[0], 'published', message='已追加')

        svc.save_remote_plans([{
            'remote_plan_id': '900099',
            'plan_name': '托管多品计划',
            'product_id': '',
            'product_ids': [],
            'delivery_mode': '托管',
            'status': '有效',
            'note_ids': [],
            'note_count': 0,
            'detail_ok': False,
        }])
        saved_plan = next(r for r in svc.list_remote_plans(delivery_mode='托管') if r['remote_plan_id'] == '900099')
        assert saved_plan['product_ids'] == [p1, p2, p3]
    finally:
        rt.close()


def test_remote_sync_fallback_stays_in_delivery_mode_and_keeps_one_r2_product(tmp_path):
    rt = Runtime(tmp_path / 'data')
    try:
        svc = QianfanAds(Library(rt))
        standard_product, old_product, latest_product, exact_product = [
            f'{i:024x}' for i in range(1, 5)
        ]
        standard = default_standard_config()
        r2 = default_r2_config()
        for config, rid, name, pid in (
            (standard, '300001', '同名计划', standard_product),
            (standard, '300003', '仅标准计划', standard_product),
            (r2, '300001', '全域计划旧名称', exact_product),
            (r2, '300011', '同名计划', old_product),
            (r2, '300012', '同名计划', latest_product),
            (r2, '300004', '仅全域计划', latest_product),
        ):
            _, ids = svc.create_append_batch(None, '历史计划包', config, [{
                'remote_plan_id': rid,
                'plan_name': name,
                'items': [{'product_id': pid, 'note_ids': ['6b06974c000000002a00e001']}],
            }])
            svc.record_plan_result(ids[0], 'published')

        svc.save_remote_plans([
            {'remote_plan_id': rid, 'plan_name': name, 'detail_ok': False}
            for rid, name in (
                ('300001', '同名计划'), ('300002', '同名计划'), ('300003', '仅标准计划'),
            )
        ], scope=SYNC_SCOPE_R2)
        r2_plans = {row['remote_plan_id']: row for row in svc.list_remote_plans(delivery_mode=R2_DELIVERY_MODE)}
        assert r2_plans['300001']['product_id'] == exact_product
        assert r2_plans['300001']['product_ids'] == [exact_product]
        assert r2_plans['300002']['product_ids'] == [latest_product]
        assert r2_plans['300003']['product_ids'] == []

        svc.save_remote_plans([
            {'remote_plan_id': rid, 'plan_name': name, 'detail_ok': False}
            for rid, name in (('300004', '仅全域计划'), ('300005', '同名计划'))
        ], scope=SYNC_SCOPE_STANDARD)
        standard_plans = {row['remote_plan_id']: row for row in svc.list_remote_plans()}
        assert standard_plans['300004']['product_ids'] == []
        assert standard_plans['300005']['product_ids'] == [standard_product]
    finally:
        rt.close()


def test_r2_config_preview_independent_unpromoted_counts_and_scoped_sync(tmp_path, monkeypatch):
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        p1, p2 = _seed_ledger(lib)
        svc = QianfanAds(lib)

        # 1) R2 config validation
        r2_cfg = validate_package_config(default_r2_config())
        assert r2_cfg['ad_mode'] == AD_MODE_R2
        assert r2_cfg['delivery_mode'] == R2_DELIVERY_MODE
        assert r2_cfg['budget_mode'] == '不限'
        assert r2_cfg['daily_budget'] == ''
        assert r2_cfg['fast_new_customer'] is False
        assert r2_cfg['manual_notes'] is True
        assert max_notes_for_mode(R2_DELIVERY_MODE) == R2_MAX_NOTES_BATCH == 200

        custom_r2 = validate_package_config({
            **default_r2_config(),
            'default_bid': '4.44',
            'budget_mode': '自定义预算',
            'daily_budget': '500',
            'fast_new_customer': True,
        })
        assert custom_r2['default_bid'] == '4.44'
        assert custom_r2['daily_budget'] == '500'
        assert custom_r2['fast_new_customer'] is True

        with pytest.raises(ValueError, match='目标整体ROI'):
            validate_package_config({**default_r2_config(), 'default_bid': ''})
        with pytest.raises(ValueError, match='日预算'):
            validate_package_config({**default_r2_config(), 'budget_mode': '自定义预算', 'daily_budget': ''})
        assert validate_package_config({**custom_r2, 'default_bid': '100'})['default_bid'] == '100'
        with pytest.raises(ValueError, match='目标整体ROI不能大于 100'):
            validate_package_config({**custom_r2, 'default_bid': '100.01'})
        for boundary in ('300', '999999'):
            assert validate_package_config({**custom_r2, 'daily_budget': boundary})['daily_budget'] == boundary
        for out_of_range in ('299.99', '999999.01'):
            with pytest.raises(ValueError, match='日预算须在 300 到 999999 之间'):
                validate_package_config({**custom_r2, 'daily_budget': out_of_range})

        # 2) R2 preview: 1 plan per product, >200 truncation + overflow, soft warning without blocking
        many_entries = [
            {'product_id': p1, 'product_name': '冰川魅蓝水晶耳钉', 'note_id': f'6b06974c000000002a03{i:04x}'}
            for i in range(205)
        ] + [
            {'product_id': p2, 'product_name': '简约藤蔓缠绕耳环', 'note_id': f'6b05279f0000000023010c0{i}'}
            for i in range(1, 3)
        ]
        preview = build_r2_plan_preview(
            '全域包',
            custom_r2,
            many_entries,
            existing_r2_product_ids={p2},
            remote_r2_plans=[{
                'remote_plan_id': '880001',
                'plan_name': '全域_冰川魅蓝水晶耳钉',
                'product_id': p1,
                'delivery_mode': R2_DELIVERY_MODE,
                'status': '有效',
                'note_ids': [],
            }],
        )
        assert len(preview['plans']) == 2
        assert preview['plans'][0]['note_count'] == 200
        assert preview['plans'][1]['note_count'] == 2
        assert len(preview['overflow']) == 1
        assert len(preview['overflow'][0]['note_ids']) == 5
        assert any('200 篇上限' in w for w in preview['warnings'])
        assert any('已有线上在投全域计划' in w for w in preview['warnings'])
        assert any('本地记录已发布过全域计划' in w for w in preview['warnings'])

        # 3) Independent unpromoted tracking across 托管plus / 托管 / 全域推广
        plus_pkg = svc.save_package('Plus包', default_standard_config())
        managed_cfg = validate_package_config({**default_standard_config(), 'delivery_mode': '托管'})
        managed_pkg = svc.save_package('托管包', managed_cfg)
        r2_pkg = svc.save_package('全域包', custom_r2)

        target_nid = '6b06974c000000002a00e001'
        _, plus_ids = svc.create_batch(plus_pkg, 'Plus包', default_standard_config(), [{
            'plan_name': 'plus-1',
            'bid': '4.0',
            'items': [{'product_id': p1, 'product_name': '耳钉', 'note_ids': [target_nid]}],
        }])
        svc.record_plan_result(plus_ids[0], 'published', message='ok', evidence={'remote_plan_id': '10001'})
        _, plus_append = svc.create_append_batch(plus_pkg, 'Plus包', default_standard_config(), [{
            'remote_plan_id': '10001',
            'items': [{'product_id': p1, 'note_ids': [target_nid]}],
        }])
        svc.record_plan_result(plus_append[0], 'published', evidence={'remote_plan_id': '10002'})

        assert len(svc.ledger_entries(only_unpromoted=True, delivery_mode='托管plus')) == 9
        assert len(svc.ledger_entries(only_unpromoted=True, delivery_mode='托管')) == 10
        assert len(svc.ledger_entries(only_unpromoted=True, delivery_mode=R2_DELIVERY_MODE)) == 10

        _, r2_ids = svc.create_batch(r2_pkg, '全域包', custom_r2, [{
            'plan_name': '全域_耳钉',
            'bid': '4.44',
            'items': [{'product_id': p1, 'product_name': '耳钉', 'note_ids': [target_nid]}],
        }])
        svc.record_plan_result(r2_ids[0], 'published', message='ok', evidence={'remote_plan_id': '880001'})

        assert p1 in svc.published_r2_product_ids()
        assert len(svc.ledger_entries(only_unpromoted=True, delivery_mode=R2_DELIVERY_MODE)) == 9
        assert len(svc.ledger_entries(only_unpromoted=True, delivery_mode='托管')) == 10
        row_target = next(r for r in svc.ledger_entries() if r['note_id'] == target_nid)
        assert row_target['promoted_by_mode'] == {'托管plus': 1, '托管': 0, R2_DELIVERY_MODE: 1}

        _, repeated_ids = svc.create_append_batch(r2_pkg, '全域包', custom_r2, [{
            'remote_plan_id': '880001',
            'items': [{'product_id': p1, 'note_ids': [target_nid]}],
        }])
        svc.record_plan_result(repeated_ids[0], 'published', message='线上已存在，无需重复追加')
        assert svc.promoted_note_counts(delivery_mode=R2_DELIVERY_MODE)[(p1, target_nid)] == 1

        # 4) Scoped remote plan sync never wipes the other scope
        svc.save_remote_plans([{
            'remote_plan_id': '238764762',
            'plan_name': '标准Plus计划',
            'product_id': p1,
            'delivery_mode': '托管plus',
            'status': '有效',
            'note_ids': [target_nid],
            'note_count': 1,
        }], synced_at='2026-11-27T10:00:00+08:00', scope=SYNC_SCOPE_STANDARD)
        svc.save_remote_plans([{
            'remote_plan_id': '880001',
            'plan_name': '全域_耳钉',
            'product_id': p1,
            'delivery_mode': R2_DELIVERY_MODE,
            'status': '有效',
            'note_ids': [target_nid],
            'note_count': 1,
        }], synced_at='2026-11-27T11:00:00+08:00', scope=SYNC_SCOPE_R2)

        assert len(svc.list_remote_plans(delivery_mode='托管plus')) == 1
        r2_remote = svc.list_remote_plans(delivery_mode=R2_DELIVERY_MODE)
        assert len(r2_remote) == 1
        assert r2_remote[0]['edit_url'] == 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001?from=manage'
        assert sanitize_ad_edit_url('', '880001', delivery_mode=R2_DELIVERY_MODE) == 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001?from=manage'
        assert svc.remote_plans_synced_at(scope=SYNC_SCOPE_STANDARD) == '2026-11-27T10:00:00+08:00'
        assert svc.remote_plans_synced_at(scope=SYNC_SCOPE_R2) == '2026-11-27T11:00:00+08:00'

        # Re-syncing standard with empty list keeps R2 plans intact
        svc.save_remote_plans([], synced_at='2026-11-27T12:00:00+08:00', scope=SYNC_SCOPE_STANDARD)
        assert len(svc.list_remote_plans(delivery_mode='托管plus')) == 0
        assert len(svc.list_remote_plans(delivery_mode=R2_DELIVERY_MODE)) == 1

        # 5) R2 append preview & 200-note batch validation + edge enqueue
        append_prev = build_append_preview(many_entries[:205], r2_remote, delivery_mode=R2_DELIVERY_MODE)
        assert len(append_prev['plans']) == 1
        assert append_prev['plans'][0]['note_count'] == 200
        assert any('200 篇' in w for w in append_prev['warnings'])
        merged_r2 = merge_append_tasks(append_prev['plans'], delivery_mode=R2_DELIVERY_MODE)
        assert merged_r2[0]['edit_url'].startswith('https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001')

        _, r2_append_ids = svc.create_append_batch(r2_pkg, '全域包', custom_r2, merged_r2)
        assert len(r2_append_ids) == 1
        r2_plan = {
            'plan_name': '全域_ROI边界',
            'bid': '100',
            'items': [{'product_id': p1, 'product_name': '耳钉', 'note_ids': [many_entries[0]['note_id']]}],
        }
        with pytest.raises(ValueError, match='第 2 条计划的目标整体ROI不能大于 100'):
            svc.create_batch(r2_pkg, '全域包', custom_r2, [r2_plan, {**r2_plan, 'bid': '100.01'}])
        _, boundary_ids = svc.create_batch(r2_pkg, '全域包', custom_r2, [r2_plan])
        assert len(boundary_ids) == 1
        with pytest.raises(ValueError, match='200'):
            svc.create_batch(r2_pkg, '全域包', custom_r2, [{
                'plan_name': '全域_超限',
                'bid': '4.0',
                'items': [{'product_id': p1, 'product_name': '耳钉', 'note_ids': [e['note_id'] for e in many_entries[:201]]}],
            }])

        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
        monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
        settings = {'extension': 'a' * 32, 'binding': '1' * 32, 'edge': 'edge.exe', 'profile': 'Default'}
        sync_job = edge.enqueue_ad_sync(settings, scope='r2')
        assert sync_job['scope'] == 'r2'
        edge.release_ad_plan(sync_job)
        app_job = edge.enqueue_ad_append({
            'plan_id': r2_append_ids[0],
            'remote_plan_id': '880001',
            'plan_name': '全域_耳钉',
            'delivery_mode': R2_DELIVERY_MODE,
            'items': merged_r2[0]['items'],
            'submit': False,
        }, settings)
        assert app_job['edit_url'] == 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001?from=manage'
        assert app_job['delivery_mode'] == R2_DELIVERY_MODE
        edge.release_ad_plan(app_job)
    finally:
        rt.close()
