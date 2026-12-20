# encoding=utf-8
"""知到作业 API 答题 worker: 答题 -> 提交 -> 查错 -> 官方解析 -> 重做达标."""
from __future__ import annotations

import random
import threading
import time

from modules import llm
from modules.answer_parser import parse_homework_answer
from modules.answer_service import LlmCircuitBreaker, QuestionBankHelper
from modules.answer_store import AiQuestionStore
from modules.logger import Logger
from modules.captcha.yidun_http import DEFAULT_ZHIDAO_REFERER, CaptchaTrigger
from modules.zhidao.answering import HomeworkAnswerStrategy
from modules.zhidao.http_captcha import HttpCaptchaHelper
from modules.zhidao.prompts import (
    _CAPTCHA_HINTS,
    _LETTERS,
    _RESET_HINTS,
    AUTO_MAX_ROUNDS,
    ROLLBACK_RETRIES,
    _entry_answer,
    _entry_correctness,
    _entry_flag,
    _plain,
    _source_dict,
    _split_user_answer,
    _wrong_combos,
    answer_info_by_question_id,
    build_homework_prompt,
    merge_question_rows,
    payload_is_marking,
    payload_max_redo,
    payload_needs_reset,
    payload_total_score,
    question_has_image,
    should_redo_submitted,
)
from modules.zhidao.review import HomeworkReviewCoordinator
from modules.zhidao_homework_api import (
    check_time_window,
    extract_exam_questions,
    extract_homework_list,
    extract_score,
    format_student_answer,
)
from modules.zhs_api import CaptchaRequiredError, ZhsApiError

logger = Logger()

__all__ = [
    "AUTO_MAX_ROUNDS",
    "ROLLBACK_RETRIES",
    "ZhidaoHomeworkWorker",
    "answer_info_by_question_id",
    "build_homework_prompt",
    "parse_homework_answer",
    "payload_is_marking",
    "payload_max_redo",
    "payload_needs_reset",
    "payload_total_score",
    "question_has_image",
    "should_redo_submitted",
]


class ZhidaoHomeworkWorker:
    """知到作业答题 worker, 可注入 answerer 与 AI 解析源便于离线测试."""

    question_bank_scope = "zhidao_homework"

    def __init__(
        self,
        api,
        *,
        course_id,
        course_name="",
        recruit_id="",
        school_id="",
        store=None,
        answerer=None,
        analysis_api=None,
        auto_submit=False,
        target_score=60.0,
        max_rounds=3,
        sleep=time.sleep,
        question_bank=None,
        cancel_event: threading.Event | None = None,
        captcha_solver=None,
        fp_provider=None,
        enable_http_captcha: bool = True,
    ):
        self.api = api
        self.course_id = str(course_id)
        self.course_name = str(course_name or "")
        self.school_id = str(school_id or "")
        self.store = store or AiQuestionStore()
        self.answerer = answerer
        self.analysis_api = analysis_api
        self.auto_submit = bool(auto_submit)
        self.target_score = float(target_score or 0)
        # 0 表示按服务端 maxRedo / 保底 AUTO_MAX_ROUNDS 轮
        self.max_rounds = int(max_rounds or 0)
        self.sleep = sleep
        api_client = getattr(api, "client", None)
        bank_proxy = getattr(api_client, "proxy", "") if api_client is not None else ""
        self._bank_helper = QuestionBankHelper(
            question_bank, proxy=bank_proxy, scope=self.question_bank_scope
        )
        self.cancel_event = cancel_event
        self._ai_user_id = None
        self._recruit_id = str(recruit_id or "")
        self._llm_breaker = LlmCircuitBreaker()
        api_session = getattr(api_client, "session", None) if api_client is not None else None
        api_headers = getattr(api_session, "headers", None) if api_session is not None else None
        http_user_agent = (
            str(api_headers.get("User-Agent") or "").strip()
            if hasattr(api_headers, "get")
            else ""
        )
        self._http_captcha = HttpCaptchaHelper(
            captcha_solver=captcha_solver,
            fp_provider=fp_provider,
            enable_http_captcha=enable_http_captcha,
            http_proxy=str(bank_proxy or "").strip(),
            http_user_agent=http_user_agent,
            logger_getter=lambda: logger,
        )
        self._answer_strategy = HomeworkAnswerStrategy()
        self._review_coordinator = HomeworkReviewCoordinator(
            logger_getter=lambda: logger
        )

    # ------------------------------------------------------------ properties
    @property
    def question_bank(self):
        return self._bank_helper.client

    @question_bank.setter
    def question_bank(self, value) -> None:
        self._bank_helper.client = value

    @property
    def _question_bank_ready(self) -> bool:
        return self._bank_helper.ready

    @_question_bank_ready.setter
    def _question_bank_ready(self, value: bool) -> None:
        self._bank_helper.ready = bool(value)

    @property
    def _owns_question_bank(self) -> bool:
        return self._bank_helper.owns_client

    @_owns_question_bank.setter
    def _owns_question_bank(self, value: bool) -> None:
        self._bank_helper.owns_client = bool(value)

    @property
    def _llm_disabled(self) -> bool:
        return self._llm_breaker.disabled

    @_llm_disabled.setter
    def _llm_disabled(self, value: bool) -> None:
        self._llm_breaker.disabled = bool(value)

    @property
    def _llm_warned(self) -> bool:
        return self._llm_breaker.warned

    @_llm_warned.setter
    def _llm_warned(self, value: bool) -> None:
        self._llm_breaker.warned = bool(value)

    @property
    def _captcha_solver(self):
        return self._http_captcha.captcha_solver

    @_captcha_solver.setter
    def _captcha_solver(self, value) -> None:
        self._http_captcha.captcha_solver = value

    @property
    def _fp_provider(self):
        return self._http_captcha.fp_provider

    @_fp_provider.setter
    def _fp_provider(self, value) -> None:
        self._http_captcha.fp_provider = value

    @property
    def _enable_http_captcha(self) -> bool:
        return self._http_captcha.enable_http_captcha

    @_enable_http_captcha.setter
    def _enable_http_captcha(self, value: bool) -> None:
        self._http_captcha.enable_http_captcha = bool(value)

    @property
    def _http_proxy(self) -> str:
        return self._http_captcha.http_proxy

    @_http_proxy.setter
    def _http_proxy(self, value: str) -> None:
        self._http_captcha.http_proxy = str(value or "").strip()

    @property
    def _http_user_agent(self) -> str:
        return self._http_captcha.http_user_agent

    @_http_user_agent.setter
    def _http_user_agent(self, value: str) -> None:
        self._http_captcha.http_user_agent = str(value or "").strip()

    # ------------------------------------------------------------- lifecycle
    def close(self) -> None:
        self._bank_helper.close()

    def __enter__(self) -> ZhidaoHomeworkWorker:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _is_cancelled(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def _wait_sleep(self, seconds: float) -> bool:
        if self.cancel_event is not None and self.sleep is time.sleep:
            return self.cancel_event.wait(seconds)
        self.sleep(seconds)
        return self._is_cancelled()

    # ------------------------------------------------------------ http captcha
    @staticmethod
    def _is_minus_12_captcha(exc: CaptchaRequiredError) -> bool:
        return HttpCaptchaHelper.is_minus_12_captcha(exc)

    def _resolve_http_fp(self) -> str | None:
        return self._http_captcha.resolve_http_fp()

    def _invoke_captcha_solver(self, trigger: CaptchaTrigger, fp_value: str):
        return self._http_captcha.invoke_solver(trigger, fp_value)

    def _try_http_captcha_unlock(
        self,
        *,
        recruit_id,
        exam_id,
        referer: str = DEFAULT_ZHIDAO_REFERER,
    ) -> bool:
        return self._http_captcha.try_unlock(
            self.api,
            recruit_id=recruit_id,
            exam_id=exam_id,
            referer=referer,
            is_cancelled=self._is_cancelled,
        )

    def _call_with_http_captcha(
        self,
        call_fn,
        *,
        recruit_id,
        exam_id,
        referer: str = DEFAULT_ZHIDAO_REFERER,
    ):
        return self._http_captcha.call_with_captcha(
            call_fn,
            api=self.api,
            recruit_id=recruit_id,
            exam_id=exam_id,
            referer=referer,
            is_cancelled=self._is_cancelled,
            try_unlock_fn=self._try_http_captcha_unlock,
        )

    # ------------------------------------------------------------- answering
    def _get_question_bank(self):
        return self._bank_helper.get()

    def _bank_result(self, question: dict):
        title = _plain(question.get("content"))
        options = [_plain(option.get("content")) for option in question.get("options") or []]
        return self._bank_helper.query_result(title, options, question.get("type", 1))

    def _bank_reference(self, question: dict) -> str:
        result = self._bank_result(question)
        return result.answer if result is not None else ""

    def _log_bank_stats(self) -> None:
        self._bank_helper.log_stats()

    def _ask(self, prompt: str) -> str:
        if self.answerer is not None:
            return self.answerer(prompt)
        if not llm.enabled():
            raise ValueError("未配置可用的大模型接口")
        return llm.chat_sync(prompt, json_mode=False, stream=True)

    def _disable_llm(self, exc) -> None:
        self._llm_breaker.trip(
            exc,
            warn_message=f"大模型不可用({exc}), 本卷后续题目将跳过 LLM 并降级处理.",
            event_name="作业作答",
        )

    def _fallback_values(self, question: dict, options: list | None = None) -> list[str]:
        return self._answer_strategy.fallback_values(question, options)

    def _answer_question(self, question: dict, row: dict | None) -> tuple[list, str]:
        custom_bank_ref = (
            self._bank_reference
            if (
                type(self)._bank_reference is not ZhidaoHomeworkWorker._bank_reference
                or "_bank_reference" in self.__dict__
            )
            else None
        )
        return self._answer_strategy.answer_question(
            question,
            row,
            bank_helper=self._bank_helper,
            llm_disabled=self._llm_disabled,
            is_cancelled=self._is_cancelled,
            ask_fn=self._ask,
            disable_llm_fn=self._disable_llm,
            fallback_fn=self._fallback_values,
            bank_result_fn=self._bank_result,
            bank_reference_fn=custom_bank_ref,
        )

    # ---------------------------------------------------------------- storage
    def _exam_key(self, exam_id, homework_id) -> str:
        return str(exam_id or homework_id or "")

    def _storage_course(self, course_id=None) -> str:
        return str(course_id or self.course_id)

    def _remember_question(
        self, question: dict, exam_key: str, course_id=None
    ) -> dict | None:
        return self._review_coordinator.remember_question(
            self.store,
            course=self._storage_course(course_id),
            course_name=self.course_name,
            question=question,
            exam_key=exam_key,
        )

    def _find_row(self, question: dict, exam_key: str, course_id=None) -> dict | None:
        return self._review_coordinator.find_row(
            self.store,
            course=self._storage_course(course_id),
            question=question,
            exam_key=exam_key,
        )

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
        response = self._call_with_http_captcha(
            lambda: self.api.save_student_answer(
                recruit_id=recruit_id,
                exam_id=exam_id,
                stu_exam_id=stu_exam_id,
                school_id=school_id,
                eid=question["eid"],
                question_type=question.get("type", 1),
                answer=answer,
                exam_type="",
            ),
            recruit_id=recruit_id,
            exam_id=exam_id,
        )
        message = str((response or {}).get("message") or (response or {}).get("msg") or "")
        if any(hint in message.lower() for hint in _CAPTCHA_HINTS):
            raise CaptchaRequiredError(f"保存答案触发人机验证: {message}")

    # ---------------------------------------------------------------- review
    def _look_homework(self, *, recruit_id, course_id, stu_exam_id, exam_id, school_id):
        return self._review_coordinator.look_homework(
            self.api,
            recruit_id=recruit_id,
            course_id=course_id,
            stu_exam_id=stu_exam_id,
            exam_id=exam_id,
            school_id=school_id,
        )

    def _review(
        self,
        *,
        recruit_id,
        course_id,
        homework_id,
        stu_exam_id,
        exam_key,
        school_id,
        questions,
    ) -> dict:
        return self._review_coordinator.review(
            api=self.api,
            store=self.store,
            course=self._storage_course(course_id),
            course_name=self.course_name,
            recruit_id=recruit_id,
            stu_exam_id=stu_exam_id,
            exam_key=exam_key,
            school_id=school_id,
            questions=questions,
            look_fn=self._look_homework,
        )

    def _analysis_text(self, question_id) -> str:
        if self.analysis_api is None or not str(question_id or "").strip():
            return ""
        if self._ai_user_id is None:
            self._ai_user_id = self.analysis_api.get_user_id(
                self.course_id, self._recruit_id
            )
        return self.analysis_api.analyze(
            question_id=question_id,
            user_id=self._ai_user_id,
            course_id=self.course_id,
            recruit_id=self._recruit_id,
        )

    def _apply_review(
        self,
        questions: list[dict],
        review: dict,
        exam_key: str,
        *,
        course_id=None,
    ) -> None:
        self._review_coordinator.apply_review(
            store=self.store,
            course=self._storage_course(course_id),
            questions=questions,
            review=review,
            exam_key=exam_key,
            has_analysis_api=self.analysis_api is not None,
            analysis_text_fn=self._analysis_text,
            find_row_fn=self._find_row,
            is_cancelled=self._is_cancelled,
        )

    # ------------------------------------------------------------------- scan
    def scan(
        self,
        flag: int = 1,
        *,
        recruit_id="",
        course_id="",
        page_size: int = 100,
        max_pages: int = 20,
    ) -> list[dict]:
        """分页拉取作业列表, flag=1 未提交, flag=2 已提交未达标."""
        effective_recruit = str(recruit_id or self._recruit_id or "")
        effective_course = str(course_id or self.course_id or "")
        items: list[dict] = []
        seen: set[tuple[str, str]] = set()
        page_num = 0
        for _ in range(max_pages):
            if self._is_cancelled():
                break
            payload = self.api.get_student_homework(
                recruit_id=effective_recruit,
                course_id=effective_course,
                flag=flag,
                page_size=page_size,
                page_num=page_num,
            )
            page = extract_homework_list(payload)
            for item in page["items"]:
                key = (item.get("studentExamId", ""), item.get("examId", ""))
                if key in seen:
                    continue
                seen.add(key)
                items.append(item)
            next_page = page.get("next")
            if next_page is None or next_page <= page_num:
                break
            page_num = next_page
        return items

    def run_pending(
        self,
        *,
        recruit_id="",
        course_id="",
        school_id="",
        flag: int = 1,
        now=None,
    ) -> list[dict]:
        """扫描指定状态的作业并逐份作答, 返回每份作业的统计."""
        effective_recruit = str(recruit_id or self._recruit_id or "")
        if effective_recruit and not self._recruit_id:
            self._recruit_id = effective_recruit
        results = []
        for item in self.scan(
            flag=flag, recruit_id=effective_recruit, course_id=course_id
        ):
            if self._is_cancelled():
                logger.warn("知到作业收到取消信号, 停止剩余作业.")
                break
            exam_id = item.get("examId", "")
            stu_exam_id = item.get("studentExamId", "")
            exam_name = item.get("examName", "")
            item_recruit = item.get("recruitId") or effective_recruit
            item_course = item.get("courseId") or course_id or self.course_id
            item_school = (
                item.get("schoolId")
                or (item.get("raw") or {}).get("schoolId")
                or school_id
                or self.school_id
            )
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            in_window, reason = check_time_window(
                item.get("startTime") or raw.get("startTime"),
                item.get("endDate") or raw.get("endDate"),
                now=now,
            )
            if not in_window:
                label = "尚未开放" if reason == "not_started" else "已截止"
                logger.info(f"作业「{exam_name or exam_id}」{label}, 跳过.")
                results.append(
                    {
                        "homework_id": exam_id,
                        "exam_name": exam_name,
                        "student_exam_id": stu_exam_id,
                        "recruit_id": item_recruit,
                        "course_id": item_course,
                        "school_id": str(item_school or ""),
                        "skipped": True,
                        "reason": reason,
                        "answered": 0,
                        "submitted": False,
                    }
                )
                continue
            stats = self.run(
                recruit_id=item_recruit,
                course_id=item_course,
                homework_id=exam_id,
                stu_exam_id=stu_exam_id,
                exam_id=exam_id,
                school_id=str(item_school or ""),
            )
            stats["homework_id"] = exam_id
            stats["exam_name"] = exam_name
            stats["student_exam_id"] = stu_exam_id
            stats["recruit_id"] = item_recruit
            stats["course_id"] = item_course
            stats["school_id"] = str(item_school or "")
            results.append(stats)
        return results

    # ------------------------------------------------------------------- run
    def run(
        self,
        *,
        recruit_id,
        course_id,
        homework_id,
        stu_exam_id,
        exam_id="",
        school_id="",
    ) -> dict:
        try:
            return self._run(
                recruit_id=recruit_id,
                course_id=course_id,
                homework_id=homework_id,
                stu_exam_id=stu_exam_id,
                exam_id=exam_id,
                school_id=school_id,
            )
        finally:
            self._log_bank_stats()

    def _open_homework(
        self,
        *,
        recruit_id,
        course_id,
        exam_key,
        stu_exam_id,
        school_id,
        allow_reset=True,
    ):
        def _do_hw():
            return self._call_with_http_captcha(
                lambda: self.api.do_homework(
                    recruit_id=recruit_id,
                    exam_id=exam_key,
                    student_exam_id=stu_exam_id,
                    school_id=school_id,
                    course_id=course_id,
                ),
                recruit_id=recruit_id,
                exam_id=exam_key,
            )

        def _reset_hw():
            return self._call_with_http_captcha(
                lambda: self.api.save_course_tran(
                    recruit_id=recruit_id,
                    exam_id=exam_key,
                    course_id=course_id,
                ),
                recruit_id=recruit_id,
                exam_id=exam_key,
            )

        try:
            payload = _do_hw()
        except ZhsApiError as exc:
            if not allow_reset or not any(hint in str(exc) for hint in _RESET_HINTS):
                raise
            logger.warn("作业已提交或不可继续作答, 先重置状态再重试...")
            _reset_hw()
            return _do_hw()
        if allow_reset and payload_needs_reset(payload):
            logger.warn("作业已提交或不可继续作答, 先重置状态再重试...")
            _reset_hw()
            payload = _do_hw()
        return payload

    def _round_limit(self, payload) -> int:
        if self.max_rounds > 0:
            return self.max_rounds
        return payload_max_redo(payload) or AUTO_MAX_ROUNDS

    @staticmethod
    def _merge_row(remembered: dict | None, existing: dict | None) -> dict | None:
        return merge_question_rows(remembered, existing)

    def _run(
        self,
        *,
        recruit_id,
        course_id,
        homework_id,
        stu_exam_id,
        exam_id="",
        school_id="",
    ) -> dict:
        self._recruit_id = str(recruit_id or "")
        exam_key = self._exam_key(exam_id, homework_id)
        stats = {
            "answered": 0,
            "submitted": False,
            "score": None,
            "score_percent": None,
            "rounds": 0,
            "needs_vision": False,
            "target_reached": False,
            "is_marking": 0,
        }
        payload = self._open_homework(
            recruit_id=recruit_id,
            course_id=course_id,
            exam_key=exam_key,
            stu_exam_id=stu_exam_id,
            school_id=school_id,
        )
        questions = extract_exam_questions(payload)
        if not questions:
            return stats

        text_questions = [q for q in questions if not question_has_image(q)]
        if len(text_questions) < len(questions):
            stats["needs_vision"] = True
            stats["image_questions"] = len(questions) - len(text_questions)
            logger.warn(
                f"作业含 {stats['image_questions']} 道图片题, 先接口保存其余 "
                f"{len(text_questions)} 道纯文本题, 图片题回退视觉模型."
            )
            questions = text_questions
        if not questions:
            return stats

        limit = self._round_limit(payload)
        while True:
            if self._is_cancelled():
                logger.warn("知到作业收到取消信号, 提前退出当前作业.")
                return stats
            stats["rounds"] += 1
            answered = 0
            answered_groups: set[str] = set()
            for question in questions:
                if self._is_cancelled():
                    stats["answered"] = answered
                    logger.warn("知到作业收到取消信号, 提前退出答题循环.")
                    return stats
                existing = self._find_row(question, exam_key, course_id)
                remembered = self._remember_question(question, exam_key, course_id)
                row = self._merge_row(remembered, existing)
                values, source = self._answer_question(question, row)
                if source in ("题库", "外部题库", "随机", "排除法"):
                    if self._wait_sleep(random.uniform(1.5, 3.0)):
                        stats["answered"] = answered
                        logger.warn("知到作业收到取消信号, 提前退出答题循环.")
                        return stats
                self._save_answer(
                    question=question,
                    values=values,
                    recruit_id=recruit_id,
                    course_id=course_id,
                    homework_id=homework_id,
                    stu_exam_id=stu_exam_id,
                    exam_id=exam_key,
                    school_id=school_id,
                )
                answered += 1
                group_eid = str(question.get("group_eid") or question.get("eid") or "")
                if group_eid:
                    answered_groups.add(group_eid)
                logger.info(
                    f"作业作答 {question['eid']}({source}): {question.get('content', '')[:40]}"
                )
            stats["answered"] = answered
            stats["groups_answered"] = len(answered_groups)

            if self._is_cancelled():
                logger.warn("知到作业收到取消信号, 放弃自动提交.")
                return stats
            if not self.auto_submit:
                logger.info("作业答案已保存, 等待用户手动提交.")
                return stats
            if stats["needs_vision"]:
                logger.info("存在图片题, 本次不自动提交; 等待视觉流程补答后再处理.")
                return stats

            try:
                submitted = self.api.submit(
                    recruit_id=recruit_id,
                    exam_id=exam_key,
                    stu_exam_id=stu_exam_id,
                    achieve_count=len(answered_groups) or answered,
                )
            except CaptchaRequiredError as exc:
                exc.retryable = False
                logger.warn(
                    "作业交卷阶段触发人机验证, 为防重复提交不自动重试, 请手动核对交卷状态."
                )
                raise
            stats["submitted"] = True
            stats["score"] = extract_score(submitted)
            total_score = payload_total_score(payload)
            if stats["score"] is not None and total_score > 0:
                stats["score_percent"] = stats["score"] / total_score * 100
            else:
                stats["score_percent"] = None
            if stats["score_percent"] is not None:
                reached = stats["score_percent"] >= self.target_score
            elif stats["score"] is not None:
                reached = stats["score"] >= self.target_score
            else:
                reached = False
            if reached:
                stats["target_reached"] = True
                logger.info(
                    f"作业得分 {stats['score']}/{total_score:g} 已达标, 停止重做."
                )
                if not self._is_cancelled():
                    try:
                        review = self._review(
                            recruit_id=recruit_id,
                            course_id=course_id,
                            homework_id=homework_id,
                            stu_exam_id=stu_exam_id,
                            exam_key=exam_key,
                            school_id=school_id,
                            questions=questions,
                        )
                        self._apply_review(
                            questions, review, exam_key, course_id=course_id
                        )
                    except Exception as exc:
                        logger.warn(
                            f"作业达标后复查写入题库失败(不影响已达标结果): {exc}"
                        )
                return stats

            review = self._review(
                recruit_id=recruit_id,
                course_id=course_id,
                homework_id=homework_id,
                stu_exam_id=stu_exam_id,
                exam_key=exam_key,
                school_id=school_id,
                questions=questions,
            )
            self._apply_review(questions, review, exam_key, course_id=course_id)

            if self._is_cancelled():
                logger.warn("知到作业收到取消信号, 停止重置与下一轮重做.")
                break

            if stats["rounds"] >= limit:
                break
            marking = payload_is_marking(payload)
            if marking is None:
                stats["is_marking"] = stats["rounds"]
            else:
                stats["is_marking"] = marking
                server_limit = payload_max_redo(payload) or limit
                if self.max_rounds == 0 and marking >= server_limit:
                    logger.warn("作业重做次数已达上限, 停止重做.")
                    break
            self._call_with_http_captcha(
                lambda: self.api.save_course_tran(
                    recruit_id=recruit_id,
                    exam_id=exam_key,
                    course_id=course_id,
                ),
                recruit_id=recruit_id,
                exam_id=exam_key,
            )
            payload = self._open_homework(
                recruit_id=recruit_id,
                course_id=course_id,
                exam_key=exam_key,
                stu_exam_id=stu_exam_id,
                school_id=school_id,
                allow_reset=False,
            )
            refreshed = extract_exam_questions(payload)
            if not refreshed:
                break
            questions = [q for q in refreshed if not question_has_image(q)]
            if not questions:
                break
            logger.info(f"作业未达标({stats['score']}), 开始第 {stats['rounds'] + 1} 轮重做.")

        return stats


# Preserve private helper symbols for backward compatibility
_LEGACY_HELPERS = (
    _LETTERS,
    _entry_answer,
    _entry_correctness,
    _entry_flag,
    _source_dict,
    _split_user_answer,
    _wrong_combos,
)
