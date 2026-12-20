# -*- coding: utf-8 -*-
"""题库导出、导入、清理与统计服务."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from modules.storage.ai_repo import AiQuestionRepo
from modules.storage.migrator import LegacyJsonMigrator
from modules.storage.sqlite_db import SCHEMA_VERSION, SqliteDatabase
from modules.storage.zhidao_repo import ZhidaoQuestionRepo


class StoreTransferService:
    """负责题库的 JSON 导出/导入、清理与聚合统计."""

    def __init__(
        self,
        db: SqliteDatabase,
        zhidao_repo: ZhidaoQuestionRepo,
        ai_repo: AiQuestionRepo,
        migrator: LegacyJsonMigrator,
    ):
        self._db = db
        self._zhidao = zhidao_repo
        self._ai = ai_repo
        self._migrator = migrator

    def export_data(self, course_id=None) -> dict:
        def action(conn):
            if course_id is None:
                zhidao = conn.execute("SELECT * FROM zhidao_questions ORDER BY id").fetchall()
                ai = conn.execute("SELECT * FROM ai_questions ORDER BY id").fetchall()
            else:
                zhidao = conn.execute(
                    "SELECT * FROM zhidao_questions WHERE course_id=? ORDER BY id",
                    (str(course_id),),
                ).fetchall()
                ai = conn.execute(
                    "SELECT * FROM ai_questions WHERE course_id=? ORDER BY id",
                    (str(course_id),),
                ).fetchall()
            return zhidao, ai

        zhidao_rows, ai_rows = self._db.read(action)
        zhidao = []
        for row in zhidao_rows:
            item = self._zhidao.row_to_dict(row)
            item.pop("id", None)
            zhidao.append(item)
        ai = []
        for row in ai_rows:
            item = self._ai.row_to_dict(row)
            item.pop("id", None)
            ai.append(item)
        return {
            "schema_version": SCHEMA_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "zhidao_questions": zhidao,
            "ai_questions": ai,
        }

    def import_data(self, payload) -> dict:
        if isinstance(payload, (str, bytes)):
            payload = json.loads(payload)
        if not isinstance(payload, dict):
            raise ValueError("导入内容必须是 JSON 对象")
        zhidao_items = payload.get("zhidao_questions") or []
        ai_items = payload.get("ai_questions") or []
        if not isinstance(zhidao_items, list) or not isinstance(ai_items, list):
            raise ValueError("zhidao_questions / ai_questions 必须是数组")

        def action(conn):
            counts = {"zhidao_questions": 0, "ai_questions": 0}
            for item in zhidao_items:
                if isinstance(item, dict) and self._zhidao.import_item_conn(conn, item):
                    counts["zhidao_questions"] += 1
            for item in ai_items:
                if not isinstance(item, dict):
                    continue
                question_id = item.get("question_id")
                if question_id is None:
                    continue
                self._ai.upsert_conn(
                    conn,
                    item.get("course_id", ""),
                    item.get("exam_id", ""),
                    question_id,
                    item.get("version", 1),
                    question_plain=item.get("question_plain", ""),
                    question_raw=item.get("question_raw", ""),
                    answer=item.get("answer", ""),
                    answer_content=item.get("answer_content", ""),
                    question_dict=item.get("question_dict") or {},
                    course_name=item.get("course_name", ""),
                )
                counts["ai_questions"] += 1
            return counts

        return self._db.write(action)

    def clear(self, course_id=None, *, include_snapshots: bool = True) -> dict:
        def action(conn):
            if course_id is None:
                zhidao_cur = conn.execute("DELETE FROM zhidao_questions")
                ai_cur = conn.execute("DELETE FROM ai_questions")
            else:
                zhidao_cur = conn.execute(
                    "DELETE FROM zhidao_questions WHERE course_id=?", (str(course_id),)
                )
                ai_cur = conn.execute(
                    "DELETE FROM ai_questions WHERE course_id=?", (str(course_id),)
                )
            return max(0, int(zhidao_cur.rowcount or 0)), max(
                0, int(ai_cur.rowcount or 0)
            )

        zhidao_deleted, ai_deleted = self._db.write(action)
        if course_id is None and (zhidao_deleted > 0 or ai_deleted > 0):
            self._db.checkpoint_and_vacuum()
        json_deleted = (
            self._migrator.clear_json_snapshots(course_id) if include_snapshots else 0
        )
        return {
            "zhidao_questions": zhidao_deleted,
            "ai_questions": ai_deleted,
            "json_files": json_deleted,
        }

    def stats(self, course_id=None) -> dict:
        def action(conn):
            if course_id is None:
                zhidao = conn.execute(
                    "SELECT COUNT(*) AS n FROM zhidao_questions"
                ).fetchone()["n"]
                ai = conn.execute("SELECT COUNT(*) AS n FROM ai_questions").fetchone()["n"]
            else:
                zhidao = conn.execute(
                    "SELECT COUNT(*) AS n FROM zhidao_questions WHERE course_id=?",
                    (str(course_id),),
                ).fetchone()["n"]
                ai = conn.execute(
                    "SELECT COUNT(*) AS n FROM ai_questions WHERE course_id=?",
                    (str(course_id),),
                ).fetchone()["n"]
            meta_row = conn.execute(
                "SELECT value FROM meta WHERE key=?", ("legacy_json_migrated",)
            ).fetchone()
            migrated = meta_row is not None and meta_row["value"] == "1"
            return int(zhidao), int(ai), migrated

        zhidao, ai, legacy_migrated = self._db.read(action)
        return {
            "db_path": str(self._db.db_path),
            "schema_version": SCHEMA_VERSION,
            "zhidao_questions": zhidao,
            "ai_questions": ai,
            "legacy_migrated": legacy_migrated,
        }
