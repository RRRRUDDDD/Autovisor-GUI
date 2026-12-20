# -*- coding: utf-8 -*-
"""统一 SQLite 题库缓存门面.

替代分散的 JSON 题库:

* ``zhidao_questions``: 知到作业/考试题目, 支持 ``eid`` 与 ``question_id`` 双键桥接,
  记录正确选项组合与历史错题组合.
* ``ai_questions``: AI 智慧课接口考试/掌握度缓存, 保留 ``cache_key`` + ``loose_key``
  两层精确键与 ``difflib`` 模糊兜底, 并允许按课程跨 ``exam_id`` 检索.

底层拆分为 ``modules.storage`` 下的独立组件 (SQLite 连接事务、知到仓储、AI 仓储、
旧 JSON 迁移与导入导出服务), 本模块保留 ``AiQuestionStore`` 及原有对外 API 100% 兼容.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from modules.storage.ai_repo import FUZZY_MIN_LENGTH, FUZZY_RATIO, AiQuestionRepo
from modules.storage.migrator import LegacyJsonMigrator
from modules.storage.sqlite_db import (
    _SCHEMA,
    BUSY_TIMEOUT_MS,
    SCHEMA_VERSION,
    SqliteDatabase,
    _as_text,
    _flatten_answer,
    _json_dumps,
    _json_load,
    _option_ids,
    _split_legacy_key,
    option_hash,
)
from modules.storage.transfer import StoreTransferService
from modules.storage.zhidao_repo import WRONG_COMBO_LIMIT, ZhidaoQuestionRepo

__all__ = [
    "AiQuestionStore",
    "BUSY_TIMEOUT_MS",
    "FUZZY_MIN_LENGTH",
    "FUZZY_RATIO",
    "SCHEMA_VERSION",
    "WRONG_COMBO_LIMIT",
    "option_hash",
]


class AiQuestionStore:
    """Sqlite-backed question bank shared by exam / homework / mastery modules."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        data_root: str | Path | None = None,
        migrate: bool = True,
    ):
        if db_path is None:
            from modules.utils import get_runtime_path

            db_path = get_runtime_path("data", "questions_bank.db")
        if data_root is None:
            from modules.utils import get_runtime_path

            data_root = get_runtime_path("data")
        self.db_path = Path(db_path)
        self.data_root = Path(data_root)
        self._db = SqliteDatabase(self.db_path)
        self._lock = self._db.lock
        self._zhidao = ZhidaoQuestionRepo(self._db)
        self._ai = AiQuestionRepo(self._db)
        self._migrator = LegacyJsonMigrator(self._db, self._ai, self.data_root)
        self._transfer = StoreTransferService(
            self._db, self._zhidao, self._ai, self._migrator
        )
        if migrate:
            self.migrate_legacy_json()

    # ------------------------------------------------------------------ sqlite
    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> AiQuestionStore:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _connect(self) -> sqlite3.Connection:
        return self._db.connect()

    def _init_schema(self) -> None:
        self._db.init_schema()

    def _write_cursor(self):
        return self._db.write_cursor()

    def _cursor(self):
        return self._db.cursor()

    def _write(self, action):
        return self._db.write(action)

    def _read(self, action):
        return self._db.read(action)

    # -------------------------------------------------------------------- meta
    def get_meta(self, key: str) -> str | None:
        return self._db.get_meta(key)

    def set_meta(self, key: str, value: str) -> None:
        self._db.set_meta(key, value)

    # ------------------------------------------------------------------- rows
    @staticmethod
    def _zhidao_row(row: sqlite3.Row) -> dict:
        return ZhidaoQuestionRepo.row_to_dict(row)

    @staticmethod
    def _ai_row(row: sqlite3.Row) -> dict:
        return AiQuestionRepo.row_to_dict(row)

    @staticmethod
    def _merge_zhidao_rows(primary, secondary) -> dict:
        return ZhidaoQuestionRepo.merge_rows(primary, secondary)

    # -------------------------------------------------------- zhidao: queries
    def _find_zhidao(
        self,
        conn,
        course_id: str,
        exam_id: str | None = None,
        *,
        eid: str | None = None,
        question_id: str | None = None,
    ) -> sqlite3.Row | None:
        return self._zhidao.find_conn(
            conn, course_id, exam_id, eid=eid, question_id=question_id
        )

    def _bridge_zhidao(
        self,
        conn,
        course_id: str,
        exam_id: str,
        *,
        question_id: str,
        hashed: str,
        content: str,
        exclude_id: int | None = None,
    ) -> sqlite3.Row | None:
        return self._zhidao.bridge_conn(
            conn,
            course_id,
            exam_id,
            question_id=question_id,
            hashed=hashed,
            content=content,
            exclude_id=exclude_id,
        )

    def _bridge_zhidao_for_eid(
        self,
        conn,
        course_id: str,
        exam_id: str,
        *,
        hashed: str,
        content: str,
    ) -> sqlite3.Row | None:
        return self._zhidao.bridge_for_eid_conn(
            conn, course_id, exam_id, hashed=hashed, content=content
        )

    def get_by_eid(self, course_id, eid, exam_id=None) -> dict | None:
        return self._zhidao.get_by_eid(course_id, eid, exam_id=exam_id)

    def get_by_id(self, course_id, question_id, exam_id=None) -> dict | None:
        return self._zhidao.get_by_id(course_id, question_id, exam_id=exam_id)

    def find_by_hash(self, course_id, hashed, exam_id=None) -> dict | None:
        return self._zhidao.find_by_hash(course_id, hashed, exam_id=exam_id)

    def find_by_content(self, course_id, content, exam_id=None) -> dict | None:
        return self._zhidao.find_by_content(course_id, content, exam_id=exam_id)

    def find_zhidao_row(
        self,
        course_id,
        exam_id,
        *,
        eid=None,
        hashed: str = "",
        content: str = "",
    ) -> dict | None:
        return self._zhidao.find_row_with_cross_fallback(
            course_id, exam_id, eid=eid, hashed=hashed, content=content
        )

    def remember_zhidao_question(
        self,
        course_id,
        exam_id,
        *,
        eid=None,
        question_id=None,
        options=None,
        question_type: str = "",
        content: str = "",
        course_name: str = "",
    ) -> dict | None:
        return self._zhidao.remember_question(
            course_id,
            exam_id,
            eid=eid,
            question_id=question_id,
            options=options,
            question_type=question_type,
            content=content,
            course_name=course_name,
        )

    # -------------------------------------------------- zhidao: write / bridge
    def save_options_by_eid(
        self,
        course_id,
        exam_id,
        eid,
        options,
        *,
        question_type: str = "",
        content: str = "",
        course_name: str = "",
    ) -> int:
        return self._zhidao.save_options_by_eid(
            course_id,
            exam_id,
            eid,
            options,
            question_type=question_type,
            content=content,
            course_name=course_name,
        )

    def save_options_by_id(
        self,
        course_id,
        exam_id,
        question_id,
        options,
        *,
        question_type: str = "",
        content: str = "",
        course_name: str = "",
    ) -> int:
        return self._zhidao.save_options_by_id(
            course_id,
            exam_id,
            question_id,
            options,
            question_type=question_type,
            content=content,
            course_name=course_name,
        )

    def record_wrong(
        self,
        course_id,
        exam_id="",
        *,
        eid=None,
        question_id=None,
        wrong_options=None,
        preserve_order: bool = False,
    ) -> int:
        return self._zhidao.record_wrong(
            course_id,
            exam_id,
            eid=eid,
            question_id=question_id,
            wrong_options=wrong_options,
            preserve_order=preserve_order,
        )

    def mark_correct(
        self,
        course_id,
        exam_id="",
        *,
        eid=None,
        question_id=None,
        correct_options=None,
        ai_analysis=None,
        auto_clear_wrong: bool = True,
    ) -> int:
        return self._zhidao.mark_correct(
            course_id,
            exam_id,
            eid=eid,
            question_id=question_id,
            correct_options=correct_options,
            ai_analysis=ai_analysis,
            auto_clear_wrong=auto_clear_wrong,
        )

    def list_zhidao(self, course_id, exam_id=None) -> list[dict]:
        return self._zhidao.list_questions(course_id, exam_id=exam_id)

    # ------------------------------------------------------------- ai: write
    def _upsert_ai_question_conn(
        self,
        conn: sqlite3.Connection,
        course_id,
        exam_id,
        question_id,
        version: int = 1,
        *,
        question_plain: str = "",
        question_raw: str = "",
        answer: str = "",
        answer_content: str = "",
        question_dict=None,
        course_name: str = "",
    ) -> int:
        return self._ai.upsert_conn(
            conn,
            course_id,
            exam_id,
            question_id,
            version,
            question_plain=question_plain,
            question_raw=question_raw,
            answer=answer,
            answer_content=answer_content,
            question_dict=question_dict,
            course_name=course_name,
        )

    def upsert_ai_question(
        self,
        course_id,
        exam_id,
        question_id,
        version: int = 1,
        *,
        question_plain: str = "",
        question_raw: str = "",
        answer: str = "",
        answer_content: str = "",
        question_dict=None,
        course_name: str = "",
    ) -> int:
        return self._ai.upsert(
            course_id,
            exam_id,
            question_id,
            version,
            question_plain=question_plain,
            question_raw=question_raw,
            answer=answer,
            answer_content=answer_content,
            question_dict=question_dict,
            course_name=course_name,
        )

    def upsert_ai_questions_batch(self, items: list[dict]) -> int:
        return self._ai.upsert_batch(items)

    # -------------------------------------------------------------- ai: query
    def get_ai_question(
        self, course_id, exam_id, question_id, version: int = 1
    ) -> dict | None:
        return self._ai.get(course_id, exam_id, question_id, version=version)

    def load_course_questions(self, course_id) -> list[dict]:
        return self._ai.load_course_questions(course_id)

    def search_in_course(
        self,
        course_id,
        question: str,
        *,
        exclude_exam_id: str | None = None,
    ) -> dict | None:
        return self._ai.search_in_course(
            course_id, question, exclude_exam_id=exclude_exam_id
        )

    # ------------------------------------------------------------- migration
    def migrate_legacy_json(self, data_root=None, *, force: bool = False) -> int:
        return self._migrator.migrate_legacy_json(data_root, force=force)

    def migrate_course_json_dir(
        self, course_id, directory, *, force: bool = False
    ) -> int:
        return self._migrator.migrate_course_json_dir(
            course_id, directory, force=force
        )

    def migrate_mastery_file(
        self, mastery_path: str | Path, *, force: bool = False
    ) -> int:
        return self._migrator.migrate_mastery_file(mastery_path, force=force)

    def _migrate_course_dir(self, course_id, directory: Path) -> int:
        return self._migrator.migrate_course_dir(course_id, directory)

    def _migrate_mastery(self, path: Path) -> int:
        return self._migrator.migrate_mastery(path)

    # ---------------------------------------------------------- export/import
    def export_data(self, course_id=None) -> dict:
        return self._transfer.export_data(course_id=course_id)

    def import_data(self, payload) -> dict:
        return self._transfer.import_data(payload)

    def _import_zhidao_item(self, item: dict) -> bool:
        return self._zhidao.import_item(item)

    def _import_zhidao_item_conn(self, conn: sqlite3.Connection, item: dict) -> bool:
        return self._zhidao.import_item_conn(conn, item)

    # ------------------------------------------------------------------- misc
    def _clear_json_snapshots(self, course_id=None) -> int:
        return self._migrator.clear_json_snapshots(course_id=course_id)

    def clear(self, course_id=None, *, include_snapshots: bool = True) -> dict:
        return self._transfer.clear(
            course_id=course_id, include_snapshots=include_snapshots
        )

    def stats(self, course_id=None) -> dict:
        return self._transfer.stats(course_id=course_id)


# Preserve private helper symbols for backward compatibility
_LEGACY_HELPERS = (
    _SCHEMA,
    _as_text,
    _flatten_answer,
    _json_dumps,
    _json_load,
    _option_ids,
    _split_legacy_key,
)
