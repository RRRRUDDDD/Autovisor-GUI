# encoding=utf-8
"""知到作业题库记忆、跨卷查询与提交后回读判分/官方解析写库协作器."""
from __future__ import annotations

from modules.answer_store import option_hash
from modules.logger import Logger
from modules.zhidao.prompts import (
    _entry_answer,
    _entry_correctness,
    _plain,
    _split_user_answer,
    answer_info_by_question_id,
)
from modules.zhidao_homework_api import correct_option_ids, extract_exam_questions

_default_logger = Logger()


class HomeworkReviewCoordinator:
    """负责题库记忆/检索、lookHomework + getStuAnswerInfo 回读与官方解析写库."""

    def __init__(self, *, logger_getter=None):
        self._logger_getter = logger_getter or (lambda: _default_logger)

    @property
    def _log(self):
        return self._logger_getter()

    def remember_question(
        self,
        store,
        *,
        course: str,
        course_name: str,
        question: dict,
        exam_key: str,
    ) -> dict | None:
        eid = question.get("eid")
        question_id = question.get("question_id")
        if not eid and not question_id:
            return None
        remember_fn = getattr(store, "remember_zhidao_question", None)
        if callable(remember_fn):
            return remember_fn(
                course,
                exam_key,
                eid=eid,
                question_id=question_id,
                options=question.get("options") or [],
                question_type=str(question.get("type", 1)),
                content=_plain(question.get("content")),
                course_name=course_name,
            )
        if eid:
            store.save_options_by_eid(
                course,
                exam_key,
                eid,
                question.get("options") or [],
                question_type=str(question.get("type", 1)),
                content=_plain(question.get("content")),
                course_name=course_name,
            )
            row = store.get_by_eid(course, eid, exam_key)
            if row:
                return row
        if question_id:
            store.save_options_by_id(
                course,
                exam_key,
                question_id,
                question.get("options") or [],
                question_type=str(question.get("type", 1)),
                content=_plain(question.get("content")),
                course_name=course_name,
            )
            return store.get_by_id(course, question_id, exam_key)
        return None

    def find_row(
        self,
        store,
        *,
        course: str,
        question: dict,
        exam_key: str,
    ) -> dict | None:
        """eid -> 选项哈希 -> 题干, 同卷优先并支持同课程跨测验题库兜底."""
        eid = question.get("eid")
        hashed = option_hash(question.get("options") or [])
        content = _plain(question.get("content"))
        find_fn = getattr(store, "find_zhidao_row", None)
        if callable(find_fn):
            return find_fn(
                course,
                exam_key,
                eid=eid,
                hashed=hashed,
                content=content,
            )
        same_exam_row = None
        if eid:
            same_exam_row = store.get_by_eid(course, eid, exam_key)
        if same_exam_row is None and hashed:
            same_exam_row = store.find_by_hash(course, hashed, exam_key)
        if same_exam_row is None and content:
            same_exam_row = store.find_by_content(course, content, exam_key)

        if same_exam_row is not None and (
            same_exam_row.get("correct_options") or same_exam_row.get("ai_analysis")
        ):
            return same_exam_row

        cross_row = None
        if hashed:
            cand = store.find_by_hash(course, hashed, exam_id=None)
            if cand and (cand.get("correct_options") or cand.get("ai_analysis")):
                cross_row = cand
        if cross_row is None and content:
            cand = store.find_by_content(course, content, exam_id=None)
            if cand and (cand.get("correct_options") or cand.get("ai_analysis")):
                cross_row = cand

        if cross_row is None:
            return same_exam_row

        # 跨测验兜底仅借用 correct_options 与 ai_analysis，不把旧测验的 wrong_options / question_id 混入当前卷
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

    def look_homework(
        self, api, *, recruit_id, course_id, stu_exam_id, exam_id, school_id
    ) -> dict:
        try:
            return api.look_homework(
                recruit_id=recruit_id,
                student_exam_id=stu_exam_id,
                exam_id=exam_id,
                school_id=school_id,
                course_id=course_id,
            )
        except Exception as exc:
            self._log.debug(f"lookHomework 失败: {exc}")
            return {}

    def review(
        self,
        *,
        api,
        store,
        course: str,
        course_name: str,
        recruit_id,
        stu_exam_id,
        exam_key,
        school_id,
        questions,
        look_fn=None,
    ) -> dict:
        """回读已提交作业: 用数字 question_id 桥接 eid, 再查对错."""
        looked_payload = (
            look_fn(
                recruit_id=recruit_id,
                course_id=course,
                stu_exam_id=stu_exam_id,
                exam_id=exam_key,
                school_id=school_id,
            )
            if callable(look_fn)
            else self.look_homework(
                api,
                recruit_id=recruit_id,
                course_id=course,
                stu_exam_id=stu_exam_id,
                exam_id=exam_key,
                school_id=school_id,
            )
        )
        looked = extract_exam_questions(looked_payload)
        qid_by_eid: dict[str, str] = {}
        question_ids: list[str] = []
        for item in looked:
            question_id = item.get("question_id")
            if not question_id:
                continue
            store.save_options_by_id(
                course,
                exam_key,
                question_id,
                item.get("options") or [],
                question_type=str(item.get("type", 1)),
                content=_plain(item.get("content")),
                course_name=course_name,
            )
            row = store.get_by_id(course, question_id, exam_key)
            if row and row.get("eid"):
                qid_by_eid[str(row["eid"])] = question_id
            if question_id not in question_ids:
                question_ids.append(question_id)
        if not question_ids:
            for item in questions:
                question_id = item.get("question_id")
                if question_id and question_id not in question_ids:
                    question_ids.append(question_id)

        info_payload = {}
        if question_ids:
            try:
                info_payload = api.get_stu_answer_info(
                    recruit_id=recruit_id,
                    stu_exam_id=stu_exam_id,
                    exam_id=exam_key,
                    school_id=school_id,
                    course_id=course,
                    question_ids=question_ids,
                )
            except Exception as exc:
                self._log.debug(f"getStuAnswerInfo 失败: {exc}")
        return {
            "looked": looked,
            "info": answer_info_by_question_id(info_payload),
            "qid_by_eid": qid_by_eid,
        }

    def apply_review(
        self,
        *,
        store,
        course: str,
        questions: list[dict],
        review: dict,
        exam_key: str,
        has_analysis_api: bool,
        analysis_text_fn,
        find_row_fn,
        is_cancelled,
    ) -> None:
        looked = {item.get("question_id"): item for item in review.get("looked") or []}
        info = review.get("info") or {}
        qid_by_eid = review.get("qid_by_eid") or {}
        for question in questions:
            if is_cancelled():
                break
            eid = question.get("eid")
            question_id = (
                qid_by_eid.get(str(eid))
                or question.get("question_id")
                or ""
            )
            row = None
            if eid:
                row = store.get_by_eid(course, eid, exam_key)
            if not question_id and row:
                question_id = str(row.get("question_id") or "")
            if not question_id:
                bridged = find_row_fn(question, exam_key, course)
                if bridged:
                    question_id = str(bridged.get("question_id") or "")
                    row = bridged
            if not question_id:
                continue
            looked_item = looked.get(question_id)
            entry = info.get(question_id) or (info.get(eid) if eid else None)
            verdict = _entry_correctness(
                entry, "isRight", "isCorrect", "isCurrent", "correct"
            )
            if verdict is None and looked_item is not None:
                verdict = _entry_correctness(
                    looked_item.get("raw"),
                    "isRight",
                    "isCorrect",
                    "isCurrent",
                    "correct",
                )
            answer_text = _entry_answer(entry) or (
                _entry_answer(looked_item.get("raw")) if looked_item else ""
            )
            qtype = question.get("type", 1)
            looked_correct_options = (
                correct_option_ids(looked_item.get("raw") or {})
                if looked_item is not None
                else []
            )
            correct_options = list(looked_correct_options)
            if not correct_options and row:
                correct_options = row.get("correct_options") or []
            if verdict is True and not correct_options and answer_text:
                correct_options = _split_user_answer(answer_text, qtype)

            if verdict is True:
                store.mark_correct(
                    course,
                    exam_key,
                    question_id=question_id,
                    correct_options=correct_options,
                    auto_clear_wrong=True,
                )
                continue

            if verdict is None:
                # 未判分/接口缺失（如 isCurrent=="" 或 getStuAnswerInfo 失败）绝不误记错题，
                # 若 lookHomework 直接带回标准答案则仅补录标准答案。
                if looked_correct_options:
                    store.mark_correct(
                        course,
                        exam_key,
                        question_id=question_id,
                        correct_options=looked_correct_options,
                        auto_clear_wrong=False,
                    )
                continue

            wrong = _split_user_answer(answer_text, qtype)
            if wrong:
                store.record_wrong(
                    course,
                    exam_key,
                    question_id=question_id,
                    wrong_options=wrong,
                    preserve_order=(qtype == 3),
                )
            if not has_analysis_api:
                continue
            row = row or store.get_by_id(course, question_id, exam_key) or {}
            if row.get("ai_analysis"):
                continue
            text = analysis_text_fn(question_id)
            if text:
                store.mark_correct(
                    course,
                    exam_key,
                    question_id=question_id,
                    correct_options=row.get("correct_options") or [],
                    ai_analysis=text,
                    auto_clear_wrong=False,
                )
