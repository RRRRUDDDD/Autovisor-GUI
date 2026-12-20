# encoding=utf-8
"""知到正式考试 API worker: 发现进行中考试 -> 锁检查 -> doExam -> 逐题保存 -> 按需交卷."""
from __future__ import annotations

import random

from modules.logger import Logger
from modules.zhidao_exam_api import (
    extract_final_exams,
    extract_school_id,
    is_exam_started,
    lock_state,
    submit_succeeded,
)
from modules.zhidao_homework_api import (
    check_time_window,
    extract_exam_questions,
    format_student_answer,
)
from modules.zhidao_homework_worker import (
    _CAPTCHA_HINTS,
    ZhidaoHomeworkWorker,
    question_has_image,
)
from modules.zhs_api import CaptchaRequiredError

logger = Logger()

__all__ = ["ZhidaoExamWorker"]


class ZhidaoExamWorker(ZhidaoHomeworkWorker):
    """正式考试没有查错/重做闭环, 复用作业的答案生成与题库逻辑."""

    question_bank_scope = "zhidao_exam"

    def __init__(self, *args, allow_locked_exam: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.allow_locked_exam = bool(allow_locked_exam)

    def _save_answer(
        self,
        *,
        question: dict,
        values: list,
        recruit_id,
        course_id,
        homework_id,
        stu_exam_id,
        exam_id,
        school_id="",
    ) -> None:
        answer = format_student_answer(question.get("type", 1), values)

        def _do_save():
            response = self.api.save_student_answer(
                recruit_id=recruit_id,
                course_id=course_id,
                exam_id=exam_id,
                student_exam_id=stu_exam_id,
                school_id=school_id,
                eid=question["eid"],
                question_type=question.get("type", 1),
                answer=answer,
            )
            rt = response.get("rt") if isinstance(response, dict) else None
            statu = (
                str((rt or {}).get("statu", "")).strip()
                if isinstance(rt, dict)
                else ""
            )
            message = str(
                (response or {}).get("message") or (response or {}).get("msg") or ""
            )
            if statu == "-10":
                raise CaptchaRequiredError(
                    f"考试保存答案触发人机验证: {message or 'statu=-10'}"
                )
            if any(hint in message.lower() for hint in _CAPTCHA_HINTS):
                raise CaptchaRequiredError(f"考试保存答案触发人机验证: {message}")
            return response, statu, message

        response, statu, message = self._call_with_http_captcha(
            _do_save,
            recruit_id=recruit_id,
            exam_id=exam_id,
        )
        if statu == "-20":
            raise RuntimeError(
                f"考试作答已被禁用(statu=-20), 请手动检查考试状态: {message}"
            )
        if statu != "1":
            raise RuntimeError(
                f"考试保存答案失败(需要 rt.statu=1): statu={statu or '缺失'}, "
                f"eid={question.get('eid')}, message={message or str(response)[:160]}"
            )

    # ------------------------------------------------------------------ run
    def _load_answered_eids(
        self,
        *,
        recruit_id,
        exam_id,
        student_exam_id,
        school_id,
        course_id,
        questions: list[dict],
    ) -> set[str]:
        getter = getattr(self.api, "get_stu_answer_info", None)
        if not callable(getter):
            return set()
        eids = [str(q.get("eid") or "") for q in questions if q.get("eid")]
        if not eids:
            return set()
        try:
            payload = getter(
                recruit_id=recruit_id,
                exam_id=exam_id,
                student_exam_id=student_exam_id,
                school_id=school_id,
                course_id=course_id,
                question_ids=eids,
            )
        except Exception as exc:
            logger.warn(f"读取已保存考试答案失败, 将重新作答全部题目: {exc}")
            return set()
        rt = payload.get("rt") if isinstance(payload, dict) else None
        if not isinstance(rt, dict):
            logger.warn(
                "已保存答案接口返回结构异常(缺少 rt 映射), 将重新作答全部题目."
            )
            return set()
        answered: set[str] = set()
        for eid in eids:
            entry = rt.get(eid)
            if isinstance(entry, dict) and str(entry.get("answer") or "").strip():
                answered.add(eid)
        return answered
    def scan(self, flag: int = 1, *, recruit_id="", course_id="") -> list[dict]:
        return extract_final_exams(
            self.api.get_student_final_exam(
                course_id=str(course_id or self.course_id or ""),
                recruit_id=str(recruit_id or self._recruit_id or ""),
                flag=flag,
            )
        )

    def run_pending(
        self, *, recruit_id="", course_id="", school_id="", now=None
    ) -> list[dict]:
        """扫描未完成考试并逐场接管, 返回每场统计."""
        effective_recruit = str(recruit_id or self._recruit_id or "")
        if effective_recruit and not self._recruit_id:
            self._recruit_id = effective_recruit
        results = []
        for exam in self.scan(
            flag=1, recruit_id=effective_recruit, course_id=course_id
        ):
            if self._is_cancelled():
                logger.warn("知到正式考试收到取消信号, 停止剩余考试.")
                break
            exam_id = exam.get("examId", "")
            stu_exam_id = exam.get("studentExamId", "")
            exam_name = exam.get("examName", "")
            item_recruit = exam.get("recruitId") or effective_recruit
            item_course = exam.get("courseId") or course_id or self.course_id
            item_school = exam.get("schoolId") or school_id or self.school_id
            raw = exam.get("raw") if isinstance(exam.get("raw"), dict) else {}
            start_text = str(exam.get("startTime") or raw.get("startTime") or "")
            in_window, window_reason = check_time_window(
                start_text or None,
                exam.get("endDate") or raw.get("endDate"),
                now=now,
            )
            if not in_window:
                if window_reason == "not_started":
                    logger.info(f"考试「{exam_name or exam_id}」尚未到开放时间, 跳过.")
                else:
                    logger.info(f"考试「{exam_name or exam_id}」已截止, 跳过.")
                results.append(
                    {
                        "exam_id": exam_id,
                        "exam_name": exam_name,
                        "student_exam_id": stu_exam_id,
                        "recruit_id": item_recruit,
                        "course_id": item_course,
                        "school_id": str(item_school or ""),
                        "skipped": True,
                        "reason": window_reason,
                        "answered": 0,
                        "submitted": False,
                    }
                )
                continue
            if not is_exam_started(exam):
                logger.warn(
                    f"考试「{exam_name or exam_id}」尚未开始, "
                    "请手动进入考试后再运行."
                )
                results.append(
                    {
                        "exam_id": exam_id,
                        "exam_name": exam_name,
                        "student_exam_id": stu_exam_id,
                        "recruit_id": item_recruit,
                        "course_id": item_course,
                        "school_id": str(item_school or ""),
                        "skipped": True,
                        "reason": "not_started",
                        "answered": 0,
                        "submitted": False,
                    }
                )
                continue
            stats = self.run(
                recruit_id=item_recruit,
                course_id=item_course,
                exam_id=exam_id,
                student_exam_id=stu_exam_id,
                school_id=str(item_school or ""),
                exam_name=exam_name,
            )
            stats["exam_id"] = exam_id
            stats["exam_name"] = exam_name
            stats["student_exam_id"] = stu_exam_id
            stats["recruit_id"] = item_recruit
            stats["course_id"] = item_course
            stats["school_id"] = str(item_school or "")
            results.append(stats)
        return results

    def run(
        self,
        *,
        recruit_id,
        course_id,
        exam_id,
        student_exam_id,
        school_id="",
        exam_name="",
    ) -> dict:
        try:
            return self._run(
                recruit_id=recruit_id,
                course_id=course_id,
                exam_id=exam_id,
                student_exam_id=student_exam_id,
                school_id=school_id,
                exam_name=exam_name,
            )
        finally:
            self._log_bank_stats()

    def _run(
        self,
        *,
        recruit_id,
        course_id,
        exam_id,
        student_exam_id,
        school_id="",
        exam_name="",
    ) -> dict:
        stats = {
            "answered": 0,
            "submitted": False,
            "skipped": False,
            "needs_vision": False,
            "lock_state": None,
            "auto_submit": bool(self.auto_submit),
        }
        if self._is_cancelled():
            logger.warn("知到正式考试收到取消信号, 未开始作答.")
            return stats
        lock_payload = self.api.get_save_answer_lock_result(
            exam_id=exam_id,
            recruit_id=recruit_id,
        )
        state = lock_state(lock_payload)
        stats["lock_state"] = state
        if state == 1 and not self.allow_locked_exam:
            stats["skipped"] = True
            logger.warn(
                f"考试「{exam_name or exam_id}」已被锁定(可能在另一端作答或已交卷), 跳过."
            )
            return stats
        if state == 1:
            logger.info(
                f"考试「{exam_name or exam_id}」处于进行中状态, 继续接管作答."
            )

        if not school_id:
            try:
                school_id = extract_school_id(self.api.get_login_school_info())
            except Exception as exc:
                logger.debug(f"getLoginSchoolInfo 失败, 以空 schoolId 继续: {exc}")
                school_id = ""

        if self._is_cancelled():
            logger.warn("知到正式考试收到取消信号, 取消获取试卷.")
            return stats
        payload = self._call_with_http_captcha(
            lambda: self.api.do_exam(
                recruit_id=recruit_id,
                exam_id=exam_id,
                student_exam_id=student_exam_id,
                school_id=school_id,
                course_id=course_id,
            ),
            recruit_id=recruit_id,
            exam_id=exam_id,
        )
        all_questions = extract_exam_questions(payload)
        if not all_questions:
            logger.warn(f"考试「{exam_name or exam_id}」未获取到题目, 跳过.")
            return stats

        existing_eids = self._load_answered_eids(
            recruit_id=recruit_id,
            exam_id=exam_id,
            student_exam_id=student_exam_id,
            school_id=school_id,
            course_id=course_id,
            questions=all_questions,
        )
        answered_groups: set[str] = set()
        pending_questions: list[dict] = []
        for question in all_questions:
            group_eid = str(question.get("group_eid") or question.get("eid") or "")
            if str(question.get("eid") or "") in existing_eids:
                stats["answered"] += 1
                stats["resumed_answered"] = int(stats.get("resumed_answered", 0) or 0) + 1
                if group_eid:
                    answered_groups.add(group_eid)
            else:
                pending_questions.append(question)
        if stats.get("resumed_answered"):
            logger.info(
                f"检测到已保存答案 {stats['resumed_answered']} 题, "
                f"本次继续作答剩余 {len(pending_questions)} 题."
            )

        text_questions = [q for q in pending_questions if not question_has_image(q)]
        image_questions = [q for q in pending_questions if question_has_image(q)]
        if image_questions:
            stats["needs_vision"] = True
            stats["image_questions"] = len(image_questions)
            logger.warn(
                f"考试含 {stats['image_questions']} 道图片题, 先接口保存其余 "
                f"{len(text_questions)} 道纯文本题, 图片题需人工核对处理."
            )
        questions = text_questions
        if not questions and stats["needs_vision"]:
            stats["groups_answered"] = len(answered_groups)
            return stats

        exam_key = str(exam_id)
        for question in questions:
            if self._is_cancelled():
                logger.warn("知到正式考试收到取消信号, 提前退出答题循环.")
                return stats
            existing = self._find_row(question, exam_key, course_id=course_id)
            remembered = self._remember_question(question, exam_key, course_id=course_id)
            row = self._merge_row(remembered, existing)
            values, source = self._answer_question(question, row)
            if self._is_cancelled() or source in ("取消", "cancel"):
                logger.warn("知到正式考试收到取消信号, 提前退出答题循环.")
                return stats
            if not values:
                raise RuntimeError(
                    f"题目 {question.get('eid')} 未生成有效答案(来源: {source}), 停止继续作答"
                )
            if source in ("题库", "外部题库", "随机", "排除法"):
                if self._wait_sleep(random.uniform(1.5, 3.0)):
                    logger.warn("知到正式考试收到取消信号, 提前退出答题循环.")
                    return stats
            self._save_answer(
                question=question,
                values=values,
                recruit_id=recruit_id,
                course_id=course_id,
                homework_id=exam_id,
                stu_exam_id=student_exam_id,
                exam_id=exam_id,
                school_id=school_id,
            )
            stats["answered"] += 1
            group_eid = str(question.get("group_eid") or question.get("eid") or "")
            if group_eid:
                answered_groups.add(group_eid)
            logger.info(
                f"考试作答 {question['eid']}({source}): {question.get('content', '')[:40]}"
            )
        stats["groups_answered"] = len(answered_groups)

        if self._is_cancelled():
            logger.warn("知到正式考试收到取消信号, 放弃自动交卷.")
            return stats
        if not self.auto_submit:
            logger.info("考试答案已保存, 请手动交卷 (data/llm.json 中 auto_submit=true 可自动交卷).")
            return stats
        if stats["needs_vision"]:
            logger.info("存在图片题, 本次不自动交卷; 请手动完成图片题后再交卷.")
            return stats

        try:
            result = self.api.submit(
                recruit_id=recruit_id,
                course_id=course_id,
                exam_id=exam_id,
                student_exam_id=student_exam_id,
                achieve_count=int(stats.get("groups_answered") or stats["answered"]),
            )
        except CaptchaRequiredError as exc:
            exc.retryable = False
            logger.warn(
                "正式考试交卷阶段触发人机验证, 为防重复交卷不自动重试, 请手动核对交卷状态."
            )
            raise
        stats["submitted"] = submit_succeeded(result)
        if stats["submitted"]:
            logger.info(
                f"正式考试已交卷: 作答 {stats['answered']} 题 "
                f"({stats.get('groups_answered', stats['answered'])} 组)."
            )
        else:
            logger.warn("考试交卷接口未返回 statu=1, 请手动确认是否已交卷.")
        return stats