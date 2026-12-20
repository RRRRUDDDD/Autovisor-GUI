# -*- coding: utf-8 -*-
"""AI 智慧课题目缓存仓储 (ai_questions 表)."""
from __future__ import annotations

import difflib
import sqlite3
import time

from modules.storage.sqlite_db import (
    SqliteDatabase,
    _as_text,
    _json_dumps,
    _json_load,
)
from modules.text_utils import cache_key, loose_key

FUZZY_MIN_LENGTH = 12
FUZZY_RATIO = 0.85


class AiQuestionRepo:
    """管理 ai_questions 表的写入、批量导入与三层匹配检索."""

    def __init__(self, db: SqliteDatabase):
        self._db = db

    @staticmethod
    def row_to_dict(row: sqlite3.Row) -> dict:
        data = dict(row)
        data["question_dict"] = _json_load(data.get("question_dict"), {})
        return data

    def upsert_conn(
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
        course_id = _as_text(course_id)
        exam_id = _as_text(exam_id)
        question_id = _as_text(question_id)
        try:
            version = int(version or 1)
        except (TypeError, ValueError):
            version = 1
        plain = _as_text(question_plain)
        now = time.time()

        row = conn.execute(
            "SELECT * FROM ai_questions WHERE course_id=? AND exam_id=? "
            "AND question_id=? AND version=?",
            (course_id, exam_id, question_id, version),
        ).fetchone()
        if row is not None:
            current_plain = row["question_plain"] or ""
            merged_plain = plain or current_plain
            merged_raw = _as_text(question_raw) or (row["question_raw"] or "")
            merged_answer = _as_text(answer) or (row["answer"] or "")
            merged_content = _as_text(answer_content) or (row["answer_content"] or "")
            existing_dict = _json_load(row["question_dict"], {})
            if question_dict is None or question_dict == {}:
                merged_dict = existing_dict
            else:
                merged_dict = question_dict
            conn.execute(
                "UPDATE ai_questions SET course_name=COALESCE(NULLIF(?, ''), course_name), "
                "question_plain=?, question_raw=?, answer=?, answer_content=?, "
                "question_dict=?, cache_key=?, loose_key=?, last_updated=? WHERE id=?",
                (
                    _as_text(course_name),
                    merged_plain,
                    merged_raw,
                    merged_answer,
                    merged_content,
                    _json_dumps(merged_dict),
                    cache_key(merged_plain),
                    loose_key(merged_plain),
                    now,
                    row["id"],
                ),
            )
            return int(row["id"])
        cursor = conn.execute(
            "INSERT INTO ai_questions(course_id, course_name, exam_id, question_id, "
            "version, question_plain, question_raw, answer, answer_content, "
            "question_dict, cache_key, loose_key, last_updated) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                course_id,
                _as_text(course_name),
                exam_id,
                question_id,
                version,
                plain,
                _as_text(question_raw),
                _as_text(answer),
                _as_text(answer_content),
                _json_dumps(question_dict or {}),
                cache_key(plain),
                loose_key(plain),
                now,
            ),
        )
        return int(cursor.lastrowid)

    def upsert(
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
        return self._db.write(
            lambda conn: self.upsert_conn(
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
        )

    def upsert_batch(self, items: list[dict]) -> int:
        if not items:
            return 0

        def action(conn):
            count = 0
            for item in items:
                self.upsert_conn(
                    conn,
                    item.get("course_id", ""),
                    item.get("exam_id", ""),
                    item.get("question_id", ""),
                    item.get("version", 1),
                    question_plain=item.get("question_plain", ""),
                    question_raw=item.get("question_raw", ""),
                    answer=item.get("answer", ""),
                    answer_content=item.get("answer_content", ""),
                    question_dict=item.get("question_dict") or {},
                    course_name=item.get("course_name", ""),
                )
                count += 1
            return count

        return self._db.write(action)

    def get(
        self, course_id, exam_id, question_id, version: int = 1
    ) -> dict | None:
        def action(conn):
            return conn.execute(
                "SELECT * FROM ai_questions WHERE course_id=? AND exam_id=? "
                "AND question_id=? AND version=?",
                (str(course_id), _as_text(exam_id), str(question_id), int(version or 1)),
            ).fetchone()

        row = self._db.read(action)
        return None if row is None else self.row_to_dict(row)

    def load_course_questions(self, course_id) -> list[dict]:
        def action(conn):
            return conn.execute(
                "SELECT * FROM ai_questions WHERE course_id=? ORDER BY id",
                (str(course_id),),
            ).fetchall()

        return [self.row_to_dict(row) for row in self._db.read(action)]

    def search_in_course(
        self,
        course_id,
        question: str,
        *,
        exclude_exam_id: str | None = None,
    ) -> dict | None:
        """精确 cache_key -> 精确 loose_key -> 同课程 difflib 模糊匹配（单事务 + 快速剪枝）."""
        course_id = _as_text(course_id)
        target_cache = cache_key(question)
        target_loose = loose_key(question)
        if not target_cache and not target_loose:
            return None

        where = "course_id=? AND COALESCE(answer,'')<>''"
        args: list = [course_id]
        if exclude_exam_id is not None:
            where += " AND exam_id<>?"
            args.append(str(exclude_exam_id))

        def action(conn):
            if target_cache:
                row = conn.execute(
                    f"SELECT * FROM ai_questions WHERE {where} AND cache_key=? "
                    "ORDER BY last_updated DESC, id DESC LIMIT 1",
                    args + [target_cache],
                ).fetchone()
                if row is not None:
                    data = self.row_to_dict(row)
                    data["match"] = "cache_key"
                    return data

            if target_loose:
                row = conn.execute(
                    f"SELECT * FROM ai_questions WHERE {where} AND loose_key=? "
                    "ORDER BY last_updated DESC, id DESC LIMIT 1",
                    args + [target_loose],
                ).fetchone()
                if row is not None:
                    data = self.row_to_dict(row)
                    data["match"] = "loose"
                    return data

            if len(target_loose) < FUZZY_MIN_LENGTH:
                return None

            window = max(20, int(len(target_loose) * 0.3))
            low, high = len(target_loose) - window, len(target_loose) + window
            candidates = conn.execute(
                f"SELECT id, loose_key FROM ai_questions WHERE {where} "
                "AND loose_key<>'' AND length(loose_key) BETWEEN ? AND ?",
                args + [low, high],
            ).fetchall()

            best_id = None
            best_ratio = 0.0
            for cand in candidates:
                cand_loose = cand["loose_key"] or ""
                threshold = best_ratio if best_ratio > FUZZY_RATIO else FUZZY_RATIO
                matcher = difflib.SequenceMatcher(None, target_loose, cand_loose)
                if matcher.real_quick_ratio() < threshold:
                    continue
                if matcher.quick_ratio() < threshold:
                    continue
                ratio = matcher.ratio()
                if ratio > best_ratio:
                    best_id = cand["id"]
                    best_ratio = ratio

            if best_id is None or best_ratio < FUZZY_RATIO:
                return None

            row = conn.execute(
                "SELECT * FROM ai_questions WHERE id=?", (best_id,)
            ).fetchone()
            if row is None:
                return None
            data = self.row_to_dict(row)
            data["match"] = "fuzzy"
            data["ratio"] = best_ratio
            return data

        return self._db.read(action)
