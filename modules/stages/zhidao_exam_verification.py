# encoding=utf-8
"""知到正式考试页面识别、时间窗口校验、人工验证等待与接口作答后页面刷新。"""
from __future__ import annotations

import asyncio
import threading
import time
from urllib.parse import unquote

from playwright.async_api import Page, TimeoutError

from modules.zhidao_homework_api import check_time_window

EXAM_MANUAL_CAPTCHA_TIMEOUT = 20 * 60
EXAM_PAGE_OPEN_TIMEOUT_MS = 12_000
EXAM_MODAL_WAIT_SECONDS = 45.0
EXAM_MODAL_RETRY_SECONDS = 10.0

_EXAM_SKIP_DIALOG_HINTS = (
    "尚未开始",
    "请耐心等待",
    "考试已结束",
    "已截止",
    "进度未达到",
    "未达到要求",
    "已上交",
    "不可查看",
    "机会已经用光",
)
_EXAM_ERROR_DIALOG_HINTS = ("数据获取异常", "刷新重试", "网络异常")


def resolve_exam_window(exam: dict, *, now=None) -> tuple[bool, str, str]:
    """按考试开放/截止时间判断是否处于可作答的考试时间，返回 (是否可考, 原因, 开放时间)."""
    raw = exam.get("raw") if isinstance(exam.get("raw"), dict) else {}
    start_text = str(exam.get("startTime") or raw.get("startTime") or "")
    end_text = exam.get("endDate") or raw.get("endDate")
    in_window, reason = check_time_window(start_text, end_text, now=now)
    return in_window, reason, start_text


def _exam_page_is_answering(url: str) -> bool:
    low = str(url or "").lower()
    return "/webexamlist/doexamination/" in low or "/webexamlist/doexam/" in low


def _exam_page_identity(url: str) -> dict:
    """解析考试答题页 URL 中的 recruitId/stuExamId/examId/courseId/schoolId."""
    text = str(url or "")
    low = text.lower()
    marker = ""
    for candidate in ("/webexamlist/doexamination/", "/webexamlist/doexam/"):
        if candidate in low:
            marker = candidate
            break
    if not marker:
        return {}
    rest = text[low.find(marker) + len(marker) :]
    rest = rest.split("?", 1)[0].split("#", 1)[0]
    parts = [unquote(part) for part in rest.split("/") if part]
    return {
        "parts": parts,
        "recruitId": parts[0] if len(parts) > 0 else "",
        "studentExamId": parts[1] if len(parts) > 1 else "",
        "examId": parts[2] if len(parts) > 2 else "",
        "courseId": parts[3] if len(parts) > 3 else "",
        "schoolId": parts[4] if len(parts) > 4 else "",
    }


def _exam_page_matches_exam(url: str, exam: dict) -> bool:
    """只接受与本场考试 examId/stuExamId 匹配的答题页, 避免误用上一场/上一门课的残留页."""
    info = _exam_page_identity(url)
    if not info:
        return False
    exam_id = str(exam.get("examId") or "")
    student_exam_id = str(exam.get("studentExamId") or "")
    if exam_id and student_exam_id:
        return (
            info.get("examId") == exam_id
            and info.get("studentExamId") == student_exam_id
        )
    if student_exam_id:
        return info.get("studentExamId") == student_exam_id
    if exam_id:
        return info.get("examId") == exam_id
    return False


def _exam_page_matches_url(url: str, target_url: str) -> bool:
    target = _exam_page_identity(target_url)
    if not target:
        return False
    return _exam_page_matches_exam(
        url,
        {
            "examId": target.get("examId", ""),
            "studentExamId": target.get("studentExamId", ""),
        },
    )


def _exam_page_is_list(url: str) -> bool:
    low = str(url or "").lower()
    if _exam_page_is_answering(low) or "/webexamlist/dohomework" in low:
        return False
    return "stuexamweb.html" in low or "/webexamlist" in low


def _iter_context_pages(page):
    try:
        pages = list(getattr(getattr(page, "context", None), "pages", None) or [])
    except Exception:
        pages = []
    if page not in pages:
        pages.insert(0, page)
    return pages


def _has_matching_exam_page(page, exam: dict) -> bool:
    return any(
        _exam_page_matches_exam(str(getattr(candidate, "url", "") or ""), exam)
        for candidate in _iter_context_pages(page)
    )


def _is_page_closed(page) -> bool:
    is_closed_fn = getattr(page, "is_closed", None)
    if callable(is_closed_fn):
        try:
            return bool(is_closed_fn())
        except Exception:
            return True
    return False


async def _exam_dialog_visible(exam_page) -> bool:
    try:
        return bool(
            await exam_page.evaluate(
                """() => {
                    const visible = (el) => {
                        if (!el) return false;
                        const rect = el.getBoundingClientRect();
                        const style = getComputedStyle(el);
                        return rect.width > 0 && rect.height > 0
                            && style.display !== 'none' && style.visibility !== 'hidden';
                    };
                    // 只把真正的验证码弹窗当作 captcha; FacePrompt 也复用了 #doExamDialog,
                    // 但它没有 #confirmTest / #loginStuCodeCheckCode, 应走“其他前置弹窗”分支。
                    return Boolean(
                        visible(document.querySelector('#confirmTest'))
                        || visible(document.querySelector('#loginStuCodeCheckCode'))
                    );
                }"""
            )
        )
    except Exception:
        return False


async def _exam_list_contains_target(exam_page, exam_name: str) -> bool:
    if not exam_name:
        return True
    try:
        return bool(
            await exam_page.evaluate(
                """(examName) => {
                    const norm = (s) => String(s || '').replace(/\\s+/g, '').trim();
                    const target = norm(examName);
                    if (!target) return true;
                    const visible = (el) => {
                        if (!el) return false;
                        const rect = el.getBoundingClientRect();
                        const style = getComputedStyle(el);
                        return rect.width > 0 && rect.height > 0
                            && style.display !== 'none' && style.visibility !== 'hidden';
                    };
                    const cards = [...document.querySelectorAll('.examItemWrap')].filter(visible);
                    const titlesOf = (card) => [...card.querySelectorAll('.course_ewname, .course_ewnameNew')]
                        .map((el) => norm(el.innerText))
                        .filter(Boolean);
                    if (cards.length) {
                        return cards.some((card) => titlesOf(card).includes(target));
                    }
                    return [...document.querySelectorAll('.course_ewname, .course_ewnameNew')]
                        .some((el) => norm(el.innerText) === target);
                }""",
                exam_name,
            )
        )
    except Exception:
        return False


async def _open_exam_list_page(
    page, logger, exam_name: str = "", course_url: str = ""
):
    """定位或打开知到考试列表页; 找不到可见入口或打不开时立即返回 None。"""
    current_url = str(getattr(page, "url", "") or "")
    if _exam_page_is_list(current_url) and await _exam_list_contains_target(
        page, exam_name
    ):
        return page
    if course_url:
        try:
            current_base = current_url.split("#", 1)[0].rstrip("/")
            course_base = str(course_url).split("#", 1)[0].rstrip("/")
            if not current_base or current_base != course_base:
                await page.goto(
                    course_url, wait_until="domcontentloaded", timeout=30000
                )
                await page.wait_for_timeout(1500)
        except Exception as exc:
            logger.debug(f"恢复课程页失败: {exc}")
    context = getattr(page, "context", None)
    expect_page = getattr(context, "expect_page", None)
    if not callable(expect_page):
        return None
    try:
        has_link = await page.evaluate(
            """() => {
                const visible = (el) => {
                    if (!el) return false;
                    const rect = el.getBoundingClientRect();
                    const style = getComputedStyle(el);
                    return rect.width > 0 && rect.height > 0
                        && style.display !== 'none' && style.visibility !== 'hidden';
                };
                return [...document.querySelectorAll('a')]
                    .some((a) => visible(a) && (a.innerText || '').trim().includes('作业考试'));
            }"""
        )
    except Exception as exc:
        logger.debug(f"检测“作业考试”入口失败: {exc}")
        return None
    if not has_link:
        logger.warn("未在当前页面找到可见的“作业考试”入口，无法打开考试列表.")
        return None
    try:
        async with expect_page(timeout=EXAM_PAGE_OPEN_TIMEOUT_MS) as page_info:
            clicked = await page.evaluate(
                """() => {
                    const visible = (el) => {
                        if (!el) return false;
                        const rect = el.getBoundingClientRect();
                        const style = getComputedStyle(el);
                        return rect.width > 0 && rect.height > 0
                            && style.display !== 'none' && style.visibility !== 'hidden';
                    };
                    const links = [...document.querySelectorAll('a')]
                        .filter((a) => visible(a) && (a.innerText || '').trim().includes('作业考试'));
                    if (!links.length) return false;
                    links[0].click();
                    return true;
                }"""
            )
            if not clicked:
                raise LookupError("exam_list_link_missing")
        new_page = await page_info.value
        await new_page.wait_for_load_state("domcontentloaded", timeout=30000)
        return new_page
    except LookupError:
        logger.warn("未在当前页面找到可见的“作业考试”入口，无法打开考试列表.")
        return None
    except Exception as exc:
        logger.debug(f"打开考试列表页失败: {exc}")
        return None


async def _click_exam_entry_button(exam_page, exam_name: str, logger) -> bool:
    if await _exam_dialog_visible(exam_page):
        return True
    if not exam_name:
        return False
    try:
        clicked = await exam_page.evaluate(
            """(examName) => {
                const norm = (s) => String(s || '').replace(/\\s+/g, '').trim();
                const target = norm(examName);
                if (!target) return false;
                const visible = (el) => {
                    if (!el) return false;
                    const rect = el.getBoundingClientRect();
                    const style = getComputedStyle(el);
                    return rect.width > 0 && rect.height > 0
                        && style.display !== 'none' && style.visibility !== 'hidden';
                };
                const buttonOf = (root) => {
                    const spans = [...root.querySelectorAll('span.themeBg')]
                        .filter((el) => visible(el) && ['继续答题', '开始答题'].includes((el.innerText || '').trim()));
                    if (spans.length) return spans[0];
                    const others = [...root.querySelectorAll('a, button')]
                        .filter((el) => visible(el) && ['继续答题', '开始答题'].includes((el.innerText || '').trim()));
                    return others[0] || null;
                };
                const cards = [...document.querySelectorAll('.examItemWrap')].filter(visible);
                if (cards.length) {
                    const titleOf = (card) => {
                        const el = card.querySelector('.course_ewname, .course_ewnameNew');
                        return el ? norm(el.innerText) : '';
                    };
                    const matches = cards.filter((card) => titleOf(card) === target);
                    if (matches.length !== 1) return false;
                    const btn = buttonOf(matches[0]);
                    if (!btn) return false;
                    btn.click();
                    return true;
                }
                const visibleButtons = (selector) => [...document.querySelectorAll(selector)]
                    .filter((el) => visible(el) && ['继续答题', '开始答题'].includes((el.innerText || '').trim()));
                const spans = visibleButtons('span.themeBg');
                const buttons = spans.length ? spans : visibleButtons('a, button');
                const exact = buttons.filter((btn) => {
                    let node = btn;
                    for (let i = 0; i < 7 && node; i += 1, node = node.parentElement) {
                        const titles = [...node.querySelectorAll('.course_ewname, .course_ewnameNew')];
                        if (titles.length === 1) return norm(titles[0].innerText) === target;
                        if (titles.length > 1) return false;
                    }
                    return false;
                });
                if (exact.length === 1) {
                    exact[0].click();
                    return true;
                }
                return false;
            }""",
            exam_name,
        )
        return bool(clicked)
    except Exception as exc:
        logger.debug(f"点击考试入口失败: {exc}")
        return False


async def _visible_exam_dialogs(exam_page) -> list[dict]:
    """返回页面上可见的 el-dialog / el-message-box 文本, 用于识别验证码之外的前置弹窗."""
    try:
        dialogs = await exam_page.evaluate(
            """() => {
                const visible = (el) => {
                    if (!el) return false;
                    const rect = el.getBoundingClientRect();
                    const style = getComputedStyle(el);
                    return rect.width > 0 && rect.height > 0
                        && style.display !== 'none' && style.visibility !== 'hidden';
                };
                const out = [];
                for (const el of document.querySelectorAll('.el-dialog__wrapper, .el-message-box__wrapper')) {
                    if (!visible(el)) continue;
                    const text = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (text) out.push({cls: String(el.className || '').slice(0, 120), text: text.slice(0, 300)});
                }
                return out;
            }"""
        )
        return [item for item in (dialogs or []) if isinstance(item, dict)]
    except Exception:
        return []


async def _click_dialog_primary(exam_page) -> bool:
    """点击当前可见提示框的确认/确定按钮 (仅用于接口异常提示后的重试)."""
    try:
        return bool(
            await exam_page.evaluate(
                """() => {
                    const visible = (el) => {
                        if (!el) return false;
                        const rect = el.getBoundingClientRect();
                        const style = getComputedStyle(el);
                        return rect.width > 0 && rect.height > 0
                            && style.display !== 'none' && style.visibility !== 'hidden';
                    };
                    const boxes = [...document.querySelectorAll('.el-message-box__wrapper')].filter(visible);
                    for (const box of boxes) {
                        const buttons = [...box.querySelectorAll('.el-message-box__btns .el-button')]
                            .filter(visible);
                        const primary = buttons.find((b) =>
                            String(b.className || '').includes('el-button--primary')
                        ) || buttons[buttons.length - 1];
                        if (primary) { primary.click(); return true; }
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return False


async def _exam_page_diagnostics(exam_page) -> dict:
    try:
        return await exam_page.evaluate(
            """() => {
                const visible = (el) => {
                    if (!el) return false;
                    const rect = el.getBoundingClientRect();
                    const style = getComputedStyle(el);
                    return rect.width > 0 && rect.height > 0
                        && style.display !== 'none' && style.visibility !== 'hidden';
                };
                return {
                    url: location.href,
                    dialogs: [...document.querySelectorAll('.el-dialog__wrapper, .el-message-box__wrapper')]
                        .filter(visible)
                        .map((el) => (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 160)),
                    buttons: [...document.querySelectorAll('span.themeBg, a, button')]
                        .filter(visible)
                        .map((el) => (el.innerText || '').trim())
                        .filter(Boolean)
                        .slice(0, 20),
                    text: (document.body.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300),
                };
            }"""
        )
    except Exception as exc:
        return {"error": str(exc)}


async def _bring_exam_page_to_front(exam_page, page: Page, config, logger) -> None:
    """将考试列表页恢复显示或前置，方便用户手动完成验证。"""
    from modules.window_control import (
        display_window,
        is_window_hidden,
        should_hide_window,
    )

    try:
        if should_hide_window(config) or is_window_hidden(exam_page) or is_window_hidden(page):
            await display_window(exam_page)
        else:
            bring_to_front = getattr(exam_page, "bring_to_front", None)
            if callable(bring_to_front):
                await bring_to_front()
    except Exception as exc:
        logger.debug(f"前置考试浏览器窗口失败: {exc}")


async def _wait_for_exam_captcha_dialog(
    page: Page,
    exam_page,
    exam: dict,
    exam_name: str,
    logger,
    *,
    cancel_event: threading.Event | None = None,
) -> str:
    """点击考试入口并等待验证码弹窗出现，返回 'entered' / 'dialog_visible' / 'aborted'。"""
    manual_precheck_prompted = False
    modal_deadline = time.monotonic() + EXAM_MODAL_WAIT_SECONDS
    wait_after_click_until = 0.0

    while time.monotonic() < modal_deadline:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError()
        if _has_matching_exam_page(page, exam):
            return "entered"
        if _is_page_closed(exam_page):
            logger.warn(f"「{exam_name}」考试列表页或浏览器已关闭, 停止等待人工验证.")
            return "aborted"
        if await _exam_dialog_visible(exam_page):
            return "dialog_visible"

        dialogs = await _visible_exam_dialogs(exam_page)
        if dialogs:
            text = " ".join(str(item.get("text") or "") for item in dialogs)
            if any(hint in text for hint in _EXAM_SKIP_DIALOG_HINTS):
                logger.warn(f"考试入口提示: {text[:160]}")
                return "aborted"
            if any(hint in text for hint in _EXAM_ERROR_DIALOG_HINTS):
                logger.warn(f"考试入口接口异常提示: {text[:120]}; 关闭提示后重试.")
                await _click_dialog_primary(exam_page)
                await asyncio.sleep(1.0)
                wait_after_click_until = 0.0
                continue
            if not manual_precheck_prompted:
                logger.warn(
                    f"检测到考试前置验证/提示弹窗: {text[:140]}; "
                    "请按页面提示完成操作, 完成后将自动继续.",
                    shift=True,
                )
                logger.event("人工介入", 状态="需要", 原因="正式考试需要完成前置验证")
                logger.event("知到考试", 状态="等待手动验证", 名称=exam_name)
                manual_precheck_prompted = True
                modal_deadline = time.monotonic() + EXAM_MANUAL_CAPTCHA_TIMEOUT
            await asyncio.sleep(0.5)
            continue

        now = time.monotonic()
        if now >= wait_after_click_until:
            if await _click_exam_entry_button(exam_page, exam_name, logger):
                wait_after_click_until = now + min(
                    EXAM_MODAL_RETRY_SECONDS, max(1.0, modal_deadline - now)
                )
                logger.info(f"已点击「{exam_name}」考试入口, 等待验证码弹窗...")
            else:
                await asyncio.sleep(0.5)
        else:
            await asyncio.sleep(0.5)

    if _has_matching_exam_page(page, exam):
        return "entered"
    if _is_page_closed(exam_page):
        logger.warn(f"「{exam_name}」考试列表页或浏览器已关闭, 停止等待人工验证.")
        return "aborted"
    diag = await _exam_page_diagnostics(exam_page)
    logger.warn(
        f"未检测到「{exam_name}」的验证码弹窗. 页面状态: {str(diag)[:600]}"
    )
    return "aborted"


async def _poll_until_exam_entered(
    page: Page,
    exam_page,
    exam: dict,
    exam_name: str,
    logger,
    *,
    cancel_event: threading.Event | None = None,
) -> bool:
    """验证码弹窗可见后持续轮询，直至用户进入答题页、页面关闭或超时。"""
    logger.warn(
        f"「{exam_name}」已到考试时间, 请在浏览器中手动输入验证码、"
        "勾选《在线考试诚信承诺书》并点击“确认考试”; 完成后将自动继续答题.",
        shift=True,
    )
    logger.event("人工介入", 状态="需要", 原因="正式考试需要手动输入验证码")
    logger.event("知到考试", 状态="等待手动验证", 名称=exam_name)

    deadline = time.monotonic() + EXAM_MANUAL_CAPTCHA_TIMEOUT
    modal_gone_since = None
    reopen_attempts = 0
    next_reopen_at = 0.0
    closed_notice_logged = False

    while time.monotonic() < deadline:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError()
        if _has_matching_exam_page(page, exam):
            logger.info(f"「{exam_name}」手动验证已通过, 已进入考试答题页, 开始接管作答.")
            logger.event("人工介入", 状态="已解除", 原因="正式考试手动验证完成")
            logger.event("知到考试", 状态="验证通过", 名称=exam_name)
            await asyncio.sleep(1.0)
            return True
        if _is_page_closed(exam_page):
            logger.warn(f"「{exam_name}」考试页面或浏览器已关闭, 终止等待手动验证.")
            return False
        if await _exam_dialog_visible(exam_page):
            modal_gone_since = None
        else:
            # 若存在二次验证/人脸/定位/确认弹窗，不自动重开考试入口以免打断用户操作
            secondary_dialogs = await _visible_exam_dialogs(exam_page)
            if secondary_dialogs:
                modal_gone_since = None
                await asyncio.sleep(0.5)
                continue
            now = time.monotonic()
            if modal_gone_since is None:
                modal_gone_since = now
            if now - modal_gone_since >= 8.0 and now >= next_reopen_at:
                if reopen_attempts < 3:
                    reopen_attempts += 1
                    next_reopen_at = now + 8.0
                    if await _click_exam_entry_button(exam_page, exam_name, logger):
                        logger.warn(
                            "验证码弹窗已关闭, 已重新打开考试入口; "
                            "请继续在浏览器中完成验证."
                        )
                        continue
                if not closed_notice_logged:
                    closed_notice_logged = True
                    logger.warn(
                        "验证码弹窗已关闭且无法自动重开, 仍在等待您手动进入考试答题页; "
                        "如已取消请重新点击“继续答题”或停止任务."
                    )
        await asyncio.sleep(0.5)

    logger.warn(f"等待「{exam_name}」手动输入验证码超时, 停止接管该考试.", shift=True)
    logger.event("人工介入", 状态="超时", 原因="正式考试需要手动输入验证码")
    logger.event("知到考试", 状态="验证超时", 名称=exam_name)
    raise TimeoutError(f"等待「{exam_name}」手动输入考试验证码超时")


async def _wait_for_exam_manual_verification(
    page: Page,
    exam: dict,
    config,
    logger,
    *,
    cancel_event: threading.Event | None = None,
    course_url: str = "",
    open_list_page_fn=None,
) -> bool:
    """考试时间内打开考试页并等待用户手动输入验证码; 用户确认后返回并继续接口作答."""
    if not isinstance(page, Page):
        return False
    if cancel_event is not None and cancel_event.is_set():
        raise asyncio.CancelledError()
    exam_name = str(exam.get("examName") or exam.get("examId") or "").strip()
    if _has_matching_exam_page(page, exam):
        logger.info(f"检测到本场「{exam_name}」已在考试答题页, 直接接管作答.")
        return True

    open_fn = open_list_page_fn or _open_exam_list_page
    exam_page = await open_fn(page, logger, exam_name, course_url)
    if exam_page is None:
        logger.warn(f"未能打开「{exam_name}」考试列表页.")
        return False
    if _exam_page_matches_exam(str(getattr(exam_page, "url", "") or ""), exam):
        return True
    logger.info(f"已打开「{exam_name}」考试列表页, 正在点击考试入口并等待验证码弹窗...")

    await _bring_exam_page_to_front(exam_page, page, config, logger)
    dialog_state = await _wait_for_exam_captcha_dialog(
        page, exam_page, exam, exam_name, logger, cancel_event=cancel_event
    )
    if dialog_state == "entered":
        return True
    if dialog_state != "dialog_visible":
        return False
    return await _poll_until_exam_entered(
        page, exam_page, exam, exam_name, logger, cancel_event=cancel_event
    )


async def _refresh_exam_page_after_api(page, logger, exam_url: str = "") -> None:
    """接口保存/交卷后刷新答题页, 让页面显示已作答/已提交状态."""
    if not isinstance(page, Page):
        return
    for candidate in _iter_context_pages(page):
        try:
            url = str(candidate.url or "")
            if exam_url:
                if not _exam_page_matches_url(url, exam_url):
                    continue
            elif not _exam_page_is_answering(url):
                continue
            await candidate.reload(wait_until="domcontentloaded", timeout=15000)
            logger.info("考试接口操作已完成, 已刷新答题页显示最新状态.")
        except Exception as exc:
            logger.debug(f"刷新考试答题页失败: {exc}")
