# encoding=utf-8
"""知到共享课/融合课的作业与正式考试自动作答阶段（统一编排作业与考试流程）。"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import threading
from typing import Any

from playwright.async_api import Page

from modules import homework, quiz_page  # noqa: F401
from modules.answer_store import AiQuestionStore
from modules.logger import Logger
from modules.runtime_bootstrap import (
    build_page_zhs_client,
    resolve_cancel_event,
    sync_zhs_client_cookies,
)
from modules.stages.zhidao_exam_verification import (
    EXAM_MANUAL_CAPTCHA_TIMEOUT,  # noqa: F401
    EXAM_MODAL_RETRY_SECONDS,  # noqa: F401
    EXAM_MODAL_WAIT_SECONDS,  # noqa: F401
    EXAM_PAGE_OPEN_TIMEOUT_MS,  # noqa: F401
    _EXAM_ERROR_DIALOG_HINTS,  # noqa: F401
    _EXAM_SKIP_DIALOG_HINTS,  # noqa: F401
    _click_dialog_primary,  # noqa: F401
    _click_exam_entry_button,  # noqa: F401
    _exam_dialog_visible,  # noqa: F401
    _exam_list_contains_target,  # noqa: F401
    _exam_page_diagnostics,  # noqa: F401
    _exam_page_identity,  # noqa: F401
    _exam_page_is_answering,  # noqa: F401
    _exam_page_is_list,  # noqa: F401
    _exam_page_matches_exam,  # noqa: F401
    _exam_page_matches_url,  # noqa: F401
    _is_page_closed,  # noqa: F401
    _iter_context_pages,  # noqa: F401
    _open_exam_list_page,
    _refresh_exam_page_after_api,
    _visible_exam_dialogs,  # noqa: F401
    _wait_for_exam_manual_verification as _wait_for_exam_manual_verification_impl,
    resolve_exam_window,
)
from modules.stages.zhidao_item_executor import (
    _execute_assessment_item as _execute_assessment_item_impl,
    _run_vision_fallback_on_url,
    _run_zhidao_with_captcha as _run_zhidao_with_captcha_impl,
)
from modules.zhidao_homework_api import check_time_window

# 预导入避免测试在 patch ZhidaoHomeworkWorker 时首次触发 ZhidaoExamWorker 子类定义
import modules.zhidao_homework_worker as _zhidao_hw_mod  # noqa: F401
import modules.zhidao_exam_worker as _zhidao_exam_mod  # noqa: F401

_logger = Logger()


@dataclass
class _AssessmentRuntime:
    """知到作业与正式考试共享的运行期依赖与参数。"""

    proxy: str
    auto_submit: bool
    enable_http_captcha: bool
    page_context: Any
    fp_provider: Any
    cancel_event: threading.Event
    store: AiQuestionStore


def resolve_zhidao_course_meta(
    client, recruit_and_course_id: str, *, logger=None
) -> dict:
    """用共享课 recruitAndCourseId 反查 recruitId / courseId / schoolId / courseName."""
    from modules.zhidao_exam_api import ZhidaoExamApi, extract_school_id
    from modules.zhidao_homework_api import ZhidaoHomeworkApi, extract_course_meta

    hw_api = ZhidaoHomeworkApi(client)
    meta = extract_course_meta(hw_api.query_course(recruit_and_course_id))
    if meta.get("recruitId") and meta.get("courseId") and not meta.get("schoolId"):
        try:
            meta["schoolId"] = extract_school_id(
                ZhidaoExamApi(client).get_login_school_info()
            )
        except Exception as exc:
            (logger or _logger).debug(f"补充获取 schoolId 失败, 继续使用空值: {exc}")
    return meta


async def _run_zhidao_with_captcha(
    page: Page,
    client,
    config,
    logger,
    *,
    label: str,
    captcha_url: str,
    run_fn,
    cancel_event: threading.Event | None = None,
):
    return await _run_zhidao_with_captcha_impl(
        page,
        client,
        config,
        logger,
        label=label,
        captcha_url=captcha_url,
        run_fn=run_fn,
        cancel_event=cancel_event,
        sync_cookies_fn=sync_zhs_client_cookies,
    )


async def _wait_for_exam_manual_verification(
    page: Page,
    exam: dict,
    config,
    logger,
    *,
    cancel_event: threading.Event | None = None,
    course_url: str = "",
) -> bool:
    return await _wait_for_exam_manual_verification_impl(
        page,
        exam,
        config,
        logger,
        cancel_event=cancel_event,
        course_url=course_url,
        open_list_page_fn=_open_exam_list_page,
    )


async def _execute_assessment_item(
    *,
    page: Page,
    client,
    config,
    logger,
    cancel_event: threading.Event,
    summary_bucket: dict,
    idx: int,
    total_count: int,
    item_kind: str,
    event_name: str,
    item_name: str,
    item_url: str,
    start_log: str,
    run_fn,
    check_locked: bool = False,
    include_score: bool = False,
) -> None:
    await _execute_assessment_item_impl(
        page=page,
        client=client,
        config=config,
        logger=logger,
        cancel_event=cancel_event,
        summary_bucket=summary_bucket,
        idx=idx,
        total_count=total_count,
        item_kind=item_kind,
        event_name=event_name,
        item_name=item_name,
        item_url=item_url,
        start_log=start_log,
        run_fn=run_fn,
        check_locked=check_locked,
        include_score=include_score,
        run_with_captcha_fn=_run_zhidao_with_captcha,
        vision_fallback_fn=_run_vision_fallback_on_url,
        refresh_exam_page_fn=_refresh_exam_page_after_api,
    )


def _make_scan_failure_summary(do_hw: bool, do_exam: bool, reason: str) -> dict:
    return {
        "course_id": "",
        "recruit_id": "",
        "homework": {
            "found": 0,
            "done": 0,
            "skipped": 0,
            "failed": 1 if do_hw else 0,
            "details": (
                [{"name": "作业扫描", "ok": False, "error": reason}] if do_hw else []
            ),
        },
        "exam": {
            "found": 0,
            "done": 0,
            "skipped": 0,
            "failed": 1 if do_exam else 0,
            "details": (
                [{"name": "考试扫描", "ok": False, "error": reason}] if do_exam else []
            ),
        },
    }


async def _resolve_course_meta_with_captcha(
    page: Page,
    client,
    course_url: str,
    recruit_secret: str,
    config,
    logger,
    *,
    do_hw: bool,
    do_exam: bool,
) -> tuple[dict | None, dict | None]:
    """查询共享课元信息；失败或缺少关键 ID 时返回 (None, failure_summary)。"""
    try:
        meta = await _run_zhidao_with_captcha(
            page,
            client,
            config,
            logger,
            label="课程信息查询",
            captcha_url=course_url,
            run_fn=lambda: resolve_zhidao_course_meta(
                client, recruit_secret, logger=logger
            ),
        )
    except Exception as exc:
        logger.warn(f"查询共享课课程信息失败, 跳过知到作业与考试扫描: {exc}")
        logger.event(
            "知到课程扫描",
            结果="查询失败",
            错误=logger.summarize_exception(exc),
        )
        return None, _make_scan_failure_summary(
            do_hw, do_exam, str(exc) or "课程信息查询失败"
        )

    course_name = meta.get("courseName", "")
    if course_name:
        context_fn = getattr(logger, "context", None)
        if callable(context_fn):
            context_fn(课程名称=course_name)
        event_fn = getattr(logger, "event", None)
        if callable(event_fn):
            event_fn("当前课程", 名称=course_name)

    if not meta.get("recruitId") or not meta.get("courseId"):
        logger.warn("未能从当前课程解析出 recruitId/courseId, 跳过知到作业与考试扫描.")
        return None, _make_scan_failure_summary(
            do_hw, do_exam, "未能解析 recruitId/courseId"
        )
    return meta, None


async def _prepare_assessment_runtime(
    page: Page, config, logger
) -> _AssessmentRuntime:
    from modules.captcha.yidun_fp import get_session_fp, probe_fp_from_page

    proxy = str(getattr(config, "proxy", "") or "").strip()
    auto_submit = bool(quiz_page.llm.conf().get("auto_submit", False))
    enable_http_captcha = bool(getattr(config, "enableAutoCaptcha", True))
    page_context = getattr(page, "context", None)
    if enable_http_captcha and not get_session_fp(page_context):
        await probe_fp_from_page(page, context=page_context)

    def fp_provider(ctx=page_context):
        return get_session_fp(ctx)

    cancel_event = resolve_cancel_event(config)
    store = AiQuestionStore()
    if not quiz_page.llm.enabled():
        logger.warn(
            "未配置自定义大模型 API Key, 知到作业/考试仅在本地题库命中时生效; "
            "如需自动作答新题请在设置的大模型卡片配置 API Key."
        )
    return _AssessmentRuntime(
        proxy=proxy,
        auto_submit=auto_submit,
        enable_http_captcha=enable_http_captcha,
        page_context=page_context,
        fp_provider=fp_provider,
        cancel_event=cancel_event,
        store=store,
    )


def _build_homework_worker(
    client,
    meta: dict,
    config,
    runtime: _AssessmentRuntime,
    resources: list,
):
    from modules.ai_analysis_api import AiAnalysisApi
    from modules.zhidao_homework_api import ZhidaoHomeworkApi
    from modules.zhidao_homework_worker import ZhidaoHomeworkWorker

    threshold = float(getattr(config, "homeworkThreshold", 100) or 0)
    max_redo = int(getattr(config, "homeworkMaxRedo", 3) or 0)
    hw_api = ZhidaoHomeworkApi(client)
    clone_fn = getattr(client, "clone_session", None)
    analysis_session = (
        clone_fn() if callable(clone_fn) else getattr(client, "session", None)
    )
    analysis_api = AiAnalysisApi(
        session=analysis_session,
        proxy=runtime.proxy,
        owns_session=callable(clone_fn)
        and analysis_session is not getattr(client, "session", None),
    )
    resources.append(analysis_api)
    hw_worker = ZhidaoHomeworkWorker(
        hw_api,
        course_id=meta["courseId"],
        course_name=meta.get("courseName", ""),
        recruit_id=meta["recruitId"],
        school_id=meta.get("schoolId", ""),
        store=runtime.store,
        analysis_api=analysis_api,
        auto_submit=runtime.auto_submit,
        target_score=threshold,
        max_rounds=max_redo,
        cancel_event=runtime.cancel_event,
        fp_provider=runtime.fp_provider,
        enable_http_captcha=runtime.enable_http_captcha,
    )
    resources.append(hw_worker)
    return hw_worker, threshold


async def _collect_homework_candidates(
    hw_worker,
    recruit_id: str,
    course_id: str,
    *,
    auto_submit: bool,
    threshold: float,
    logger,
) -> list[dict]:
    from modules.zhidao_homework_worker import should_redo_submitted

    try:
        pending_items = await asyncio.to_thread(
            hw_worker.scan, 1, recruit_id=recruit_id, course_id=course_id
        )
    except Exception as exc:
        logger.warn(f"扫描知到待完成作业失败: {exc}")
        pending_items = []

    candidates = list(pending_items)
    seen_keys = {
        (item.get("studentExamId", ""), item.get("examId", "")) for item in candidates
    }
    if auto_submit and threshold > 0:
        try:
            submitted_items = await asyncio.to_thread(
                hw_worker.scan, 2, recruit_id=recruit_id, course_id=course_id
            )
        except Exception as exc:
            logger.debug(f"扫描已提交未达标作业失败: {exc}")
            submitted_items = []
        for item in submitted_items:
            key = (item.get("studentExamId", ""), item.get("examId", ""))
            if key in seen_keys:
                continue
            if should_redo_submitted(item, target_score=threshold):
                seen_keys.add(key)
                candidates.append(item)
    return candidates


async def _run_homework_phase(
    page: Page,
    client,
    meta: dict,
    config,
    logger,
    runtime: _AssessmentRuntime,
    hw_summary: dict,
    resources: list,
) -> None:
    from modules.zhidao_homework_api import build_exam_page_url

    logger.section("知到作业")
    recruit_id = meta["recruitId"]
    course_id = meta["courseId"]
    school_id = meta.get("schoolId", "")
    hw_worker, threshold = _build_homework_worker(
        client, meta, config, runtime, resources
    )
    candidates = await _collect_homework_candidates(
        hw_worker,
        recruit_id,
        course_id,
        auto_submit=runtime.auto_submit,
        threshold=threshold,
        logger=logger,
    )
    hw_summary["found"] = len(candidates)
    if not candidates:
        logger.info("当前课程暂无待处理的知到作业.")
    else:
        logger.info(
            f"扫描到 {len(candidates)} 份待处理知到作业 "
            f"(自动提交={runtime.auto_submit}, 达标线={threshold:g}%)..."
        )
        total_hw = len(candidates)
        for idx, item in enumerate(candidates, 1):
            exam_id = item.get("examId", "")
            stu_exam_id = item.get("studentExamId", "")
            exam_name = item.get("examName") or exam_id or f"作业 {idx}"
            item_recruit = item.get("recruitId") or recruit_id
            item_course = item.get("courseId") or course_id
            item_school = (
                item.get("schoolId")
                or (item.get("raw") or {}).get("schoolId")
                or school_id
            )
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            in_window, reason = check_time_window(
                item.get("startTime") or raw.get("startTime"),
                item.get("endDate") or raw.get("endDate"),
            )
            if not in_window:
                label = "尚未开放" if reason == "not_started" else "已截止"
                logger.info(f"[{idx}/{total_hw}] 作业「{exam_name}」{label}, 跳过.")
                hw_summary["skipped"] += 1
                hw_summary["details"].append(
                    {"name": exam_name, "skipped": True, "reason": reason}
                )
                continue

            item_url = build_exam_page_url(
                "dohomework",
                recruit_id=item_recruit,
                stu_exam_id=stu_exam_id,
                exam_id=exam_id,
                course_id=item_course,
                school_id=item_school,
            )
            await _execute_assessment_item(
                page=page,
                client=client,
                config=config,
                logger=logger,
                cancel_event=runtime.cancel_event,
                summary_bucket=hw_summary,
                idx=idx,
                total_count=total_hw,
                item_kind="作业",
                event_name="知到作业",
                item_name=exam_name,
                item_url=item_url,
                start_log=f"[{idx}/{total_hw}] 开始作答知到作业: {exam_name}",
                run_fn=lambda r=item_recruit, c=item_course, e=exam_id, s=stu_exam_id, sc=item_school: (
                    hw_worker.run(
                        recruit_id=r,
                        course_id=c,
                        homework_id=e,
                        stu_exam_id=s,
                        exam_id=e,
                        school_id=str(sc or ""),
                    )
                ),
                check_locked=False,
                include_score=True,
            )
    logger.event(
        "知到作业汇总",
        发现=hw_summary["found"],
        完成=hw_summary["done"],
        跳过=hw_summary["skipped"],
        失败=hw_summary["failed"],
    )


async def _verify_and_sync_exam_session(
    page: Page,
    client,
    exam: dict,
    *,
    exam_name: str,
    idx: int,
    total_ex: int,
    started: bool,
    config,
    logger,
    runtime: _AssessmentRuntime,
    exam_summary: dict,
    course_url: str,
) -> bool:
    """等待正式考试人工验证并在验证后同步会话 Cookie/指纹；失败时记录汇总并返回 False。"""
    from modules.captcha.yidun_fp import get_session_fp, probe_fp_from_page

    try:
        verified = await _wait_for_exam_manual_verification(
            page,
            exam,
            config,
            logger,
            cancel_event=runtime.cancel_event,
            course_url=course_url,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        exam_summary["failed"] += 1
        exam_summary["details"].append(
            {"name": exam_name, "ok": False, "error": str(exc)}
        )
        logger.warn(f"[{idx}/{total_ex}] 等待手动输入考试验证码未完成: {exc}")
        logger.event(
            "知到考试",
            状态="失败",
            名称=exam_name,
            序号=f"{idx}/{total_ex}",
            错误=logger.summarize_exception(exc),
        )
        return False

    ui_available = isinstance(page, Page)
    if not verified and (ui_available or not started):
        exam_summary["failed"] += 1
        exam_summary["details"].append(
            {
                "name": exam_name,
                "ok": False,
                "error": (
                    "wait_manual_verification"
                    if not started
                    else "ui_verification_failed"
                ),
            }
        )
        logger.warn(
            f"[{idx}/{total_ex}] 未能确认「{exam_name}」已完成考试验证, "
            "已停止本次接口作答; 请在浏览器查看提示/完成验证后重新运行任务."
        )
        logger.event(
            "知到考试",
            状态="失败",
            名称=exam_name,
            序号=f"{idx}/{total_ex}",
            原因="未完成考试验证",
        )
        return False

    if verified:
        try:
            ctx_cookies_fn = getattr(getattr(page, "context", None), "cookies", None)
            if callable(ctx_cookies_fn):
                sync_zhs_client_cookies(client, await ctx_cookies_fn())
        except Exception as sync_exc:
            logger.debug(f"考试人工验证后同步 Cookie 失败: {sync_exc}")
        if runtime.enable_http_captcha and not get_session_fp(runtime.page_context):
            try:
                await probe_fp_from_page(page, context=runtime.page_context)
            except Exception as fp_exc:
                logger.debug(f"考试人工验证后探测易盾指纹失败: {fp_exc}")
    return True


async def _run_single_exam(
    page: Page,
    client,
    exam_worker,
    exam: dict,
    meta: dict,
    *,
    idx: int,
    total_ex: int,
    config,
    logger,
    runtime: _AssessmentRuntime,
    exam_summary: dict,
    course_url: str,
) -> None:
    """校验单场考试时间窗与人工验证状态，并在就绪后执行接口作答。"""
    from modules.zhidao_exam_api import is_exam_started
    from modules.zhidao_homework_api import build_exam_page_url

    exam_id = exam.get("examId", "")
    stu_exam_id = exam.get("studentExamId", "")
    exam_name = exam.get("examName") or exam_id or f"考试 {idx}"
    item_recruit = exam.get("recruitId") or meta["recruitId"]
    item_course = exam.get("courseId") or meta["courseId"]
    item_school = exam.get("schoolId") or meta.get("schoolId", "")
    in_window, reason, exam_start = resolve_exam_window(exam)
    if not in_window:
        if reason == "not_started":
            time_note = f" (开放时间: {exam_start})" if exam_start else ""
            logger.info(
                f"[{idx}/{total_ex}] 考试「{exam_name}」尚未到考试时间"
                f"{time_note}, 跳过."
            )
        else:
            logger.info(f"[{idx}/{total_ex}] 考试「{exam_name}」已截止, 跳过.")
        exam_summary["skipped"] += 1
        exam_summary["details"].append(
            {"name": exam_name, "skipped": True, "reason": reason}
        )
        return

    started = is_exam_started(exam)
    if not started:
        logger.info(
            f"[{idx}/{total_ex}] 考试「{exam_name}」已到开放时间且尚未开考, "
            "将进入考试页并等待手动输入验证码."
        )

    if not await _verify_and_sync_exam_session(
        page,
        client,
        exam,
        exam_name=exam_name,
        idx=idx,
        total_ex=total_ex,
        started=started,
        config=config,
        logger=logger,
        runtime=runtime,
        exam_summary=exam_summary,
        course_url=course_url,
    ):
        return

    if runtime.cancel_event is not None and runtime.cancel_event.is_set():
        raise asyncio.CancelledError()
    in_window_after, reason_after, _ = resolve_exam_window(exam)
    if not in_window_after:
        logger.info(
            f"[{idx}/{total_ex}] 验证完成后考试「{exam_name}」已不在开放时间"
            f"({reason_after}), 跳过接口作答."
        )
        exam_summary["skipped"] += 1
        exam_summary["details"].append(
            {"name": exam_name, "skipped": True, "reason": reason_after}
        )
        return

    exam_url = build_exam_page_url(
        "doexam",
        recruit_id=item_recruit,
        stu_exam_id=stu_exam_id,
        exam_id=exam_id,
        course_id=item_course,
        school_id=item_school,
    )

    def _run_exam(
        r=item_recruit,
        c=item_course,
        e=exam_id,
        s=stu_exam_id,
        sc=item_school,
        n=exam_name,
    ):
        return exam_worker.run(
            recruit_id=r,
            course_id=c,
            exam_id=e,
            student_exam_id=s,
            school_id=str(sc or ""),
            exam_name=n,
        )

    start_log = (
        f"[{idx}/{total_ex}] 接管进行中的正式考试: {exam_name}"
        if started
        else f"[{idx}/{total_ex}] 开始正式考试: {exam_name}"
    )
    await _execute_assessment_item(
        page=page,
        client=client,
        config=config,
        logger=logger,
        cancel_event=runtime.cancel_event,
        summary_bucket=exam_summary,
        idx=idx,
        total_count=total_ex,
        item_kind="考试",
        event_name="知到考试",
        item_name=exam_name,
        item_url=exam_url,
        start_log=start_log,
        run_fn=_run_exam,
        check_locked=True,
        include_score=False,
    )


async def _run_exam_phase(
    page: Page,
    client,
    meta: dict,
    config,
    logger,
    runtime: _AssessmentRuntime,
    exam_summary: dict,
    resources: list,
    *,
    course_url: str,
) -> None:
    from modules.zhidao_exam_api import ZhidaoExamApi
    from modules.zhidao_exam_worker import ZhidaoExamWorker

    logger.section("知到考试")
    recruit_id = meta["recruitId"]
    course_id = meta["courseId"]
    school_id = meta.get("schoolId", "")
    exam_api = ZhidaoExamApi(client)
    exam_worker = ZhidaoExamWorker(
        exam_api,
        course_id=course_id,
        course_name=meta.get("courseName", ""),
        recruit_id=recruit_id,
        school_id=school_id,
        store=runtime.store,
        auto_submit=runtime.auto_submit,
        cancel_event=runtime.cancel_event,
        fp_provider=runtime.fp_provider,
        enable_http_captcha=runtime.enable_http_captcha,
        allow_locked_exam=True,
    )
    resources.append(exam_worker)
    try:
        exams = await asyncio.to_thread(
            exam_worker.scan, 1, recruit_id=recruit_id, course_id=course_id
        )
    except Exception as exc:
        logger.warn(f"扫描知到正式考试失败: {exc}")
        exam_summary["failed"] += 1
        exam_summary["details"].append(
            {"name": "考试扫描", "ok": False, "error": str(exc)}
        )
        logger.event(
            "知到考试",
            状态="失败",
            名称="正式考试扫描",
            原因="扫描接口失败",
            错误=logger.summarize_exception(exc),
        )
        exams = []

    exam_summary["found"] = len(exams)
    if not exams and not exam_summary["failed"]:
        logger.info("当前课程暂无未完成的正式考试.")
    elif exams:
        total_ex = len(exams)
        for idx, exam in enumerate(exams, 1):
            await _run_single_exam(
                page,
                client,
                exam_worker,
                exam,
                meta,
                idx=idx,
                total_ex=total_ex,
                config=config,
                logger=logger,
                runtime=runtime,
                exam_summary=exam_summary,
                course_url=course_url,
            )
    logger.event(
        "知到考试汇总",
        发现=exam_summary["found"],
        完成=exam_summary["done"],
        跳过=exam_summary["skipped"],
        失败=exam_summary["failed"],
    )


async def run_zhidao_assessment_stage(
    page: Page, course_url: str, parsed: dict, config, logger
) -> dict:
    """共享课/融合课视频完成后: 自动扫描并完成知到作业与进行中的正式考试."""
    recruit_secret = str((parsed or {}).get("recruitAndCourseId") or "").strip()
    do_hw = bool(getattr(config, "enableHomeworkApi", True))
    do_exam = bool(getattr(config, "enableFormalExamApi", True))
    if not recruit_secret or (not do_hw and not do_exam):
        return {}

    client = await build_page_zhs_client(page, config)
    resources = [client]
    try:
        return await _run_zhidao_assessment_with_client(
            page,
            course_url,
            recruit_secret,
            config,
            logger,
            client=client,
            do_hw=do_hw,
            do_exam=do_exam,
            resources=resources,
        )
    finally:
        for res in reversed(resources):
            close_fn = getattr(res, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception as exc:
                    logger.debug(f"关闭知到评估资源失败: {exc}")


async def _run_zhidao_assessment_with_client(
    page: Page,
    course_url: str,
    recruit_secret: str,
    config,
    logger,
    *,
    client,
    do_hw: bool,
    do_exam: bool,
    resources: list,
) -> dict:
    meta, failure_summary = await _resolve_course_meta_with_captcha(
        page,
        client,
        course_url,
        recruit_secret,
        config,
        logger,
        do_hw=do_hw,
        do_exam=do_exam,
    )
    if failure_summary is not None or meta is None:
        return failure_summary or _make_scan_failure_summary(
            do_hw, do_exam, "课程信息查询失败"
        )

    runtime = await _prepare_assessment_runtime(page, config, logger)
    summary = {
        "course_id": meta["courseId"],
        "recruit_id": meta["recruitId"],
        "homework": {"found": 0, "done": 0, "skipped": 0, "failed": 0, "details": []},
        "exam": {"found": 0, "done": 0, "skipped": 0, "failed": 0, "details": []},
    }

    if do_hw:
        await _run_homework_phase(
            page,
            client,
            meta,
            config,
            logger,
            runtime,
            summary["homework"],
            resources,
        )
    if do_exam:
        await _run_exam_phase(
            page,
            client,
            meta,
            config,
            logger,
            runtime,
            summary["exam"],
            resources,
            course_url=course_url,
        )
    return summary
