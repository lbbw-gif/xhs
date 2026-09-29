from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from xhs_assistant.storage import Database, Runtime, write_json
from xhs_assistant.integrations.bitbrowser import BitBrowser


def test_persistence_and_pragmas(tmp_path):
    path = tmp_path / "中文.sqlite3"
    db = Database(path)
    db.set("example", "中文数据")
    info = db.health().result()
    assert (info['integrity'], info['journal_mode'], info['foreign_keys'], info['synchronous']) == ('ok','wal',1,2)
    db.close()
    db = Database(path)
    assert db.get("example") == "中文数据"
    db.close()


def test_transaction_rolls_back_and_queue_survives(tmp_path):
    db = Database(tmp_path / "app.sqlite3")
    def fail(conn):
        conn.execute("INSERT INTO app_meta VALUES ('partial','bad')")
        raise ValueError("interrupted")
    with pytest.raises(ValueError):
        db.submit(fail).result()
    assert db.get("partial") == ""
    db.set("later", "ok")
    assert db.get("later") == "ok"
    db.close()


def test_concurrent_callers_keep_all_writes(tmp_path):
    db = Database(tmp_path / "app.sqlite3")
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda n: db.set(str(n),str(n)),range(30)))
    assert db.submit(lambda conn: conn.execute("SELECT count(*) FROM app_meta").fetchone()[0]).result() == 30
    db.close()


def test_unknown_database_is_not_modified(tmp_path):
    path = tmp_path / "foreign.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE old_data (value TEXT)")
    conn.commit(); conn.close()
    before = path.read_bytes()
    with pytest.raises(ValueError): Database(path)
    assert path.read_bytes() == before


def test_newer_schema_is_not_downgraded(tmp_path):
    path = tmp_path / "future.sqlite3"
    db = Database(path)
    db.submit(lambda conn: conn.execute("PRAGMA user_version=999")).result()
    db.close()
    before = path.read_bytes()
    with pytest.raises(ValueError): Database(path)
    assert path.read_bytes() == before


def test_runtime_exclusive_lock_and_reopen(tmp_path):
    runtime = Runtime(tmp_path / "独立数据")
    try:
        with pytest.raises(RuntimeError) as caught: Runtime(runtime.root)
        assert str(runtime.root) in str(caught.value)
        import os
        assert str(os.getpid()) in str(caught.value)
        assert 'pythonw.exe' in str(caught.value)
        assert runtime.db.get("launch_count") == "1"
    finally: runtime.close()
    second = Runtime(runtime.root)
    assert second.db.get("launch_count") == "2"
    second.close()


def test_independent_data_roots(tmp_path):
    one = Runtime(tmp_path / "one"); two = Runtime(tmp_path / "two")
    try:
        one.db.set("only_one", "yes")
        assert two.db.get("only_one") == ""
    finally: one.close(); two.close()


def test_atomic_json_and_existing_selftest_rejection(tmp_path):
    path = tmp_path / "状态.json"
    write_json(path, {"text":"中文"})
    assert json.loads(path.read_text(encoding='utf-8'))['text'] == '中文'
    assert list(tmp_path.glob('*.tmp')) == []
    result = subprocess.run([sys.executable,'main.py','--self-test',str(tmp_path)],capture_output=True)
    assert result.returncode == 2
    assert not (tmp_path / 'data').exists()


@pytest.mark.parametrize('url',['https://example.com','http://127.0.0.1@evil.example','http://127.0.0.1:54345/?token=x'])
def test_probe_rejects_remote_or_credential_urls(url):
    with pytest.raises(ValueError): BitBrowser(url)


def test_bit_profile_filter_does_not_expose_secrets():
    client = BitBrowser()
    client._post = lambda endpoint,payload: {'list':[{'id':'local-id','seq':1,'password':'do-not-save','cookie':'private'}]}
    assert client.profiles() == [{'id':'local-id','seq':1}]


def test_process_lock_and_abnormal_exit_recovery(tmp_path):
    import time
    data = tmp_path / "process-data"
    marker = tmp_path / "ready.txt"
    code = "from pathlib import Path; from xhs_assistant.storage import Runtime; import time; r=Runtime(Path(" + repr(str(data)) + ")); r.db.set('durable','saved'); Path(" + repr(str(marker)) + ").write_text('ready'); time.sleep(30)"
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 8
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker.exists(), child.poll()
        with pytest.raises(RuntimeError): Runtime(data)
    finally:
        if child.poll() is None: child.terminate()
        child.communicate(timeout=5)
    recovered = Runtime(data)
    try:
        assert recovered.db.get("durable") == "saved"
        assert recovered.db.health().result()["integrity"] == "ok"
    finally: recovered.close()
