# encoding=utf-8
import argparse
import asyncio
from dataclasses import dataclass
import inspect
import os
import sys
import threading

from modules.stdio import configure_stdio

configure_stdio()

from playwright.async_api import TimeoutError, async_playwright

from modules import homework  # noqa: F401
from modules import installer, quiz_page, updater
from modules.ai_smart import (  # noqa: F401
    complete_resources_for_node,
    is_ai_smart_url,
    run_ai_smart_course,
)
from modules.ai_smart_mastery import (  # noqa: F401
    AnswerCache,
    build_learn_url,
    enumerate_nodes,
    run_course_mastery,
)
from modules.answer_store import AiQuestionStore
from modules.auth_flow import (  # noqa: F401
    COOKIE_SYNC_INTERVAL_SECONDS,
    _cookies_signature,
    auto_login,
    ensure_credentials,
    ensure_login,
    maybe_qr_login,
    periodic_cookie_sync,
    persist_login_cookies,
    remember_login_cookies,
    report_login_error_later,
    save_credentials_to_config,
)
from modules.banner import print_banner
from modules.captcha.captcha_common import set_captcha_proxy
from modules.browser import (  # noqa: F401
    BrowserSession,
    PlaywrightKeeper,
    create_browser_session,
    get_screen_size,
)
from modules.configs import Config, ConfigError, ensure_config_files
from modules.course_fetcher import (
    append_courses_to_config,
    fetch_courses_from_page,
    fetch_courses_via_api,
    save_fetched_courses,
)
from modules.course_runner import (
    CourseOutcome,
    detect_catalog_after_verification,
    run_course,
)
from modules.diagnostics import check_browser, check_course
from modules.hike_navigation import (
    complete_hike_document_nodes,
    is_hike_404_page,
    needs_hike_file_id_resolution,
    parse_hike_course_url,
    resolve_hike_playback_url,
)
from modules.exam_ctx import AiFormalExamCtx, ExamApi, ExamRunner  # noqa: F401
from modules.logger import Logger
from modules.login import has_auto_login_credentials, is_login_page
from modules.notifier import Notifier
from modules.popups import dismiss_popups
from modules.quiz_dom import TargetClosedError
from modules.runtime_bootstrap import (  # noqa: F401
    RunContext,
    build_page_exam_api,
    build_page_zhs_client,
    log_runtime_config,
    log_runtime_environment,
    merge_playwright_cookies as _merge_playwright_cookies,
    resolve_cancel_event as _resolve_cancel_event,
    sync_zhs_client_cookies,
)
from modules.stages.ai_smart_stage import (  # noqa: F401
    _DIRECT_TASK_KINDS,
    _formal_exam_succeeded,
    course_route,
    run_exam_stage,
    run_formal_exam_route,
    run_formal_exam_stage,
    run_formal_exam_tasks,
    run_learn_page_route,
    run_mastery_stage,
    run_resources_stage,
    run_task_url,
)
from modules.stages.hike_assessment import (  # noqa: F401
    run_hike_assessment_stage,
)
from modules.stages.zhidao_assessment import (  # noqa: F401
    _run_vision_fallback_on_url,
    _run_zhidao_with_captcha,
    resolve_zhidao_course_meta,
    run_zhidao_assessment_stage,
)
from modules.tasks import (
    play_video,
    skip_questions,
    task_monitor,
    video_optimize,
    wait_for_verify,
)
from modules.url_router import parse_url
from modules.window_control import (
    auto_hide_watch,
    clear_active_page,
    is_window_hidden,
    set_active_page,
)
from modules.window_hotkey import WindowHotkey
from modules.utils import (
    clear_cookies,
    display_window,
    get_runtime_path,
    hide_window,
    load_cookies,
    optimize_page,
    save_cookies,
    should_hide_window,
)

# 导入即就绪的默认日志器与默认 Cookie 路径（单轮运行期间由 RunContext 隔离）
logger = Logger()
COOKIE_PATH = get_runtime_path("data", "cookies.json")
_retained_browser: tuple[PlaywrightKeeper, BrowserSession] | None = None


def _stdin_is_tty() -> bool:
    stream = sys.stdin
    isatty = getattr(stream, "isatty", None)
    try:
        return bool(stream is not None and callable(isatty) and isatty())
    except Exception:
        return False


async def close_retained_browser(timeout: float = 5.0) -> None:
    """关闭任务完成后保留的浏览器与 Playwright 驱动（带超时保护，避免退出卡死）。"""
    global _retained_browser
    retained, _retained_browser = _retained_browser, None
    if retained is None:
        return
    keeper, session = retained
    step_timeout = max(0.5, float(timeout))
    try:
        await asyncio.wait_for(session.close(), timeout=step_timeout)
    except Exception as exc:
        logger.debug(f"关闭保留的浏览器会话失败: {exc}")
    try:
        await asyncio.wait_for(keeper.close(), timeout=step_timeout)
    except Exception as exc:
        logger.debug(f"关闭保留的 Playwright 驱动失败: {exc}")


async def run_fetch_courses(config, write_config: bool = False) -> int:
    """登录并自动拉取账号下所有课程列表，导出到 data/courses.json（可选写入 config.ini）。"""
    logger.section("拉取账号课程列表")
    ctx = RunContext(cookie_path=COOKIE_PATH)
    attach = bool(getattr(config, "attach_existing_chrome", False))
    cookies = None if attach else load_cookies(ctx.cookie_path)
    remember_login_cookies(cookies, ctx=ctx)
    if not attach:
        cookies = await maybe_qr_login(config, cookies, ctx=ctx, logger=logger)
    proxy = str(getattr(config, "proxy", "") or "").strip()

    courses = []
    if not attach and cookies:
        logger.info("检测到本地登录凭证，优先通过智慧树课程接口直拉课程列表...")
        try:
            api_res = await asyncio.to_thread(
                fetch_courses_via_api,
                cookies,
                proxy=proxy,
                logger=logger,
            )
            if api_res.session_valid and api_res.courses:
                courses = list(api_res.courses)
                if api_res.cookies:
                    merged_cookies = _merge_playwright_cookies(cookies, api_res.cookies)
                    try:
                        save_cookies(merged_cookies, ctx.cookie_path)
                        remember_login_cookies(merged_cookies, ctx=ctx)
                    except Exception as exc:
                        logger.log_exception("写回刷新后的登录 Cookies 失败.", exc)
        except Exception as exc:
            logger.debug(f"接口直拉课程失败，回退浏览器流程: {exc}")

    if not courses:
        async with async_playwright() as p:
            session = await create_browser_session(p, config, cookies, logger)
            try:
                page, context = session.page, session.context
                await ensure_login(
                    context, page, cookies, config, ctx=ctx, logger=logger
                )
                logger.info("正在从智慧树接口与学生主页读取课程列表...")
                courses = await fetch_courses_from_page(
                    page,
                    logger=logger,
                    proxy=proxy,
                )
                await persist_login_cookies(context, ctx=ctx, logger=logger)
            finally:
                await session.close()

    if not courses:
        logger.warn("未能从当前账号主页识别到可用课程链接.", shift=True)
        return 1

    output_path = get_runtime_path("data", "courses.json")
    save_fetched_courses(courses, output_path)
    logger.info(f"共拉取到 {len(courses)} 门课程，已导出至: {output_path}", shift=True)
    for idx, course in enumerate(courses, 1):
        meta = " / ".join(part for part in (course.course_type, course.teacher, course.progress) if part)
        logger.info(f"  [{idx}] {course.title} ({meta}) -> {course.url}")

    if write_config and config.config_path:
        added = append_courses_to_config(config.config_path, courses)
        logger.info(
            f"已将 {added} 条新课程链接写入配置文件: {config.config_path}",
            shift=True,
        )
    return 0


async def main(config, cancel_event: threading.Event | None = None) -> bool:
    notifier = Notifier.from_config(config, logger=logger)
    try:
        return await _main_impl(config, notifier, cancel_event=cancel_event)
    finally:
        close_fn = getattr(notifier, "close", None)
        if callable(close_fn):
            close_fn()


async def _pause_and_mute_page_videos(page) -> None:
    """做题模式下静默暂停并静音页面中可能自动播放的视频。"""
    evaluate_fn = getattr(page, "evaluate", None)
    if not callable(evaluate_fn):
        return
    try:
        res = evaluate_fn(
            "() => { document.querySelectorAll('video').forEach(v => {"
            " try { v.muted = true; v.pause(); } catch (_) {} }); }"
        )
        if inspect.isawaitable(res):
            await res
    except Exception as exc:
        logger.debug(f"暂停/静音页面视频失败: {exc}")


@dataclass
class _RunState:
    """单轮课程运行期间的聚合状态。"""

    is_quiz_only: bool
    is_review: bool
    all_courses_complete: bool = True
    run_ok: bool = True
    assessment_failed: int = 0
    exam_needs_manual_submit: bool = False


def _format_quiz_capture_status(config) -> str:
    if getattr(config, "enableZhidaoQuiz", True) and quiz_page.llm.enabled():
        status = f"已启用 (智慧树AI -> {quiz_page.llm.provider_label()})"
    elif getattr(config, "enableZhidaoQuiz", True):
        status = "已启用 (智慧树AI)"
    elif quiz_page.llm.enabled():
        status = f"已启用 ({quiz_page.llm.provider_label()})"
    elif quiz_page.llm.vision_enabled():
        status = "已启用 (仅作业/考试图片题视觉模型)"
    else:
        status = "未配置答题源, 仅监听不答题"
    if quiz_page.llm.vision_enabled():
        return status + f" ; 图片题={quiz_page.llm.vision_label()}"
    return status + " ; 图片题=未配置视觉模型"


def _attach_quiz_page_capture(context, config) -> tuple[set[asyncio.Task], object]:
    """注册新标签页监听以自动作答弹出的课堂测验页。"""
    quiz_tasks: set[asyncio.Task] = set()

    def _on_new_page(new_page):
        task = asyncio.create_task(quiz_page.auto_answer_new_page(new_page, config))
        quiz_tasks.add(task)
        task.add_done_callback(quiz_tasks.discard)

    context.on("page", _on_new_page)
    logger.event("测验页面捕获", 状态=_format_quiz_capture_status(config))
    return quiz_tasks, _on_new_page


def _start_background_tasks(page, context, config, ctx: RunContext, modules, notifier):
    """启动页面守护协程、全局窗口热键与后台任务监控。"""
    tasks = [
        asyncio.create_task(
            wait_for_verify(page, config, ctx.verify_event, modules, notifier=notifier)
        ),
        asyncio.create_task(video_optimize(page, config, ctx.playback_enabled)),
        asyncio.create_task(
            skip_questions(page, ctx.answer_event, ctx.playback_enabled, config=config)
        ),
        asyncio.create_task(play_video(page, ctx.playback_enabled)),
        asyncio.create_task(dismiss_popups(page, ctx.popups_enabled)),
        asyncio.create_task(periodic_cookie_sync(context, ctx=ctx, logger=logger)),
    ]
    logger.event(
        "后台任务启动",
        任务=", ".join(task.get_coro().__name__ for task in tasks),
    )
    if getattr(config, "autoHideOnBlurSeconds", 0) and not getattr(
        config, "attach_existing_chrome", False
    ):
        tasks.append(
            asyncio.create_task(
                auto_hide_watch(page, config, logger, verify_event=ctx.verify_event)
            )
        )
    window_hotkey = WindowHotkey(page, asyncio.get_running_loop(), logger)
    window_hotkey.register()
    monitor_task = asyncio.create_task(task_monitor(tasks))
    return tasks, monitor_task, window_hotkey


async def _goto_course_page(
    page, course_url: str, *, is_quiz_only: bool, reloading: bool = False
) -> None:
    if reloading:
        logger.info("重新进入课程页..." if is_quiz_only else "重新进入播放页...")
    else:
        logger.info("正在加载课程页..." if is_quiz_only else "正在加载播放页...")
    try:
        await page.goto(course_url, wait_until="domcontentloaded", timeout=30000)
    except TimeoutError:
        logger.warn(
            "课程页加载较慢，继续等待页面就绪..."
            if is_quiz_only
            else "播放页加载较慢，继续等待目录渲染...",
            shift=True,
        )
    await page.wait_for_timeout(2000)


async def _recover_expired_login(
    context,
    page,
    course_url: str,
    config,
    modules,
    ctx: RunContext,
    notifier,
    *,
    is_quiz_only: bool,
) -> str:
    """检测到跳转到登录页时清理失效 Cookie、重新登录并重新导航到课程页。"""
    logger.warn(
        "播放页跳转到登录页, 当前登录状态已失效, 正在重新登录.",
        shift=True,
    )
    logger.event("登录失效", 地址=page.url)
    if not has_auto_login_credentials(config):
        await notifier.notify_verify(
            f"登录状态已失效且未配置自动重登凭据，需要手动重新登录。\n课程：{course_url}"
        )
    was_hidden = should_hide_window(config) or is_window_hidden(page)
    if was_hidden:
        await display_window(page)
    clear_cookies(ctx.cookie_path)
    remember_login_cookies(None, ctx=ctx)
    await ensure_login(context, page, None, config, modules, ctx=ctx, logger=logger)
    if was_hidden:
        await hide_window(page)
    if not is_quiz_only and needs_hike_file_id_resolution(course_url):
        course_url = await resolve_hike_playback_url(
            page, course_url, config=config, logger=logger
        )
        logger.context(课程地址=course_url)
    await _goto_course_page(page, course_url, is_quiz_only=is_quiz_only, reloading=True)
    return course_url


async def _recover_hike_404(page, course_url: str, config) -> str:
    """翻转/智慧课播放页 404 时强制重新解析有效视频地址并跳转。"""
    if not (parse_hike_course_url(course_url) and await is_hike_404_page(page)):
        return course_url
    logger.warn(
        "检测到翻转/智慧课播放页 404，正在重新定位有效视频地址...",
        shift=True,
    )
    recovered_url = await resolve_hike_playback_url(
        page, course_url, config=config, logger=logger, force=True
    )
    if recovered_url and recovered_url != course_url:
        course_url = recovered_url
        logger.context(课程地址=course_url)
        try:
            await page.goto(course_url, wait_until="domcontentloaded", timeout=30000)
        except TimeoutError:
            logger.warn("播放页加载较慢，继续等待目录渲染...", shift=True)
        await page.wait_for_timeout(2000)
    return course_url


async def _prepare_course_page(
    context,
    page,
    course_url: str,
    config,
    modules,
    ctx: RunContext,
    notifier,
    *,
    is_quiz_only: bool,
) -> str:
    """解析课程地址、打开课程页并处理登录失效与 Hike 404 恢复。"""
    if not is_quiz_only and needs_hike_file_id_resolution(course_url):
        course_url = await resolve_hike_playback_url(
            page, course_url, config=config, logger=logger
        )
        logger.context(课程地址=course_url)
    if "login" not in str(getattr(page, "url", "") or "").lower():
        await _goto_course_page(page, course_url, is_quiz_only=is_quiz_only)
    if "login" in page.url:
        course_url = await _recover_expired_login(
            context,
            page,
            course_url,
            config,
            modules,
            ctx,
            notifier,
            is_quiz_only=is_quiz_only,
        )
    if is_quiz_only:
        await _pause_and_mute_page_videos(page)
    else:
        course_url = await _recover_hike_404(page, course_url, config)
    return course_url


async def _handle_task_route(
    context,
    page,
    course_url: str,
    parsed: dict,
    config,
    ctx: RunContext,
    state: _RunState,
) -> bool:
    """执行精准任务链接路由；返回 False 表示需要终止后续课程。"""
    kind = parsed.get("kind", "")
    logger.info(f"检测到 {kind} 任务链接, 走精准路由.")
    logger.event("任务链接", 类型=kind, 地址=course_url)
    await persist_login_cookies(context, ctx=ctx, logger=logger)
    ctx.playback_enabled.clear()
    pause_popups = kind in (
        "dohomework",
        "doexam",
        "hikeHomework",
        "hikeExam",
        "hikeHomeworkList",
    )
    if pause_popups:
        ctx.popups_enabled.clear()
    try:
        await run_task_url(
            page, course_url, parsed, config, logger, ctx.playback_enabled
        )
    except Exception as exc:
        logger.log_exception("任务链接处理失败.", exc)
        state.run_ok = False
        state.all_courses_complete = False
        return False
    finally:
        if pause_popups:
            ctx.popups_enabled.set()
    return True


async def _handle_ai_smart_route(
    context,
    page,
    course_url: str,
    config,
    ctx: RunContext,
    state: _RunState,
) -> bool:
    """执行 ai-smart 新形态课程全流程；返回 False 表示需要终止后续课程。"""
    logger.info("检测到 ai-smart 新形态课程.")
    logger.context(目录类型="ai-smart")
    logger.event("课程目录", 类型="ai-smart", 地址=page.url)
    await persist_login_cookies(context, ctx=ctx, logger=logger)
    ctx.playback_enabled.clear()
    if state.is_quiz_only:
        logger.info("做题模式下跳过课程视频与必学资源阶段，直接检测作业与考试...")
    else:
        outcome = await run_ai_smart_course(
            page, course_url, config, logger, ctx.playback_enabled
        )
        ctx.playback_enabled.clear()
        logger.event("课程结果", 结果=outcome.value, 目录类型="ai-smart")
        if outcome is CourseOutcome.FAILED:
            logger.warn("课程未确认完成, 已停止本轮运行.", shift=True)
            state.run_ok = False
            state.all_courses_complete = False
            return False
        if outcome is CourseOutcome.TIME_LIMIT:
            state.all_courses_complete = False
            return True
        if state.is_review:
            logger.info("复习模式下跳过资源补齐、接口考试与掌握度刷题阶段.")
            return True
    shared_nodes_cache: dict[str, dict] = {}
    if not state.is_quiz_only:
        # 大纲接口会漏掉「绪论」这类 default 单元, 再按知识点补一遍资源
        try:
            await run_resources_stage(
                page,
                course_url,
                config,
                logger,
                ctx.playback_enabled,
                nodes_cache=shared_nodes_cache,
            )
        except Exception as exc:
            logger.log_exception("必学资源补齐失败.", exc)

    run_exam_enabled = getattr(config, "enableExamApi", True) or getattr(
        config, "enableFormalExamApi", True
    )
    run_mastery_enabled = getattr(config, "enableMastery", True)
    if state.is_quiz_only and not run_exam_enabled and not run_mastery_enabled:
        logger.warn(
            "当前 AI 智慧课的接口考试、综合考试与掌握度刷题开关均已关闭，已跳过本课程做题检测."
        )
        return True
    # 视频刷完后先用接口版 ExamCtx 刷计分考试, 综合考试按开关独立调度
    if run_exam_enabled:
        try:
            await run_exam_stage(
                page,
                course_url,
                config,
                logger,
                nodes_cache=shared_nodes_cache,
            )
        except Exception as exc:
            logger.log_exception("接口考试阶段失败.", exc)
    # 视频刷完后继续刷知识点掌握度(题目)
    if run_mastery_enabled:
        ctx.popups_enabled.clear()
        try:
            await run_mastery_stage(
                page,
                course_url,
                config,
                logger,
                nodes_cache=shared_nodes_cache,
            )
        except Exception as exc:
            logger.log_exception("掌握度刷取失败.", exc)
            state.run_ok = False
            state.all_courses_complete = False
            return False
        finally:
            ctx.popups_enabled.set()
    return True


async def _handle_catalog_playback(
    context,
    page,
    course_url: str,
    config,
    ctx: RunContext,
    state: _RunState,
) -> str:
    """常规/翻转课视频与文档阶段；返回 'assess' / 'continue' / 'break'。"""
    if state.is_quiz_only:
        await persist_login_cookies(context, ctx=ctx, logger=logger)
        ctx.playback_enabled.clear()
        logger.info("做题模式下跳过课程视频与文档阶段，直接检测作业与考试...")
        return "assess"

    catalog = await detect_catalog_after_verification(page, page.url)
    logger.info(f"检测到 {catalog.name} 课程目录.")
    logger.context(目录类型=catalog.name)
    logger.event("课程目录", 类型=catalog.name, 地址=page.url)
    await persist_login_cookies(context, ctx=ctx, logger=logger)
    await optimize_page(page, config, catalog)
    logger.info("页面优化完成!")
    if catalog.course_title:
        title_element = page.locator(catalog.course_title).first
        if await title_element.count():
            title = " ".join((await title_element.text_content() or "").split())
            if title:
                logger.info(f"当前课程:<<{title}>>")
                logger.context(课程名称=title)
                logger.event("当前课程", 名称=title)

    ctx.playback_enabled.clear()
    outcome = await run_course(page, catalog, config, logger, ctx.playback_enabled)
    ctx.playback_enabled.clear()
    logger.event("课程结果", 结果=outcome.value, 目录类型=catalog.name)
    if outcome is CourseOutcome.FAILED:
        logger.warn("课程未确认完成,已停止本轮运行.", shift=True)
        state.run_ok = False
        state.all_courses_complete = False
        return "break"
    if outcome is CourseOutcome.TIME_LIMIT:
        state.all_courses_complete = False
        return "continue"
    if state.is_review:
        logger.info("复习模式下跳过知到作业与正式考试阶段.")
        return "continue"
    if (
        catalog.name == "hike"
        or parse_hike_course_url(course_url)
        or parse_hike_course_url(getattr(page, "url", ""))
    ):
        try:
            await complete_hike_document_nodes(
                page, course_url, config=config, logger=logger
            )
        except Exception as exc:
            logger.log_exception("Hike 非视频文档标记已读失败.", exc)
    return "assess"


async def _dispatch_course_assessment(
    page,
    course_url: str,
    parsed: dict,
    config,
    ctx: RunContext,
    state: _RunState,
) -> None:
    """按课程类型调度知到作业/考试或校内课（Hike）作业自动作答。"""
    assessment_parsed = parsed
    if not assessment_parsed.get("recruitAndCourseId"):
        assessment_parsed = parse_url(getattr(page, "url", ""))
    assessment_enabled = getattr(config, "enableHomeworkApi", True) or getattr(
        config, "enableFormalExamApi", True
    )
    hike_info = parse_hike_course_url(course_url) or parse_hike_course_url(
        getattr(page, "url", "")
    )
    if assessment_parsed.get("recruitAndCourseId") and assessment_enabled:
        ctx.popups_enabled.clear()
        try:
            assessment_summary = await run_zhidao_assessment_stage(
                page, course_url, assessment_parsed, config, logger
            )
            exam_summary = (assessment_summary or {}).get("exam") or {}
            failed_count = int(exam_summary.get("failed", 0) or 0)
            if failed_count > 0:
                state.assessment_failed += failed_count
                logger.warn(
                    f"正式考试有 {failed_count} 场失败/未交卷, "
                    "请人工核对日志与浏览器页面.",
                    shift=True,
                )
            exam_details = exam_summary.get("details") or []
            if any(
                isinstance(d, dict) and d.get("ok") and not d.get("submitted")
                for d in exam_details
            ):
                state.exam_needs_manual_submit = True
        except Exception as exc:
            state.assessment_failed += 1
            logger.log_exception("知到作业/考试阶段失败.", exc)
        finally:
            ctx.popups_enabled.set()
    elif hike_info.get("courseId") and getattr(config, "enableHomeworkApi", True):
        ctx.popups_enabled.clear()
        try:
            await run_hike_assessment_stage(
                page, course_url, hike_info, config, logger
            )
        except Exception as exc:
            logger.log_exception("校内课作业阶段失败.", exc)
        finally:
            ctx.popups_enabled.set()
    elif state.is_quiz_only:
        if assessment_parsed.get("recruitAndCourseId"):
            logger.warn("当前知到作业与正式考试开关均已关闭，已跳过本课程做题检测.")
        elif hike_info.get("courseId"):
            logger.warn("当前作业开关已关闭，已跳过本课程校内课作业检测.")
        else:
            logger.info(
                "当前课程链接暂不支持自动作业/考试检测（无 recruitAndCourseId 或校内课 courseId），已跳过."
            )


async def _run_single_course(
    context,
    page,
    course_url: str,
    index: int,
    course_total: int,
    config,
    modules,
    ctx: RunContext,
    notifier,
    state: _RunState,
) -> bool:
    """执行单门课程全流程；返回 False 表示需要终止整个课程循环。"""
    logger.section(f"课程 {index}/{course_total}")
    logger.context(
        课程序号=f"{index}/{course_total}",
        课程索引=index,
        课程总数=course_total,
        课程地址=course_url,
    )
    course_url = await _prepare_course_page(
        context,
        page,
        course_url,
        config,
        modules,
        ctx,
        notifier,
        is_quiz_only=state.is_quiz_only,
    )
    parsed = parse_url(course_url)
    route = course_route(parsed, course_url)
    if route == "task":
        return await _handle_task_route(
            context, page, course_url, parsed, config, ctx, state
        )
    if route == "ai_smart":
        return await _handle_ai_smart_route(
            context, page, course_url, config, ctx, state
        )

    action = await _handle_catalog_playback(
        context, page, course_url, config, ctx, state
    )
    if action == "break":
        return False
    if action == "continue":
        return True
    await _dispatch_course_assessment(page, course_url, parsed, config, ctx, state)
    return True


async def _teardown_session_runtime(
    *,
    session,
    keeper: PlaywrightKeeper,
    page,
    context,
    on_new_page,
    quiz_tasks: set[asyncio.Task],
    tasks: list[asyncio.Task],
    monitor_task: asyncio.Task | None,
    window_hotkey,
    logged_in: bool,
    keep_browser: bool,
    keep_for_attention: bool,
    config,
    ctx: RunContext,
) -> None:
    """统一清理测验监听、后台协程、热键、Cookie 同步以及浏览器保留/关闭。"""
    global _retained_browser
    if context is not None and on_new_page is not None:
        remove_listener = getattr(context, "remove_listener", None)
        if callable(remove_listener):
            try:
                remove_listener("page", on_new_page)
            except Exception as exc:
                logger.debug(f"移除新标签页监听失败: {exc}")
    pending_quiz_tasks = list(quiz_tasks)
    for qtask in pending_quiz_tasks:
        qtask.cancel()
    for task in tasks:
        task.cancel()
    if monitor_task:
        monitor_task.cancel()
    await asyncio.gather(*tasks, *pending_quiz_tasks, return_exceptions=True)
    if monitor_task:
        await asyncio.gather(monitor_task, return_exceptions=True)
    if window_hotkey is not None:
        window_hotkey.unregister()
    if page is not None:
        try:
            clear_active_page(page)
        except Exception as exc:
            logger.debug(f"清理活动页面句柄失败: {exc}")
    if (
        context is not None
        and logged_in
        and page is not None
        and not page.is_closed()
        and not is_login_page(str(getattr(page, "url", "") or ""))
    ):
        try:
            await persist_login_cookies(context, ctx=ctx, logger=logger)
        except Exception as exc:
            logger.log_exception("刷新登录 Cookies 失败.", exc)
    if keep_browser:
        await close_retained_browser()
        detach_fn = getattr(session, "detach_fp_collector", None)
        if callable(detach_fn):
            detach_fn(clear_store=False)
        if keep_for_attention and page is not None and (
            should_hide_window(config) or is_window_hidden(page)
        ):
            try:
                await display_window(page)
            except Exception as exc:
                logger.debug(
                    f"恢复浏览器窗口显示失败: {logger.summarize_exception(exc)}"
                )
        keeper.keep_alive = True
        _retained_browser = (keeper, session)
        logger.info(
            "已保留浏览器窗口与当前考试页面供人工核对/提交（下次运行或退出软件时关闭）.",
            shift=True,
        )
    else:
        # 仅在连接用户自己的 Chrome 时恢复隐藏状态；托管 Playwright 窗口直接关闭以免闪现抢焦点
        if getattr(config, "attach_existing_chrome", False) and page is not None:
            try:
                if is_window_hidden(page):
                    await display_window(page)
                    logger.info("任务结束, 播放窗口已移回屏幕内.")
            except Exception as exc:
                logger.debug(f"恢复现有 Chrome 窗口显示失败: {exc}")
        await session.close()


async def _report_run_outcome(config, notifier, state: _RunState) -> bool:
    """汇总本轮运行结果并发送完成/告警通知。"""
    logger.section("任务结束")
    logger.event(
        "运行结果",
        正常退出=state.run_ok,
        全部完成=state.all_courses_complete and state.assessment_failed == 0,
        考试失败=state.assessment_failed,
    )
    logger.clear_context()
    if not state.run_ok:
        logger.warn("本轮因课时进度未确认而停止.", shift=True)
        await notifier.notify_error("本轮因课时进度未确认而停止，请查看运行日志。")
        return False
    if state.assessment_failed:
        config._critical_failure = True
        logger.event(
            "知到考试",
            状态="失败",
            名称="正式考试阶段",
            原因="存在失败/未交卷",
            失败场次=state.assessment_failed,
        )
        logger.warn(
            f"课程流程已结束, 但正式考试有 {state.assessment_failed} 场失败/未交卷; "
            "任务完成不代表考试已交卷, 请查看日志并在浏览器页面核对或手动提交.",
            shift=True,
        )
        logger.event(
            "人工介入",
            状态="需要",
            原因="正式考试有失败/未交卷, 请人工核对",
        )
        await notifier.notify_error(
            f"正式考试有 {state.assessment_failed} 场失败/未交卷，请查看日志并在浏览器中核对。"
        )
        return True
    if state.all_courses_complete:
        if state.is_quiz_only:
            logger.info("所有课程作业与考试检测完毕!")
            await notifier.notify_finish(
                f"所有课程（共 {len(config.course_urls)} 门）作业与考试检测完毕！"
            )
        elif state.is_review:
            logger.info("所有课程已复习完毕!")
            await notifier.notify_finish(
                f"所有课程（共 {len(config.course_urls)} 门）已复习完毕！"
            )
        else:
            logger.info("所有课程已学习完毕!")
            await notifier.notify_finish(
                f"所有课程（共 {len(config.course_urls)} 门）已学习完毕！"
            )
    else:
        logger.event(
            "达到课程时限", 时限分钟=config.limitMaxTime, 复习模式=state.is_review
        )
        if state.is_review:
            logger.info("本轮已按每门课程时限结束,复习任务已完成.", shift=True)
            await notifier.notify_finish(
                f"本轮复习已达到每门课程时长上限（{config.limitMaxTime:g} 分钟），习惯分任务已完成。"
            )
        else:
            logger.info("本轮已按每门课程时限结束,仍有课程未完成.", shift=True)
            await notifier.notify_finish(
                f"本轮已达到每门课程时长上限（{config.limitMaxTime:g} 分钟），仍有课程未学完。"
            )
    return True


async def _main_impl(
    config, notifier, cancel_event: threading.Event | None = None
) -> bool:
    global COOKIE_PATH
    if cancel_event is not None:
        config._cancel_event = cancel_event
    config._critical_failure = False
    COOKIE_PATH = get_runtime_path("data", "cookies.json")
    ctx = RunContext(
        cookie_path=COOKIE_PATH,
        cancel_event=_resolve_cancel_event(config),
    )
    quiz_page.llm.reset_cache()
    quiz_page.reset_zhidao_cooldown()
    proxy_value = getattr(config, "proxy", "")
    quiz_page.llm.set_proxy(proxy_value)
    set_captcha_proxy(proxy_value)

    is_quiz_only = getattr(config, "quizOnlyMode", False) is True
    is_review = (not is_quiz_only) and (getattr(config, "reviewMode", False) is True)
    state = _RunState(is_quiz_only=is_quiz_only, is_review=is_review)

    keep_browser_opt_in = bool(getattr(config, "_keep_browser_on_complete", False))
    keep_browser_on_exam_attention = bool(
        getattr(config, "_keep_browser_on_exam_attention", False)
    )
    modules = []
    if config.enableAutoCaptcha:
        logger.section("依赖检查")
        logger.info("正在检查验证码识别依赖...")
        modules = await asyncio.to_thread(installer.start, config)
        logger.info("验证码识别依赖已就绪!")

    logger.section("登录")
    keeper = PlaywrightKeeper(async_playwright)
    async with keeper as p:
        attach = bool(getattr(config, "attach_existing_chrome", False))
        cookies = None if attach else load_cookies(ctx.cookie_path)
        remember_login_cookies(cookies, ctx=ctx)
        if not attach:
            cookies = await maybe_qr_login(config, cookies, ctx=ctx, logger=logger)
        logger.event("本地凭证", 数量=len(cookies) if cookies else 0, 文件=ctx.cookie_path)
        session = await create_browser_session(p, config, cookies, logger)
        tasks: list[asyncio.Task] = []
        monitor_task = None
        window_hotkey = None
        page = None
        context = None
        logged_in = False
        quiz_tasks: set[asyncio.Task] = set()
        on_new_page = None
        keep_browser = False
        keep_for_attention = False
        try:
            page, context = session.page, session.context
            set_active_page(page, asyncio.get_running_loop())
            quiz_tasks, on_new_page = _attach_quiz_page_capture(context, config)
            login_by_cookie = await ensure_login(
                context, page, cookies, config, modules, ctx=ctx, logger=logger
            )
            logged_in = True
            logger.context(
                登录方式="Cookie"
                if login_by_cookie
                else ("学号" if getattr(config, "login_mode", "phone") == "student" else "账号")
            )
            if should_hide_window(config):
                await hide_window(page)
            elif getattr(config, "enableHideWindow", False) and attach:
                logger.info("已连接现有 Chrome，跳过隐藏浏览器窗口以免影响正常使用.")

            tasks, monitor_task, window_hotkey = _start_background_tasks(
                page, context, config, ctx, modules, notifier
            )
            if is_quiz_only and getattr(config, "reviewMode", False) is True:
                logger.warn(
                    "同时启用了做题模式与复习模式，优先按做题模式执行（跳过视频播放，仅检测作业与考试）.",
                    shift=True,
                )

            course_total = len(config.course_urls)
            for index, course_url in enumerate(config.course_urls, 1):
                should_continue = await _run_single_course(
                    context,
                    page,
                    course_url,
                    index,
                    course_total,
                    config,
                    modules,
                    ctx,
                    notifier,
                    state,
                )
                if not should_continue:
                    break

            shutdown_armed = bool(getattr(config, "shutdownOnComplete", False))
            exam_needs_attention = (
                state.assessment_failed > 0 or state.exam_needs_manual_submit
            )
            keep_for_attention = exam_needs_attention
            keep_browser = (
                state.run_ok
                and not shutdown_armed
                and (
                    keep_browser_opt_in
                    or (keep_browser_on_exam_attention and exam_needs_attention)
                )
            )
        finally:
            await _teardown_session_runtime(
                session=session,
                keeper=keeper,
                page=page,
                context=context,
                on_new_page=on_new_page,
                quiz_tasks=quiz_tasks,
                tasks=tasks,
                monitor_task=monitor_task,
                window_hotkey=window_hotkey,
                logged_in=logged_in,
                keep_browser=keep_browser,
                keep_for_attention=keep_for_attention,
                config=config,
                ctx=ctx,
            )

    return await _report_run_outcome(config, notifier, state)


def parse_args():
    parser = argparse.ArgumentParser(description="Autovisor")
    parser.add_argument("--config", default=None, help="配置文件路径(默认使用程序目录下的 config.ini)")
    parser.add_argument(
        "-c",
        "--course",
        nargs="+",
        metavar="URL",
        help="临时指定本轮要学习的课程播放页链接(覆盖 config.ini 中的 [course-url])",
    )
    parser.add_argument(
        "-s",
        "--speed",
        type=float,
        default=None,
        help="临时覆盖视频播放倍速(0.5–1.8)",
    )
    parser.add_argument(
        "-l",
        "--limit",
        type=float,
        default=None,
        help="临时覆盖每门课程刷课时长限制/分钟(0 表示不限制)",
    )
    parser.add_argument(
        "-r",
        "--review",
        action="store_true",
        help="启用复习模式(刷习惯分)：忽略已完成状态重播视频，设置时长上限时循环刷满",
    )
    parser.add_argument(
        "--quiz-only",
        action="store_true",
        help="启用做题模式：跳过课程视频与文档播放，只检测并完成作业、考试与知识点刷题",
    )
    parser.add_argument(
        "--proxy",
        default=None,
        metavar="URL",
        help="临时覆盖代理服务器地址(如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080)",
    )
    parser.add_argument(
        "--hide-window",
        action="store_true",
        help="临时开启隐藏浏览器窗口后台刷课",
    )
    parser.add_argument(
        "-q",
        "--qr-login",
        action="store_true",
        help="无有效 Cookie 时使用终端二维码扫码登录",
    )
    parser.add_argument(
        "--qr-terminal",
        action="store_true",
        help="在终端打印登录二维码(自动启用 --qr-login)",
    )
    parser.add_argument(
        "--qr-unicode",
        action="store_true",
        help="使用 Unicode 半块字符打印二维码(兼容无 ANSI 颜色终端)",
    )
    parser.add_argument(
        "--qr-save-dir",
        default=None,
        metavar="DIR",
        help="将登录二维码 PNG 保存到指定目录",
    )
    parser.add_argument(
        "-f",
        "--fetch-courses",
        action="store_true",
        help="登录后自动拉取账号下所有课程清单并导出至 data/courses.json",
    )
    parser.add_argument(
        "--write-config",
        action="store_true",
        help="配合 --fetch-courses 使用，将拉取到的新课程链接自动追加到 config.ini",
    )
    parser.add_argument(
        "--test-notify",
        action="store_true",
        help="测试消息推送通知配置是否可用（Windows / ServerChan / Qmsg / Bark / Telegram）",
    )
    parser.add_argument(
        "-d",
        "--debug",
        action="store_true",
        help="在终端同步输出 DEBUG 级调试日志",
    )
    parser.add_argument(
        "--check-browser",
        action="store_true",
        help="只检查 Chrome 启动和智慧树登录状态",
    )
    parser.add_argument(
        "--check-course",
        metavar="URL",
        help="阻止进度上报和自动播放,只检查课程目录选择器",
    )
    parser.add_argument(
        "--import-cookies",
        metavar="PATH",
        help="从 Requests CookieJar JSON 安全导入未过期的智慧树 Cookie",
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="清理本地题库缓存（SQLite 与兼容 JSON 快照）",
    )
    parser.add_argument(
        "--login-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="等待登录完成超时时间/秒(0 表示不限制, 非交互模式默认 120 秒)",
    )
    return parser.parse_args()


def _handle_post_run_shutdown(config) -> None:
    """任务成功完成后按配置触发延迟关机；存在正式考试关键失败时自动跳过。"""
    if getattr(config, "_critical_failure", False):
        logger.warn(
            "检测到正式考试关键失败，已自动跳过任务完成后的自动关机，请人工核对考试状态。",
            shift=True,
        )
        return
    from modules.shutdown import ShutdownManager

    mgr = ShutdownManager()
    try:
        mgr.schedule(1)
        logger.warn(
            f"学习任务已结束，系统将在 {mgr.delay} 秒后自动关机（Windows 可运行 shutdown /a 取消）。",
            shift=True,
        )
    except Exception as exc:
        logger.error(f"自动关机启动失败: {exc}", shift=True)


def cli() -> int:
    global logger
    args = parse_args()
    print_banner()
    logger = Logger()
    if args.debug:
        logger.console_debug = True
    exit_code = 0
    notifier = None
    try:
        logger.section("初始化")
        logger.info("程序启动中...")
        log_runtime_environment(
            logger,
            run_mode="打包" if getattr(sys, "frozen", False) else "源码",
            include_argv=True,
        )
        installer.validate_python_version()
        base_dir = (
            os.path.dirname(sys.executable)
            if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__))
        )
        default_config_name = "config.macos.ini" if sys.platform == "darwin" else "config.ini"
        config_path = args.config or os.path.join(base_dir, default_config_name)
        mirrors_path = os.path.join(base_dir, "data", "mirrors.json")
        # 启动即补齐缺失的配置文件(只创建不覆盖), 个人配置不会被提交到仓库
        created_files = ensure_config_files(config_path)
        for path in created_files:
            logger.info(f"已生成默认配置文件: {path}", shift=True)
        if config_path in created_files and not (
            args.course
            or args.fetch_courses
            or args.test_notify
            or args.import_cookies
            or args.clear_cache
        ):
            logger.warn("配置文件为默认模板, 请填写课程链接([course-url])后重新运行.", shift=True)
            return 0
        config = Config(config_path, mirrors_path)
        logger.configure_from_config(config)
        config.apply_cli_overrides(args)
        if (
            config.login_timeout_seconds is None
            and not os.environ.get("AUTOVISOR_LOGIN_TIMEOUT", "").strip()
            and not _stdin_is_tty()
        ):
            config.login_timeout_seconds = 120.0
        notifier = Notifier.from_config(config, logger=logger)
        updater.check_for_update(logger, proxy=config.proxy)
        logger.context(配置文件=config_path)
        quiz_page.llm.reset_cache()
        proxy_value = getattr(config, "proxy", "")
        quiz_page.llm.set_proxy(proxy_value)
        set_captcha_proxy(proxy_value)
        log_runtime_config(
            logger,
            config,
            configured_channels=",".join(notifier.configured_channels()) or "未配置",
            llm_module=quiz_page.llm,
        )
        if args.test_notify:
            if not notifier.enabled:
                logger.warn("未配置可用的通知服务，请先在 [notification] 段填写 provider 及对应参数。", shift=True)
                return 2
            results = notifier.send(
                "Autovisor GUI 推送测试",
                "这是一条来自 Autovisor GUI 的测试通知，推送渠道工作正常。",
            )
            all_ok = all(ok for ok, _ in results.values())
            for channel, (ok, detail) in results.items():
                if ok:
                    logger.info(f"推送测试成功 ({channel}): {detail}", shift=True)
                else:
                    logger.error(f"推送测试失败 ({channel}): {detail}", shift=True)
            return 0 if all_ok else 1
        if args.import_cookies:
            from modules.utils import import_zhihuishu_cookies

            count = import_zhihuishu_cookies(args.import_cookies, COOKIE_PATH)
            logger.info(f"已安全导入 {count} 条智慧树 Cookie.", shift=True)
            return 0
        if args.clear_cache:
            counts = AiQuestionStore().clear()
            logger.info(
                f"已清理本地题库缓存: 知到题 {counts['zhidao_questions']} 条, "
                f"AI 题 {counts['ai_questions']} 条, 快照文件 {counts['json_files']} 个.",
                shift=True,
            )
            return 0
        if args.fetch_courses:
            return asyncio.run(run_fetch_courses(config, write_config=args.write_config))
        if args.check_browser:
            return asyncio.run(check_browser(config, logger, COOKIE_PATH))
        if args.check_course:
            return asyncio.run(
                check_course(args.check_course, config, logger, COOKIE_PATH)
            )
        if not config.course_urls:
            logger.error("未检测到有效网址或不支持此类网页,请检查配置文件! (可用 --fetch-courses 自动拉取课程列表)")
            return 2
        if not config.qr_login:
            ensure_credentials(config, logger=logger)
        config._critical_failure = False
        if not asyncio.run(main(config)):
            exit_code = 1
        elif config.shutdownOnComplete:
            _handle_post_run_shutdown(config)
    except TargetClosedError as exc:
        if "BrowserType.launch" in repr(exc):
            logger.log_exception("浏览器相关流程异常结束.", exc)
            logger.error("浏览器启动失败,请检查 Chrome 或 CDP 配置!")
        else:
            logger.debug(f"浏览器关闭结束运行: {logger.summarize_exception(exc)}")
        exit_code = 1
    except ConfigError as exc:
        logger.error(f"配置文件无效: {exc}", shift=True)
        logger.info("请完整解压发行包，并确保 config.ini 与 Autovisor.exe 位于同一目录。")
        exit_code = 1
    except Exception as exc:
        logger.log_exception("程序运行时出现未处理异常.", exc, shift=True)
        if isinstance(exc, KeyError):
            logger.error("配置文件错误!")
        elif isinstance(exc, FileNotFoundError):
            logger.error(f"依赖文件缺失: {exc.filename},请重新安装程序!")
        elif isinstance(exc, UnicodeDecodeError):
            logger.error("配置文件编码错误,保存时请选择UTF-8或GBK编码!")
        elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            logger.error(f"登录或运行超时: {exc}")
        else:
            logger.error("系统出错,请检查后重新启动!")
        if notifier is not None:
            notifier.notify_error_sync(f"程序运行时出现异常：{type(exc).__name__}: {exc}")
        exit_code = 1
    finally:
        if notifier is not None:
            close_fn = getattr(notifier, "close", None)
            if callable(close_fn):
                close_fn()
        logger.save()
        if getattr(sys, "frozen", False) and _stdin_is_tty():
            try:
                input("程序已结束,按Enter退出...")
            except EOFError:
                # 非交互式运行(重定向/自动化)时 stdin 可能已关闭, 不应视作异常
                pass
    return exit_code


if __name__ == "__main__":
    sys.exit(cli())
