from __future__ import annotations

import json
import logging
import sqlite3
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")
APP_ID = 0x58485341
from .schema import VERSION as SCHEMA_VERSION, migrate


def program_dir() -> Path:
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]


def data_root(value: str | Path | None = None) -> Path:
    path = Path(value).expanduser() if value else program_dir() / "data"
    path = path.resolve()
    if str(path).startswith("\\\\"):
        raise ValueError("数据目录必须位于本机磁盘，暂不支持网络共享目录。")
    return path


def write_json(path: Path, value: dict) -> None:
    import os
    from uuid import uuid4
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(value, out, ensure_ascii=False, indent=2)
            out.flush()
            os.fsync(out.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class Database:
    """All database access runs on one owning thread."""

    def __init__(self, path: Path):
        self.path = path
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xhs-db")
        self._connection: sqlite3.Connection | None = None
        self._closed = False
        try:
            self._executor.submit(self._open).result()
        except BaseException:
            self.close()
            raise

    def _open(self) -> None:
        conn = sqlite3.connect(self.path, timeout=5)
        from .operation_log import safe_text
        conn.create_function('log_safe', 1, safe_text, deterministic=True)
        self._connection = conn
        app_id = conn.execute("PRAGMA application_id").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        has_tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if (app_id not in (0, APP_ID)) or (app_id == 0 and (version or has_tables)):
            raise ValueError("该数据库不属于小红书助手，未执行迁移。")
        if version > SCHEMA_VERSION:
            raise ValueError("数据版本比本程序新，请使用相同或更新版本程序。")
        conn.execute("PRAGMA foreign_keys=ON")
        if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
            raise RuntimeError("无法启用 WAL，请检查数据目录。")
        conn.execute("PRAGMA synchronous=FULL")
        if version < SCHEMA_VERSION:
            migrate(conn, self.path, version)
            conn.execute(f"PRAGMA application_id={APP_ID}")

    def submit(self, work: Callable[[sqlite3.Connection], T]) -> Future[T]:
        if self._closed:
            raise RuntimeError("数据库已关闭。")
        def execute() -> T:
            assert self._connection is not None
            with self._connection:
                return work(self._connection)
        return self._executor.submit(execute)

    def get(self, key: str, default: str = "") -> str:
        def query(conn):
            row = conn.execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
            return row[0] if row else default
        return self.submit(query).result()

    def set(self, key: str, value: str) -> None:
        self.submit(lambda conn: conn.execute(
            "INSERT INTO app_meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value))).result()

    def health(self) -> Future[dict]:
        def query(conn):
            return {
                "integrity": conn.execute("PRAGMA quick_check").fetchone()[0],
                "schema_version": conn.execute("PRAGMA user_version").fetchone()[0],
                "journal_mode": conn.execute("PRAGMA journal_mode").fetchone()[0],
                "foreign_keys": conn.execute("PRAGMA foreign_keys").fetchone()[0],
                "synchronous": conn.execute("PRAGMA synchronous").fetchone()[0],
                "sqlite_version": sqlite3.sqlite_version,
            }
        return self.submit(query)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        def finish():
            if self._connection is not None:
                self._connection.close()
                self._connection = None
        try:
            self._executor.submit(finish).result()
        finally:
            self._executor.shutdown(wait=True)


def release_legacy_web_publication(conn: sqlite3.Connection) -> None:
    """Release stale scheduler ownership without replaying any publication work."""
    from .library import now

    stamp = now()
    conn.execute("""UPDATE browser_fill_attempts SET state='interrupted',updated=?,
        message='上次填写中断，请先检查浏览器已有内容；未自动重试。' WHERE state='running'""", (stamp,))
    conn.execute("""UPDATE publication_plan_items AS i SET state=COALESCE(
        (SELECT r.state FROM publication_records r WHERE r.id=i.attempt_id AND r.draft_id=i.draft_id),
        'failed') WHERE i.state='running'""")
    conn.execute("""UPDATE publication_plans SET state='paused',revision=revision+1,updated=?
        WHERE state='running'""", (stamp,))
    conn.execute('DELETE FROM publication_execution_owner')
    conn.execute('DELETE FROM publication_reservations')


class Runtime:
    def __init__(self, root: Path, *, settings_path: Path | None = None):
        from PySide6.QtCore import QLockFile
        self.settings_path = settings_path
        self.root = data_root(root)
        from . import manual_notes
        manual_notes.guard_directory(self.root)
        if (self.root / "RESTORE_FAILED.txt").exists():
            raise ValueError("此目录有失败的恢复记录，请重新恢复到新目录。")
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(self.root / ".instance.lock"))
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            error = self.lock.error()
            if error == QLockFile.LockError.LockFailedError:
                pid, hostname, application = self.lock.getLockInfo()
                owner = f"锁记录进程：{pid}（{application}，{hostname}）\n" if pid > 0 else "暂时无法读取占用进程信息。\n"
                raise RuntimeError(
                    "此数据目录已被另一个助手实例锁定。\n" + owner +
                    f"数据目录：{self.root}\n"
                    "请先正常关闭已打开的助手窗口，再重新启动。源码启动的进程可能显示为 pythonw.exe。\n"
                    "若仍无法启动，请提供上述进程信息；不要删除锁文件或批量结束 Python 进程。")
            if error == QLockFile.LockError.PermissionError:
                raise RuntimeError(f"无法在数据目录创建锁文件，请检查目录写入权限或安全软件限制。\n数据目录：{self.root}")
            raise RuntimeError(f"无法锁定数据目录（{error.name}），请检查磁盘及目录状态。\n数据目录：{self.root}")
        self.db: Database | None = None
        self.logger = logging.getLogger("xhs." + str(self.root))
        self.handler = None
        try:
            if manual_notes.ENABLED:
                write_json(self.root / manual_notes.MARKER, {'edition':'manual-notes','version':1})
            for name in ("assets", "results", "jobs", "cache", "logs", "backups"):
                (self.root / name).mkdir(exist_ok=True)
            self.handler = RotatingFileHandler(self.root / "logs" / "app.log", maxBytes=2_000_000,
                                              backupCount=3, encoding="utf-8")
            self.handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            self.logger.addHandler(self.handler)
            self.logger.setLevel(logging.INFO)
            self.logger.propagate = False
            self.db = Database(self.root / "xhs.sqlite3")
            self.db.submit(lambda c: c.execute("UPDATE codex_rounds SET state='interrupted',error='上次请求中断；未自动恢复，请手动继续。' WHERE state IN ('queued','running')")).result()
            self.db.submit(lambda c: c.execute("UPDATE codex_batches SET state='interrupted',message='上次处理已中断，请手动继续。' WHERE state='running'")).result()
            self.db.submit(lambda c: c.execute("UPDATE provenance_checks SET state='interrupted',message='上次检测中断；未自动重发，请手动补检测。' WHERE state IN ('queued','running')")).result()
            self.db.submit(lambda c: c.execute("UPDATE image_jobs SET state='interrupted',message='上次运行中断，请手动重试。' WHERE state IN ('queued','running')")).result()
            self.db.submit(lambda c: c.execute("UPDATE copy_jobs SET state='interrupted',error='上次运行中断；未自动重试，请核对后手动重新发起。' WHERE state='running'")).result()
            self.db.submit(release_legacy_web_publication).result()
            self.db.set("launch_count", str(int(self.db.get("launch_count", "0")) + 1))
            from .operation_log import OperationLog
            OperationLog(self.db).record('系统','已启动','操作日志与当前资料目录一同保存。').result()
            self.logger.info("Application started")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.db is not None:
            self.db.close()
            self.db = None
        if self.handler is not None:
            self.logger.info("Application stopped")
            self.logger.removeHandler(self.handler)
            self.handler.close()
            self.handler = None
        self.lock.unlock()
