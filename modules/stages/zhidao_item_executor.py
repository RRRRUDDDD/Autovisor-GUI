# encoding=utf-8
"""知到作业与正式考试单项执行器（含人机验证重试、视觉补答兜底与结果统计归档）。"""
from __future__ import annotations

import asyncio
import threading

from playwright.async_api import Page, TimeoutError

from modules import homework, quiz_page
from modules.runtime_bootstrap import sync_zhs_client_cookies
from modules.stages.zhidao_exam_verification import _refresh_exam_page_after_api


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
    sync_cookies_fn=None,
):
    """在线程中执行知到接口调用; 若触发人机验证则在浏览器中处理后重试一次."""
    from modules.zhs_api import CaptchaRequiredError

    sync_fn = sync_cookies_fn or sync_zhs_client_cookies
    last_error = None
    for attempt in range(2):
        try:
            return await asyncio.to_thread(run_fn)
        except asyncio.CancelledError:
            if cancel_event is not None:
                cancel_event.set()
            raise
        except CaptchaRequiredError as exc:
            last_error = exc
            if not getattr(exc, "retryable", True):
                logger.warn(
                    f"「{label}」交卷阶段触发人机验证, 已中止重试以防重复交卷, 请手动核对交卷状态: {exc}"
                )
                break
            logger.warn(f"「{label}」触发人机验证: {exc}")
            if attempt == 0:
                if captcha_url and getattr(page, "goto", None):
                    try:
                        await page.goto(
                            captcha_url, wait_until="domcontentloaded", timeout=30000
                        )
                    except Exception as nav_exc:
                        logger.debug(f"打开验证页失败: {nav_exc}")
                if await homework._settle_captcha(page, config):
                    try:
                        sync_fn(client, await page.context.cookies())
                    except Exception as sync_exc:
                        logger.debug(f"人机验证后同步 Cookie 失败: {sync_exc}")
                    logger.info(f"「{label}」人机验证已通过, 重试接口作答...")
                    continue
            break
    raise last_error


async def _run_vision_fallback_on_url(
    page: Page,
    url: str,
    config,
    logger,
    *,
    label: str,
    api_answered_text: bool = False,
) -> dict:
    """作业/考试含图片题时导航到直达页, 跳过已跑过的 API 阶段直接用视觉模型补答."""
    if not quiz_page.llm.vision_enabled():
        logger.warn(
            f"「{label}」含图片题, 但未配置视觉模型, 无法识别图片题干. "
            "请在设置的大模型卡片填写支持读图的「视觉模型」, 已跳过图片题."
        )
        return {"skipped": True, "reason": "no_vision_model"}
    logger.info(f"「{label}」含图片题, 正在打开答题页使用视觉模型补答...")
    prev_base = str(getattr(page, "url", "") or "").split("#", 1)[0]
    target_base = str(url or "").split("#", 1)[0]
    same_document = bool(prev_base and target_base and prev_base == target_base)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        if same_document and callable(getattr(page, "reload", None)):
            await page.reload(wait_until="domcontentloaded", timeout=30000)
    except TimeoutError:
        logger.warn(f"「{label}」答题页加载较慢, 继续等待题目渲染...")
    await page.wait_for_timeout(1500)
    return await homework.auto_answer_homework(
        page,
        config=config,
        skip_api=True,
        api_answered_text=api_answered_text,
    )


async def _handle_exam_vision_unsupported(
    page: Page,
    logger,
    summary_bucket: dict,
    *,
    idx: int,
    total_count: int,
    event_name: str,
    item_name: str,
    item_url: str,
    stats: dict,
    refresh_exam_page_fn,
) -> None:
    image_count = int(stats.get("image_questions", 0) or 0)
    answered = int(stats.get("answered", 0) or 0)
    summary_bucket["failed"] += 1
    summary_bucket["details"].append(
        {
            "name": item_name,
            "ok": False,
            "answered": answered,
            "submitted": False,
            "reason": "exam_image_questions_unsupported",
        }
    )
    logger.warn(
        f"[{idx}/{total_count}] 考试「{item_name}」含 {image_count} 道图片题, "
        "当前版本正式考试不支持自动视觉作答; 已保存文本题答案, "
        "请手动完成图片题后点击“提交考试”并核对是否交卷.",
        shift=True,
    )
    logger.event(
        event_name,
        状态="失败",
        名称=item_name,
        序号=f"{idx}/{total_count}",
        作答=answered,
        已交卷=False,
        原因="正式考试图片题暂不支持自动作答",
    )
    await refresh_exam_page_fn(page, logger, item_url)


def _handle_zero_answered_item(
    summary_bucket: dict,
    logger,
    *,
    idx: int,
    total_count: int,
    item_kind: str,
    event_name: str,
    item_name: str,
    vision_stats: dict | None,
) -> None:
    if isinstance(vision_stats, dict) and vision_stats.get("skipped"):
        summary_bucket["skipped"] += 1
        summary_bucket["details"].append(
            {
                "name": item_name,
                "skipped": True,
                "reason": vision_stats.get("reason", "no_vision_model"),
            }
        )
        return
    fail_cnt = int((vision_stats or {}).get("fail", 0) or 0)
    if fail_cnt > 0:
        summary_bucket["failed"] += 1
        summary_bucket["details"].append(
            {"name": item_name, "ok": False, "reason": "vision_failed"}
        )
        logger.warn(
            f"[{idx}/{total_count}] {item_kind}「{item_name}」视觉补答失败 "
            f"(失败 {fail_cnt} 题)."
        )
        logger.event(
            event_name,
            状态="失败",
            名称=item_name,
            序号=f"{idx}/{total_count}",
            原因="vision_failed",
        )
        return
    summary_bucket["skipped"] += 1
    summary_bucket["details"].append(
        {"name": item_name, "skipped": True, "reason": "no_questions"}
    )


async def _handle_auto_submit_failure(
    page: Page,
    logger,
    summary_bucket: dict,
    *,
    idx: int,
    total_count: int,
    event_name: str,
    item_name: str,
    item_url: str,
    answered: int,
    refresh_exam_page_fn,
) -> None:
    summary_bucket["failed"] += 1
    summary_bucket["details"].append(
        {
            "name": item_name,
            "ok": False,
            "answered": answered,
            "submitted": False,
            "reason": "auto_submit_failed",
        }
    )
    logger.warn(
        f"[{idx}/{total_count}] 考试「{item_name}」答案已保存但自动交卷失败, "
        "请刷新页面后手动点击“提交考试”并核对是否交卷."
    )
    logger.event(
        event_name,
        状态="失败",
        名称=item_name,
        序号=f"{idx}/{total_count}",
        作答=answered,
        已交卷=False,
        原因="自动交卷失败",
    )
    await refresh_exam_page_fn(page, logger, item_url)


def _record_item_success(
    summary_bucket: dict,
    logger,
    *,
    idx: int,
    total_count: int,
    item_kind: str,
    event_name: str,
    item_name: str,
    answered: int,
    submitted: bool,
    stats: dict,
    include_score: bool,
) -> None:
    summary_bucket["done"] += 1
    detail: dict = {
        "name": item_name,
        "ok": True,
        "answered": answered,
        "submitted": submitted,
        "needs_vision": bool(stats.get("needs_vision")),
    }
    if include_score:
        detail["score"] = stats.get("score")
    summary_bucket["details"].append(detail)

    if include_score:
        logger.info(
            f"[{idx}/{total_count}] {item_kind}「{item_name}」完成: "
            f"作答 {answered} 题, 已提交={submitted}, 得分={stats.get('score')}"
        )
        logger.event(
            event_name,
            状态="完成",
            名称=item_name,
            序号=f"{idx}/{total_count}",
            作答=answered,
            已交卷=submitted,
            得分=stats.get("score"),
        )
    else:
        logger.info(
            f"[{idx}/{total_count}] {item_kind}「{item_name}」完成: "
            f"作答 {answered} 题, 已交卷={submitted}"
        )
        logger.event(
            event_name,
            状态="完成",
            名称=item_name,
            序号=f"{idx}/{total_count}",
            作答=answered,
            已交卷=submitted,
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
    run_with_captcha_fn=None,
    vision_fallback_fn=None,
    refresh_exam_page_fn=None,
) -> None:
    """统一执行单份知到作业或正式考试的接口作答、视觉兜底与统计归档。"""
    captcha_runner = run_with_captcha_fn or _run_zhidao_with_captcha
    vision_runner = vision_fallback_fn or _run_vision_fallback_on_url
    refresh_runner = refresh_exam_page_fn or _refresh_exam_page_after_api

    logger.info(start_log)
    logger.event(
        event_name,
        状态="开始",
        名称=item_name,
        序号=f"{idx}/{total_count}",
    )
    if item_kind == "考试":
        logger.info(
            "正式考试答案通过接口保存, 页面进度不会实时刷新; "
            "完成/交卷后会自动刷新答题页显示最新状态."
        )
    try:
        stats = await captcha_runner(
            page,
            client,
            config,
            logger,
            label=item_name,
            captcha_url=item_url,
            run_fn=run_fn,
            cancel_event=cancel_event,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        summary_bucket["failed"] += 1
        summary_bucket["details"].append(
            {"name": item_name, "ok": False, "error": str(exc)}
        )
        logger.warn(f"[{idx}/{total_count}] {item_kind}「{item_name}」作答失败: {exc}")
        logger.event(
            event_name,
            状态="失败",
            名称=item_name,
            序号=f"{idx}/{total_count}",
            错误=logger.summarize_exception(exc),
        )
        return

    if check_locked and stats.get("skipped"):
        summary_bucket["skipped"] += 1
        summary_bucket["details"].append(
            {"name": item_name, "skipped": True, "reason": "locked"}
        )
        return

    if cancel_event is not None and cancel_event.is_set():
        logger.info("收到停止信号, 中止后续作业/考试处理.")
        raise asyncio.CancelledError()

    if item_kind == "考试" and stats.get("needs_vision"):
        await _handle_exam_vision_unsupported(
            page,
            logger,
            summary_bucket,
            idx=idx,
            total_count=total_count,
            event_name=event_name,
            item_name=item_name,
            item_url=item_url,
            stats=stats,
            refresh_exam_page_fn=refresh_runner,
        )
        return

    vision_stats = None
    if stats.get("needs_vision") and item_kind != "考试":
        vision_stats = await vision_runner(
            page,
            item_url,
            config,
            logger,
            label=item_name,
            api_answered_text=int(stats.get("answered", 0) or 0) > 0,
        )
        stats["vision"] = vision_stats

    answered = int(stats.get("answered", 0) or 0)
    if isinstance(vision_stats, dict) and not vision_stats.get("skipped"):
        answered += int(vision_stats.get("ok", 0) or 0) + int(
            vision_stats.get("fill", 0) or 0
        )

    if answered == 0:
        _handle_zero_answered_item(
            summary_bucket,
            logger,
            idx=idx,
            total_count=total_count,
            item_kind=item_kind,
            event_name=event_name,
            item_name=item_name,
            vision_stats=vision_stats,
        )
        return

    submitted = bool(stats.get("submitted")) or bool(
        isinstance(vision_stats, dict) and vision_stats.get("submitted")
    )
    auto_submit_expected = (
        item_kind == "考试"
        and bool(stats.get("auto_submit"))
        and not bool(stats.get("needs_vision"))
    )
    if auto_submit_expected and not submitted:
        await _handle_auto_submit_failure(
            page,
            logger,
            summary_bucket,
            idx=idx,
            total_count=total_count,
            event_name=event_name,
            item_name=item_name,
            item_url=item_url,
            answered=answered,
            refresh_exam_page_fn=refresh_runner,
        )
        return

    _record_item_success(
        summary_bucket,
        logger,
        idx=idx,
        total_count=total_count,
        item_kind=item_kind,
        event_name=event_name,
        item_name=item_name,
        answered=answered,
        submitted=submitted,
        stats=stats,
        include_score=include_score,
    )
    if item_kind == "考试":
        await refresh_runner(page, logger, item_url)
