# -*- coding: utf-8 -*-
"""旧 JSON 题库迁移与快照清理组件."""
from __future__ import annotations

import json
from pathlib import Path

from modules.logger import Logger
from modules.storage.ai_repo import AiQuestionRepo
from modules.storage.sqlite_db import (
    SqliteDatabase,
    _as_text,
    _flatten_answer,
    _split_legacy_key,
)
from modules.text_utils import cache_key, loose_key

logger = Logger()


class LegacyJsonMigrator:
    """将旧版 exam_answers / mastery_answers.json 迁移至 SQLite 并按需清理快照."""

    def __init__(self, db: SqliteDatabase, ai_repo: AiQuestionRepo, data_root: Path):
        self._db = db
        self._ai = ai_repo
        self.data_root = Path(data_root)

    def migrate_legacy_json(self, data_root=None, *, force: bool = False) -> int:
        root = Path(data_root) if data_root is not None else self.data_root
        if not force and self._db.get_meta("legacy_json_migrated") == "1":
            return 0
        count = 0
        exam_root = root / "exam_answers"
        if exam_root.is_dir():
            for course_dir in sorted(exam_root.iterdir()):
                if course_dir.is_dir():
                    count += self.migrate_course_dir(course_dir.name, course_dir)
        mastery_path = root / "mastery_answers.json"
        if mastery_path.is_file() and (
            force or self._db.get_meta("legacy_mastery_migrated") != "1"
        ):
            count += self.migrate_mastery(mastery_path)
            self._db.set_meta("legacy_mastery_migrated", "1")
        self._db.set_meta("legacy_json_migrated", "1")
        return count

    def migrate_course_json_dir(
        self, course_id, directory, *, force: bool = False
    ) -> int:
        directory = Path(directory)
        marker = f"legacy_course_migrated:{course_id}"
        if not force and self._db.get_meta(marker) == "1":
            return 0
        count = self.migrate_course_dir(course_id, directory) if directory.is_dir() else 0
        self._db.set_meta(marker, "1")
        return count

    def migrate_mastery_file(
        self, mastery_path: str | Path, *, force: bool = False
    ) -> int:
        path = Path(mastery_path)
        if not path.is_file():
            return 0
        marker = f"legacy_mastery_file:{path.resolve()}"
        if not force and self._db.get_meta(marker) == "1":
            return 0
        count = self.migrate_mastery(path)
        self._db.set_meta(marker, "1")
        return count

    def migrate_course_dir(self, course_id, directory: Path) -> int:
        batch: list[tuple] = []
        for file in sorted(directory.glob("*.json")):
            try:
                payload = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            exam_id = "" if file.name == "data.json" else file.stem
            for raw_key, record in payload.items():
                if not isinstance(record, dict):
                    continue
                question_id, version = _split_legacy_key(str(raw_key))
                batch.append((exam_id, question_id, version, record))
        if not batch:
            return 0

        def action(conn):
            for exam_id, question_id, version, record in batch:
                self._ai.upsert_conn(
                    conn,
                    course_id,
                    exam_id,
                    question_id,
                    record.get("version", version),
                    question_plain=record.get("question", ""),
                    question_raw=record.get("question", ""),
                    answer=_as_text(record.get("answer")),
                    answer_content=_as_text(record.get("answer_content")),
                    question_dict=record.get("questionDict") or {},
                )
            return len(batch)

        return self._db.write(action)

    def migrate_mastery(self, path: Path) -> int:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        if not isinstance(payload, dict):
            return 0
        items = [
            (key, record)
            for key, record in payload.items()
            if isinstance(record, dict)
        ]
        if not items:
            return 0

        def action(conn):
            for key, record in items:
                self._ai.upsert_conn(
                    conn,
                    "",
                    "",
                    cache_key(key) or loose_key(key) or str(key),
                    1,
                    question_plain=str(key),
                    question_raw=str(key),
                    answer=_flatten_answer(record),
                    answer_content="",
                    question_dict=record,
                )
            return len(items)

        return self._db.write(action)

    @staticmethod
    def _unlink_file(path: Path) -> bool:
        try:
            path.unlink()
            return True
        except OSError as exc:
            logger.debug(f"清理 JSON 快照失败({path}): {exc}")
            return False

    @staticmethod
    def _rmdir_if_empty(path: Path) -> None:
        try:
            path.rmdir()
        except OSError as exc:
            logger.debug(f"清理空快照目录跳过({path}): {exc}")

    def clear_json_snapshots(self, course_id=None) -> int:
        """清理与 SQLite 并存的 JSON 题库快照, 避免清理后仍命中旧文件."""
        removed = 0
        exam_root = self.data_root / "exam_answers"
        if course_id is None:
            if exam_root.is_dir():
                for path in sorted(exam_root.rglob("*.json")):
                    if path.is_file() and self._unlink_file(path):
                        removed += 1
                for child in sorted(exam_root.iterdir(), reverse=True):
                    if child.is_dir():
                        self._rmdir_if_empty(child)
            mastery_path = self.data_root / "mastery_answers.json"
            if mastery_path.is_file() and self._unlink_file(mastery_path):
                removed += 1
            return removed

        cid = str(course_id)
        if not cid:
            mastery_path = self.data_root / "mastery_answers.json"
            if mastery_path.is_file() and self._unlink_file(mastery_path):
                removed += 1
            return removed

        if exam_root.is_dir():
            try:
                base = exam_root.resolve()
                target = (exam_root / cid).resolve()
                target.relative_to(base)
            except (OSError, ValueError):
                return removed
            if target != base and target.is_dir():
                for path in sorted(target.glob("*.json")):
                    if path.is_file() and self._unlink_file(path):
                        removed += 1
                self._rmdir_if_empty(target)
        return removed
