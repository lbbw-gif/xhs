from datetime import datetime, timedelta
import json
import sqlite3

import pytest

from xhs_assistant import qianfan_edge as edge
from xhs_assistant.library import Library
from xhs_assistant.qianfan import BEIJING
from xhs_assistant.qianfan_ads import (
    PLUS_STRATEGY_SINGLE,
    PLUS_STRATEGY_SPLIT,
    QianfanAds,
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
