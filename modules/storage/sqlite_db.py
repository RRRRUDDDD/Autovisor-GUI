# -*- coding: utf-8 -*-
"""SQLite 连接、事务、元数据与序列化基础组件."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import weakref
from contextlib import contextmanager
from pathlib import Path

from modules.logger import Logger

logger = Logger()

SCHEMA_VERSION = 1
BUSY_TIMEOUT_MS = 5000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS zhidao_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id TEXT NOT NULL,
    course_name TEXT DEFAULT '',
    exam_id TEXT DEFAULT '',
    eid TEXT,
    question_id TEXT,
    question_type TEXT DEFAULT '',
    content TEXT DEFAULT '',
    options TEXT DEFAULT '[]',
    option_ids_hash TEXT DEFAULT '',
    correct_options TEXT DEFAULT '[]',
    wrong_options TEXT DEFAULT '[]',
    ai_analysis TEXT DEFAULT '',
    last_updated REAL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_zhidao_eid
    ON zhidao_questions(course_id, exam_id, eid) WHERE eid IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_zhidao_qid
    ON zhidao_questions(course_id, exam_id, question_id) WHERE question_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_zhidao_hash
    ON zhidao_questions(course_id, option_ids_hash);
CREATE INDEX IF NOT EXISTS idx_zhidao_content
    ON zhidao_questions(course_id, content);

CREATE TABLE IF NOT EXISTS ai_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id TEXT NOT NULL DEFAULT '',
    course_name TEXT DEFAULT '',
    exam_id TEXT NOT NULL DEFAULT '',
    question_id TEXT NOT NULL,
    version INTEGER DEFAULT 1,
    question_plain TEXT DEFAULT '',
    question_raw TEXT DEFAULT '',
    answer TEXT DEFAULT '',
    answer_content TEXT DEFAULT '',
    question_dict TEXT DEFAULT '{}',
    cache_key TEXT DEFAULT '',
    loose_key TEXT DEFAULT '',
    last_updated REAL DEFAULT 0,
    UNIQUE(course_id, exam_id, question_id, version)
);

CREATE INDEX IF NOT EXISTS idx_ai_plain
    ON ai_questions(course_id, question_plain) WHERE question_plain != '';
CREATE INDEX IF NOT EXISTS idx_ai_cache_key ON ai_questions(course_id, cache_key);
CREATE INDEX IF NOT EXISTS idx_ai_loose_key ON ai_questions(course_id, loose_key);
"""


def _json_dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _json_load(value, default):
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _as_text(value) -> str:
    return "" if value is None else str(value)


def _option_ids(options) -> list[str]:
    ids: list[str] = []
    for option in options or []:
        if isinstance(option, dict):
            raw = option.get("id", option.get("optionId", option.get("option_id")))
            if raw is None:
                continue
            ids.append(str(raw))
        else:
            ids.append(str(option))
    return ids


def option_hash(options) -> str:
    return ",".join(sorted(identifier for identifier in _option_ids(options) if identifier))


def _split_legacy_key(key: str) -> tuple[str, int]:
    base, _, suffix = key.rpartition("_")
    if base and suffix.isdigit():
        return base, int(suffix)
    return key, 1


def _flatten_answer(record: dict) -> str:
    letters = record.get("letters") or []
    if letters:
        return "".join(str(item) for item in letters)
    values = record.get("values") or []
    if values:
        return "；".join(str(item) for item in values)
    return _as_text(record.get("text"))


class _ConnHolder:
    """线程局部 SQLite 连接持有器，线程退出或对象回收时自动关闭句柄。"""

    __slots__ = ("conn", "__weakref__")

    def __init__(self, conn: sqlite3.Connection):
        self.conn: sqlite3.Connection | None = conn

    def close(self) -> None:
        conn = self.conn
        if conn is None:
            return
        self.conn = None
        try:
            conn.close()
        except Exception:
            pass

    def __del__(self) -> None:
        self.close()


_ALL_DATABASES_LOCK = threading.Lock()
_ALL_DATABASES: weakref.WeakSet[SqliteDatabase] = weakref.WeakSet()
_SCHEMA_INIT_LOCK = threading.Lock()
_INITIALIZED_DB_PATHS: dict[str, tuple[int, int]] = {}


def close_all_databases() -> None:
    """关闭本进程所有活跃 SqliteDatabase 的线程局部复用连接（用于服务停机清理）。"""
    with _ALL_DATABASES_LOCK:
        dbs = list(_ALL_DATABASES)
    for db in dbs:
        try:
            db.close()
        except Exception:
            pass


class SqliteDatabase:
    """线程安全的连接复用 SQLite 封装 (WAL + busy_timeout + 写锁重试)."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.lock = threading.RLock()
        self._local = threading.local()
        self._holders_lock = threading.Lock()
        self._holders: weakref.WeakSet[_ConnHolder] = weakref.WeakSet()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with _ALL_DATABASES_LOCK:
            _ALL_DATABASES.add(self)
        self.init_schema()

    def _schema_cache_key(self) -> str | None:
        raw = str(self.db_path)
        if raw == ":memory:" or raw.startswith("file::memory:"):
            return None
        try:
            return str(self.db_path.resolve())
        except OSError:
            return raw

    def _file_identity(self) -> tuple[int, int] | None:
        try:
            st = self.db_path.stat()
        except OSError:
            return None
        if st.st_size <= 0:
            return None
        return (st.st_dev, st.st_ino)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=BUSY_TIMEOUT_MS / 1000,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _get_thread_conn(self) -> sqlite3.Connection:
        holder: _ConnHolder | None = getattr(self._local, "holder", None)
        if holder is not None and holder.conn is not None:
            return holder.conn
        conn = self.connect()
        holder = _ConnHolder(conn)
        self._local.holder = holder
        with self._holders_lock:
            self._holders.add(holder)
        return conn

    def _drop_thread_conn(self) -> None:
        holder: _ConnHolder | None = getattr(self._local, "holder", None)
        self._local.holder = None
        if holder is not None:
            holder.close()
            with self._holders_lock:
                self._holders.discard(holder)

    def close(self) -> None:
        """显式关闭当前数据库实例在所有线程上的复用连接。"""
        with self._holders_lock:
            holders = list(self._holders)
            self._holders.clear()
        for holder in holders:
            holder.close()
        self._local.holder = None

    def __enter__(self) -> SqliteDatabase:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def init_schema(self, *, force: bool = False) -> None:
        cache_key = self._schema_cache_key()
        if not force and cache_key is not None:
            ident = self._file_identity()
            if ident is not None:
                with _SCHEMA_INIT_LOCK:
                    if _INITIALIZED_DB_PATHS.get(cache_key) == ident:
                        return
        with self.lock:
            if not force and cache_key is not None:
                ident = self._file_identity()
                if ident is not None:
                    with _SCHEMA_INIT_LOCK:
                        if _INITIALIZED_DB_PATHS.get(cache_key) == ident:
                            return
            conn = sqlite3.connect(str(self.db_path), timeout=BUSY_TIMEOUT_MS / 1000)
            try:
                conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.executescript(_SCHEMA)
                conn.commit()
            finally:
                conn.close()
            if cache_key is not None:
                ident = self._file_identity()
                if ident is not None:
                    with _SCHEMA_INIT_LOCK:
                        _INITIALIZED_DB_PATHS[cache_key] = ident

    @contextmanager
    def write_cursor(self):
        with self.lock:
            conn = self._get_thread_conn()
            started_tx = False
            try:
                if not conn.in_transaction:
                    conn.execute("BEGIN IMMEDIATE")
                    started_tx = True
                yield conn
                if started_tx and conn.in_transaction:
                    conn.execute("COMMIT")
            except sqlite3.ProgrammingError:
                self._drop_thread_conn()
                raise
            except Exception:
                if started_tx and conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error as rb_exc:
                        logger.debug(f"SQLite 事务回滚失败: {rb_exc}")
                raise

    @contextmanager
    def cursor(self):
        conn = self._get_thread_conn()
        try:
            yield conn
        except sqlite3.ProgrammingError:
            self._drop_thread_conn()
            raise

    def write(self, action):
        last_error = None
        for attempt in range(4):
            try:
                with self.write_cursor() as conn:
                    return action(conn)
            except sqlite3.OperationalError as exc:
                message = str(exc).lower()
                if "locked" not in message and "busy" not in message:
                    raise
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
        raise last_error

    def read(self, action):
        with self.cursor() as conn:
            return action(conn)

    def get_meta(self, key: str) -> str | None:
        try:
            row = self.read(
                lambda conn: conn.execute(
                    "SELECT value FROM meta WHERE key=?", (key,)
                ).fetchone()
            )
        except sqlite3.Error as exc:
            logger.debug(f"读取 meta({key}) 失败: {exc}")
            return None
        return None if row is None else row["value"]

    def set_meta(self, key: str, value: str) -> None:
        def action(conn):
            conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

        self.write(action)

    def checkpoint_and_vacuum(self) -> None:
        try:
            with self.lock:
                self.close()
                conn = sqlite3.connect(
                    str(self.db_path),
                    timeout=BUSY_TIMEOUT_MS / 1000,
                    isolation_level=None,
                )
                try:
                    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    conn.execute("VACUUM")
                finally:
                    conn.close()
        except sqlite3.Error as exc:
            logger.debug(f"SQLite checkpoint/VACUUM 跳过: {exc}")
