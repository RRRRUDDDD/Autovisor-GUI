# -*- coding: utf-8 -*-
"""知到作业/考试题库仓储 (zhidao_questions 表)."""
from __future__ import annotations

import sqlite3
import time

from modules.storage.sqlite_db import (
    SqliteDatabase,
    _as_text,
    _json_dumps,
    _json_load,
    option_hash,
)

WRONG_COMBO_LIMIT = 20


class ZhidaoQuestionRepo:
    """管理 zhidao_questions 的双键桥接、错题组合与正确选项记录."""

    def __init__(self, db: SqliteDatabase):
        self._db = db

    @staticmethod
    def row_to_dict(row: sqlite3.Row) -> dict:
        data = dict(row)
        data["options"] = _json_load(data.get("options"), [])
        data["correct_options"] = _json_load(data.get("correct_options"), [])
        data["wrong_options"] = _json_load(data.get("wrong_options"), [])
        data["ai_analysis"] = data.get("ai_analysis") or ""
        return data

    @staticmethod
    def merge_rows(primary, secondary) -> dict:
        """合并两条知到题目记录：非空优先取 primary，错题组合去重合并并按上限截断。"""
        p = dict(primary) if primary is not None else {}
        s = dict(secondary) if secondary is not None else {}

        p_eid = _as_text(p.get("eid")) or None
        s_eid = _as_text(s.get("eid")) or None
        p_qid = _as_text(p.get("question_id")) or None
        s_qid = _as_text(s.get("question_id")) or None

        p_options = _json_load(p.get("options"), [])
        s_options = _json_load(s.get("options"), [])
        merged_options = p_options or s_options

        p_correct = _json_load(p.get("correct_options"), [])
        s_correct = _json_load(s.get("correct_options"), [])
        merged_correct = p_correct or s_correct

        s_wrong = _json_load(s.get("wrong_options"), [])
        p_wrong = _json_load(p.get("wrong_options"), [])
        merged_wrong: list = []
        for source in (
            s_wrong if isinstance(s_wrong, list) else [],
            p_wrong if isinstance(p_wrong, list) else [],
        ):
            for combo in source:
                if combo not in merged_wrong:
                    merged_wrong.append(combo)
        if len(merged_wrong) > WRONG_COMBO_LIMIT:
            merged_wrong = merged_wrong[-WRONG_COMBO_LIMIT:]

        merged_hashed = (
            _as_text(p.get("option_ids_hash"))
            or _as_text(s.get("option_ids_hash"))
            or option_hash(merged_options)
        )
        return {
            "eid": p_eid or s_eid,
            "question_id": p_qid or s_qid,
            "course_name": _as_text(p.get("course_name")) or _as_text(s.get("course_name")),
            "question_type": _as_text(p.get("question_type")) or _as_text(s.get("question_type")),
            "content": _as_text(p.get("content")) or _as_text(s.get("content")),
            "options": merged_options,
            "option_ids_hash": merged_hashed,
            "correct_options": merged_correct,
            "wrong_options": merged_wrong,
            "ai_analysis": _as_text(p.get("ai_analysis")) or _as_text(s.get("ai_analysis")),
        }

    # ---------------------------------------------------------------- queries
    def find_conn(
        self,
        conn: sqlite3.Connection,
        course_id: str,
        exam_id: str | None = None,
        *,
        eid: str | None = None,
        question_id: str | None = None,
    ) -> sqlite3.Row | None:
        sql = "SELECT * FROM zhidao_questions WHERE course_id=?"
        args: list = [str(course_id)]
        if exam_id is not None:
            sql += " AND exam_id=?"
            args.append(str(exam_id))
        if eid is not None:
            sql += " AND eid=?"
            args.append(str(eid))
        elif question_id is not None:
            sql += " AND question_id=?"
            args.append(str(question_id))
        else:
            return None
        sql += " ORDER BY id LIMIT 1"
        return conn.execute(sql, args).fetchone()

    def bridge_conn(
        self,
        conn: sqlite3.Connection,
        course_id: str,
        exam_id: str,
        *,
        question_id: str,
        hashed: str,
        content: str,
        exclude_id: int | None = None,
    ) -> sqlite3.Row | None:
        clauses = []
        args: list = [str(course_id), str(exam_id)]
        if hashed:
            clauses.append("option_ids_hash=?")
            args.append(hashed)
        if content:
            clauses.append("content=?")
            args.append(content)
        if not clauses:
            return None
        sql = (
            "SELECT * FROM zhidao_questions WHERE course_id=? AND exam_id=? "
            "AND question_id IS NULL AND eid IS NOT NULL AND ("
            + " OR ".join(clauses)
            + ")"
        )
        if exclude_id is not None:
            sql += " AND id<>?"
            args.append(exclude_id)
        sql += " ORDER BY id LIMIT 1"
        return conn.execute(sql, args).fetchone()

    def bridge_for_eid_conn(
        self,
        conn: sqlite3.Connection,
        course_id: str,
        exam_id: str,
        *,
        hashed: str,
        content: str,
    ) -> sqlite3.Row | None:
        if hashed:
            row = conn.execute(
                "SELECT * FROM zhidao_questions WHERE course_id=? AND exam_id=? "
                "AND eid IS NULL AND option_ids_hash=? ORDER BY id LIMIT 1",
                (str(course_id), str(exam_id), hashed),
            ).fetchone()
            if row is not None:
                return row
        if content:
            row = conn.execute(
                "SELECT * FROM zhidao_questions WHERE course_id=? AND exam_id=? "
                "AND eid IS NULL AND content=? "
                "AND (option_ids_hash='' OR ?='') ORDER BY id LIMIT 1",
                (str(course_id), str(exam_id), content, hashed),
            ).fetchone()
            if row is not None:
                return row
        if hashed:
            row = conn.execute(
                "SELECT * FROM zhidao_questions WHERE course_id=? AND exam_id=? "
                "AND option_ids_hash=? ORDER BY id LIMIT 1",
                (str(course_id), str(exam_id), hashed),
            ).fetchone()
            if row is not None:
                return row
        elif content:
            row = conn.execute(
                "SELECT * FROM zhidao_questions WHERE course_id=? AND exam_id=? "
                "AND option_ids_hash='' AND content=? ORDER BY id LIMIT 1",
                (str(course_id), str(exam_id), content),
            ).fetchone()
            if row is not None:
                return row
        return None

    def get_by_eid(self, course_id, eid, exam_id=None) -> dict | None:
        row = self._db.read(
            lambda conn: self.find_conn(conn, course_id, exam_id, eid=str(eid))
        )
        return None if row is None else self.row_to_dict(row)

    def get_by_id(self, course_id, question_id, exam_id=None) -> dict | None:
        row = self._db.read(
            lambda conn: self.find_conn(
                conn, course_id, exam_id, question_id=str(question_id)
            )
        )
        return None if row is None else self.row_to_dict(row)

    def _find_by_hash_conn(self, conn, course_id, hashed: str, exam_id=None):
        if not hashed:
            return None
        sql = "SELECT * FROM zhidao_questions WHERE course_id=? AND option_ids_hash=?"
        args: list = [str(course_id), hashed]
        if exam_id is not None:
            sql += " AND exam_id=?"
            args.append(str(exam_id))
        sql += " ORDER BY id LIMIT 1"
        return conn.execute(sql, args).fetchone()

    def _find_by_content_conn(self, conn, course_id, content: str, exam_id=None):
        if not content:
            return None
        sql = "SELECT * FROM zhidao_questions WHERE course_id=? AND content=?"
        args: list = [str(course_id), content]
        if exam_id is not None:
            sql += " AND exam_id=?"
            args.append(str(exam_id))
        sql += " ORDER BY id LIMIT 1"
        return conn.execute(sql, args).fetchone()

    def find_by_hash(self, course_id, hashed, exam_id=None) -> dict | None:
        if not hashed:
            return None
        row = self._db.read(
            lambda conn: self._find_by_hash_conn(conn, course_id, hashed, exam_id=exam_id)
        )
        return None if row is None else self.row_to_dict(row)

    def find_by_content(self, course_id, content, exam_id=None) -> dict | None:
        if not content:
            return None
        row = self._db.read(
            lambda conn: self._find_by_content_conn(
                conn, course_id, content, exam_id=exam_id
            )
        )
        return None if row is None else self.row_to_dict(row)

    def find_row_with_cross_fallback(
        self,
        course_id,
        exam_id,
        *,
        eid=None,
        hashed: str = "",
        content: str = "",
    ) -> dict | None:
        """单事务完成 eid -> 选项哈希 -> 题干（同卷优先 + 跨测验兜底）检索."""

        def action(conn):
            same_raw = None
            if eid:
                same_raw = self.find_conn(conn, course_id, exam_id, eid=str(eid))
            if same_raw is None and hashed:
                same_raw = self._find_by_hash_conn(conn, course_id, hashed, exam_id=exam_id)
            if same_raw is None and content:
                same_raw = self._find_by_content_conn(
                    conn, course_id, content, exam_id=exam_id
                )

            same_exam_row = None if same_raw is None else self.row_to_dict(same_raw)
            if same_exam_row is not None and (
                same_exam_row.get("correct_options") or same_exam_row.get("ai_analysis")
            ):
                return same_exam_row

            cross_row = None
            if hashed:
                cand_raw = self._find_by_hash_conn(conn, course_id, hashed, exam_id=None)
                if cand_raw is not None:
                    cand = self.row_to_dict(cand_raw)
                    if cand.get("correct_options") or cand.get("ai_analysis"):
                        cross_row = cand
            if cross_row is None and content:
                cand_raw = self._find_by_content_conn(
                    conn, course_id, content, exam_id=None
                )
                if cand_raw is not None:
                    cand = self.row_to_dict(cand_raw)
                    if cand.get("correct_options") or cand.get("ai_analysis"):
                        cross_row = cand

            if cross_row is None:
                return same_exam_row

            cross_hint = {
                "correct_options": list(cross_row.get("correct_options") or []),
                "ai_analysis": cross_row.get("ai_analysis") or "",
                "wrong_options": [],
            }
            if same_exam_row is None:
                return cross_hint
            merged = dict(same_exam_row)
            if not merged.get("correct_options") and cross_hint["correct_options"]:
                merged["correct_options"] = cross_hint["correct_options"]
            if not merged.get("ai_analysis") and cross_hint["ai_analysis"]:
                merged["ai_analysis"] = cross_hint["ai_analysis"]
            return merged

        return self._db.read(action)

    def list_questions(self, course_id, exam_id=None) -> list[dict]:
        def action(conn):
            sql = "SELECT * FROM zhidao_questions WHERE course_id=?"
            args: list = [str(course_id)]
            if exam_id is not None:
                sql += " AND exam_id=?"
                args.append(str(exam_id))
            sql += " ORDER BY id"
            return conn.execute(sql, args).fetchall()

        return [self.row_to_dict(row) for row in self._db.read(action)]

    # --------------------------------------------------------- write / bridge
    def _save_options_by_eid_conn(
        self,
        conn,
        course_id: str,
        exam_id: str,
        eid: str,
        options,
        *,
        question_type: str = "",
        content: str = "",
        course_name: str = "",
    ) -> int:
        hashed = option_hash(options)
        now = time.time()
        row = self.find_conn(conn, course_id, exam_id, eid=eid)
        if row is not None:
            conn.execute(
                "UPDATE zhidao_questions SET options=?, option_ids_hash=?, "
                "content=COALESCE(NULLIF(?, ''), content), "
                "question_type=COALESCE(NULLIF(?, ''), question_type), "
                "course_name=COALESCE(NULLIF(?, ''), course_name), "
                "last_updated=? WHERE id=?",
                (
                    _json_dumps(list(options or [])),
                    hashed,
                    _as_text(content),
                    _as_text(question_type),
                    _as_text(course_name),
                    now,
                    row["id"],
                ),
            )
            return int(row["id"])
        bridge = self.bridge_for_eid_conn(
            conn,
            course_id,
            exam_id,
            hashed=hashed,
            content=_as_text(content),
        )
        if bridge is not None:
            conn.execute(
                "UPDATE zhidao_questions SET eid=?, options=?, option_ids_hash=?, "
                "content=COALESCE(NULLIF(?, ''), content), "
                "question_type=COALESCE(NULLIF(?, ''), question_type), "
                "course_name=COALESCE(NULLIF(?, ''), course_name), "
                "last_updated=? WHERE id=?",
                (
                    eid,
                    _json_dumps(list(options or [])),
                    hashed,
                    _as_text(content),
                    _as_text(question_type),
                    _as_text(course_name),
                    now,
                    bridge["id"],
                ),
            )
            return int(bridge["id"])
        cursor = conn.execute(
            "INSERT INTO zhidao_questions(course_id, course_name, exam_id, eid, "
            "question_id, question_type, content, options, option_ids_hash, "
            "correct_options, wrong_options, ai_analysis, last_updated) "
            "VALUES(?, ?, ?, ?, NULL, ?, ?, ?, ?, '[]', '[]', '', ?)",
            (
                course_id,
                _as_text(course_name),
                exam_id,
                eid,
                _as_text(question_type),
                _as_text(content),
                _json_dumps(list(options or [])),
                hashed,
                now,
            ),
        )
        return int(cursor.lastrowid)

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
        course_id = str(course_id)
        exam_id = _as_text(exam_id)
        eid = _as_text(eid)
        return self._db.write(
            lambda conn: self._save_options_by_eid_conn(
                conn,
                course_id,
                exam_id,
                eid,
                options,
                question_type=question_type,
                content=content,
                course_name=course_name,
            )
        )

    def _save_options_by_id_conn(
        self,
        conn,
        course_id: str,
        exam_id: str,
        question_id: str,
        options,
        *,
        question_type: str = "",
        content: str = "",
        course_name: str = "",
    ) -> int:
        hashed = option_hash(options)
        now = time.time()
        row = self.find_conn(conn, course_id, exam_id, question_id=question_id)
        if row is not None:
            merged = self.merge_rows(row, None)
            if not merged["eid"]:
                bridge = self.bridge_conn(
                    conn,
                    course_id,
                    exam_id,
                    question_id=question_id,
                    hashed=hashed,
                    content=_as_text(content),
                    exclude_id=row["id"],
                )
                if bridge is not None:
                    merged = self.merge_rows(row, bridge)
                    conn.execute(
                        "DELETE FROM zhidao_questions WHERE id=?", (bridge["id"],)
                    )
            conn.execute(
                "UPDATE zhidao_questions SET eid=COALESCE(eid, ?), options=?, "
                "option_ids_hash=?, content=COALESCE(NULLIF(?, ''), ?), "
                "question_type=COALESCE(NULLIF(?, ''), ?), "
                "course_name=COALESCE(NULLIF(?, ''), ?), "
                "correct_options=?, wrong_options=?, ai_analysis=?, "
                "last_updated=? WHERE id=?",
                (
                    merged["eid"],
                    _json_dumps(list(options or []) or merged["options"]),
                    hashed or merged["option_ids_hash"],
                    _as_text(content),
                    merged["content"],
                    _as_text(question_type),
                    merged["question_type"],
                    _as_text(course_name),
                    merged["course_name"],
                    _json_dumps(merged["correct_options"]),
                    _json_dumps(merged["wrong_options"]),
                    merged["ai_analysis"],
                    now,
                    row["id"],
                ),
            )
            return int(row["id"])
        bridge = self.bridge_conn(
            conn,
            course_id,
            exam_id,
            question_id=question_id,
            hashed=hashed,
            content=_as_text(content),
        )
        if bridge is not None:
            conn.execute(
                "UPDATE zhidao_questions SET question_id=?, options=?, "
                "option_ids_hash=?, content=COALESCE(NULLIF(?, ''), content), "
                "question_type=COALESCE(NULLIF(?, ''), question_type), "
                "course_name=COALESCE(NULLIF(?, ''), course_name), "
                "last_updated=? WHERE id=?",
                (
                    question_id,
                    _json_dumps(list(options or [])),
                    hashed,
                    _as_text(content),
                    _as_text(question_type),
                    _as_text(course_name),
                    now,
                    bridge["id"],
                ),
            )
            return int(bridge["id"])
        cursor = conn.execute(
            "INSERT INTO zhidao_questions(course_id, course_name, exam_id, eid, "
            "question_id, question_type, content, options, option_ids_hash, "
            "correct_options, wrong_options, ai_analysis, last_updated) "
            "VALUES(?, ?, ?, NULL, ?, ?, ?, ?, ?, '[]', '[]', '', ?)",
            (
                course_id,
                _as_text(course_name),
                exam_id,
                question_id,
                _as_text(question_type),
                _as_text(content),
                _json_dumps(list(options or [])),
                hashed,
                now,
            ),
        )
        return int(cursor.lastrowid)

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
        course_id = str(course_id)
        exam_id = _as_text(exam_id)
        question_id = _as_text(question_id)
        return self._db.write(
            lambda conn: self._save_options_by_id_conn(
                conn,
                course_id,
                exam_id,
                question_id,
                options,
                question_type=question_type,
                content=content,
                course_name=course_name,
            )
        )

    def remember_question(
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
        """单事务写入题目选项并回读最新记录，替代先写后查两段事务."""
        course_str = str(course_id)
        exam_str = _as_text(exam_id)
        opts = options or []

        def action(conn):
            if eid:
                row_id = self._save_options_by_eid_conn(
                    conn,
                    course_str,
                    exam_str,
                    _as_text(eid),
                    opts,
                    question_type=question_type,
                    content=content,
                    course_name=course_name,
                )
                row = conn.execute(
                    "SELECT * FROM zhidao_questions WHERE id=?", (row_id,)
                ).fetchone()
                if row is not None:
                    return self.row_to_dict(row)
            if question_id:
                row_id = self._save_options_by_id_conn(
                    conn,
                    course_str,
                    exam_str,
                    _as_text(question_id),
                    opts,
                    question_type=question_type,
                    content=content,
                    course_name=course_name,
                )
                row = conn.execute(
                    "SELECT * FROM zhidao_questions WHERE id=?", (row_id,)
                ).fetchone()
                if row is not None:
                    return self.row_to_dict(row)
            return None

        return self._db.write(action)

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
        if preserve_order:
            combo = [
                _as_text(item).strip()
                for item in (wrong_options or [])
                if _as_text(item).strip()
            ]
        else:
            combo = sorted(
                {_as_text(item) for item in (wrong_options or []) if _as_text(item)}
            )
        if not combo:
            return 0

        def action(conn):
            row = self.find_conn(
                conn,
                course_id,
                exam_id,
                eid=None if eid is None else str(eid),
                question_id=None if question_id is None else str(question_id),
            )
            if row is None:
                return 0
            history = _json_load(row["wrong_options"], [])
            if not isinstance(history, list):
                history = []
            if preserve_order:
                normalized = [
                    [
                        _as_text(part).strip()
                        for part in item
                        if _as_text(part).strip()
                    ]
                    for item in history
                    if isinstance(item, list)
                ]
            else:
                normalized = [
                    sorted({_as_text(part) for part in item if _as_text(part)})
                    for item in history
                    if isinstance(item, list)
                ]
            normalized = [item for item in normalized if item]
            if combo not in normalized:
                normalized.append(combo)
                normalized = normalized[-WRONG_COMBO_LIMIT:]
            conn.execute(
                "UPDATE zhidao_questions SET wrong_options=?, last_updated=? WHERE id=?",
                (_json_dumps(normalized), time.time(), row["id"]),
            )
            return int(row["id"])

        return self._db.write(action)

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
        key_id = None if eid is None else str(eid)
        qid = None if question_id is None else str(question_id)

        def action(conn):
            row = self.find_conn(
                conn, course_id, exam_id, eid=key_id, question_id=qid
            )
            if row is None:
                return 0
            assignments = ["correct_options=?", "last_updated=?"]
            args: list = [
                _json_dumps(list(correct_options or [])),
                time.time(),
            ]
            if auto_clear_wrong:
                assignments.append("wrong_options='[]'")
                if ai_analysis is None:
                    assignments.append("ai_analysis=''")
            if ai_analysis is not None:
                assignments.append("ai_analysis=?")
                args.append(_as_text(ai_analysis))
            args.append(row["id"])
            conn.execute(
                "UPDATE zhidao_questions SET " + ", ".join(assignments) + " WHERE id=?",
                args,
            )
            return int(row["id"])

        return self._db.write(action)

    # ----------------------------------------------------------------- import
    def import_item(self, item: dict) -> bool:
        return self._db.write(lambda conn: self.import_item_conn(conn, item))

    def import_item_conn(self, conn: sqlite3.Connection, item: dict) -> bool:
        course_id = _as_text(item.get("course_id"))
        exam_id = _as_text(item.get("exam_id"))
        eid = item.get("eid")
        question_id = item.get("question_id")
        if not course_id or (eid is None and question_id is None):
            return False
        options = _json_load(item.get("options"), [])
        correct_options = _json_load(item.get("correct_options"), [])
        raw_wrong = _json_load(item.get("wrong_options"), [])
        wrong_options: list = []
        if isinstance(raw_wrong, list):
            for combo in raw_wrong:
                if combo not in wrong_options:
                    wrong_options.append(combo)
            if len(wrong_options) > WRONG_COMBO_LIMIT:
                wrong_options = wrong_options[-WRONG_COMBO_LIMIT:]
        ai_analysis = _as_text(item.get("ai_analysis"))
        hashed = item.get("option_ids_hash") or option_hash(options)
        content = _as_text(item.get("content"))
        now = time.time()

        eid_row = None
        qid_row = None
        if eid is not None:
            eid_row = self.find_conn(conn, course_id, exam_id, eid=str(eid))
        if question_id is not None:
            qid_row = self.find_conn(
                conn, course_id, exam_id, question_id=str(question_id)
            )
        row = eid_row or qid_row
        dropped = None
        if (
            eid_row is not None
            and qid_row is not None
            and eid_row["id"] != qid_row["id"]
        ):
            keep, dropped = (
                (eid_row, qid_row) if eid_row["id"] < qid_row["id"] else (qid_row, eid_row)
            )
            conn.execute("DELETE FROM zhidao_questions WHERE id=?", (dropped["id"],))
            row = conn.execute(
                "SELECT * FROM zhidao_questions WHERE id=?", (keep["id"],)
            ).fetchone()
        if row is None and hashed:
            sql = (
                "SELECT * FROM zhidao_questions WHERE course_id=? AND exam_id=? "
                "AND option_ids_hash=? ORDER BY id LIMIT 1"
            )
            row = conn.execute(sql, (course_id, exam_id, hashed)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO zhidao_questions(course_id, course_name, exam_id, eid, "
                "question_id, question_type, content, options, option_ids_hash, "
                "correct_options, wrong_options, ai_analysis, last_updated) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    course_id,
                    _as_text(item.get("course_name")),
                    exam_id,
                    None if eid is None else str(eid),
                    None if question_id is None else str(question_id),
                    _as_text(item.get("question_type")),
                    content,
                    _json_dumps(options),
                    hashed,
                    _json_dumps(correct_options),
                    _json_dumps(wrong_options),
                    ai_analysis,
                    now,
                ),
            )
            return True

        existing_merged = self.merge_rows(row, dropped)
        incoming = {
            "eid": None if eid is None else str(eid),
            "question_id": None if question_id is None else str(question_id),
            "course_name": _as_text(item.get("course_name")),
            "question_type": _as_text(item.get("question_type")),
            "content": content,
            "options": options,
            "option_ids_hash": hashed,
            "correct_options": correct_options,
            "wrong_options": wrong_options,
            "ai_analysis": ai_analysis,
        }
        merged = self.merge_rows(incoming, existing_merged)
        conn.execute(
            "UPDATE zhidao_questions SET eid=COALESCE(eid, ?), "
            "question_id=COALESCE(question_id, ?), "
            "course_name=?, question_type=?, content=?, options=?, "
            "option_ids_hash=?, correct_options=?, wrong_options=?, "
            "ai_analysis=?, last_updated=? WHERE id=?",
            (
                merged["eid"],
                merged["question_id"],
                merged["course_name"],
                merged["question_type"],
                merged["content"],
                _json_dumps(merged["options"]),
                merged["option_ids_hash"],
                _json_dumps(merged["correct_options"]),
                _json_dumps(merged["wrong_options"]),
                merged["ai_analysis"],
                now,
                row["id"],
            ),
        )
        return True
