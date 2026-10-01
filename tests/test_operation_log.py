import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from test_browser_fill import scene, ready, FakePage
from xhs_assistant.operation_log import OperationLog, safe_text, format_rows
from xhs_assistant.storage import Runtime


def test_state_and_history_commit_together_and_repeated_checkpoints_deduplicate(scene):
    service,attempt=ready(scene);db=scene[0].db;log=OperationLog(db)
    key=attempt['snapshot']['draft_id']
    def update(c):
        c.execute("UPDATE browser_fill_attempts SET stage='上传图片' WHERE id=?",(attempt['id'],))
    old=log.read(key,source='浏览器填写').result()
    def rollback(c):update(c);raise ValueError('rollback')
    with pytest.raises(ValueError):db.submit(rollback).result()
    assert log.read(key,source='浏览器填写').result()==old
    db.submit(update).result();db.submit(update).result()
    rows=log.read(key,source='浏览器填写').result()
    assert len(rows)==len(old)+1 and rows[0]['stage']=='上传图片'


def test_concurrent_logs_filters_pagination_and_redaction(tmp_path):
    r=Runtime(tmp_path/'data');log=OperationLog(r.db)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i:log.record('资料管理','操作',f'第 {i} 次',str(i%2),'错误').result(),range(25)))
        log.record('资料管理','失败','Authorization: Bearer SECRET\napi_key=SECRET\nhttps://host/?token=SECRET','0','错误').result()
        first=log.read('0','错误',limit=5).result()
        second=log.read('0','错误',before=first[-1]['id'],limit=100).result()
        assert len(first+second)==14
        assert len({row['id'] for row in first+second})==14
        assert 'SECRET' not in format_rows(first+second)
        assert all(row['task_id']=='0' and row['level']=='错误' for row in first+second)
    finally:r.close()
    r=Runtime(tmp_path/'data')
    try:assert len(OperationLog(r.db).read('0','错误').result())==14
    finally:r.close()


def test_v8_migration_and_interrupted_job_are_traceable(scene):
    service,attempt=ready(scene);runtime=scene[0];root=runtime.root;runtime.close()
    with sqlite3.connect(root/'xhs.sqlite3') as c:
        for name, in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'operation_%'").fetchall():
            c.execute('DROP TRIGGER '+name)
        c.execute('DROP TABLE track_browser_bindings')
        for table in ('skill_attempts','skill_batches','skill_preferences','topic_aliases','topic_sources','topics','topic_preferences','draft_sources'): c.execute('DROP TABLE '+table)
        c.execute('DROP TABLE operation_events');c.execute('PRAGMA user_version=8')
    r=Runtime(root)
    try:
        rows=OperationLog(r.db).read(attempt['snapshot']['draft_id'],source='浏览器填写').result()
        assert len(rows)==2
        assert any(row['stage'].startswith('历史状态') for row in rows)
        assert rows[0]['level']=='提醒'
        from xhs_assistant.schema import VERSION
        assert len(list((root/'backups').glob(f'before-v{VERSION}-*.sqlite3')))==1
    finally:r.close()


def test_browser_service_logs_original_task_and_error_reason(scene):
    service,attempt=ready(scene);page=FakePage()
    def fail(product):
        from xhs_assistant.browser_fill import FillError
        raise FillError('结果不唯一，请检查商品')
    page.attach_product=fail
    service.run(attempt,page,Event())
    rows=OperationLog(scene[0].db).read(attempt['snapshot']['draft_id'],'错误','浏览器填写').result()
    assert len(rows)==1 and '结果不唯一' in rows[0]['message']


def test_backup_and_restore_preserve_logs(scene,tmp_path):
    r,lib,*_=scene
    OperationLog(r.db).record('资料管理','测试备份记录').result()
    archive=tmp_path/'backup.zip';lib.backup(archive)
    from xhs_assistant.library import Library
    Library.restore(archive,tmp_path/'restored')
    restored=Runtime(tmp_path/'restored')
    try:assert any(row['stage']=='测试备份记录' for row in OperationLog(restored.db).read().result())
    finally:restored.close()
