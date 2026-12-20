# encoding=utf-8
"""知到共享课/融合课的作业与正式考试自动作答阶段（统一合并作业与考试循环）。"""
from __future__ import annotations

import asyncio
import sys
import threading
import time
from urllib.parse import unquote

from playwright.async_api import Page, TimeoutError

from modules import homework, quiz_page
from modules.answer_store import AiQuestionStore
from modules.zhidao_homework_api import check_time_window
from modules.logger import Logger
from modules.runtime_bootstrap import (
    build_page_zhs_client,
    resolve_cancel_event,
    sync_zhs_client_cookies,
)
# 预导入避免测试在 patch ZhidaoHomeworkWorker 时首次触发 ZhidaoExamWorker 子类定义
import modules.zhidao_homework_worker as _zhidao_hw_mod  # noqa: F401
import modules.zhidao_exam_worker as _zhidao_exam_mod  # noqa: F401

_logger = Logger()


def _av(name: str, fallback):
    """兼容测试通过 patch.object(Autovisor, ...) 替换运行时依赖。"""
    mod = sys.modules.get("Autovisor")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback


def resolve_zhidao_course_meta(client, recruit_and_course_id: str) -> dict:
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
            _av("logger", _logger).debug(f"补充获取 schoolId 失败, 继续使用空值: {exc}")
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
    """在线程中执行知到接口调用; 若触发人机验证则在浏览器中处理后重试一次."""
    from modules.zhs_api import CaptchaRequiredError

    hw_mod = _av("homework", homework)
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
                if await hw_mod._settle_captcha(page, config):
                    try:
                        sync_zhs_client_cookies(client, await page.context.cookies())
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
    qp_mod = _av("quiz_page", quiz_page)
    hw_mod = _av("homework", homework)

    if not qp_mod.llm.vision_enabled():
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
    return await hw_mod.auto_answer_homework(
        page,
        config=config,
        skip_api=True,
        api_answered_text=api_answered_text,
    )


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
    rest = text[low.find(marker) + len(marker):]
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
                        const buttons = [...box.querySelectorAll('.el-message-box__btns .el-button')].filter(visible);
                        const primary = buttons.find((b) => String(b.className || '').includes('el-button--primary')) || buttons[buttons.length - 1];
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


async def _wait_for_exam_manual_verification(
    page: Page,
    exam: dict,
    config,
    logger,
    *,
    cancel_event: threading.Event | None = None,
    course_url: str = "",
) -> bool:
    """考试时间内打开考试页并等待用户手动输入验证码; 用户确认后返回并继续接口作答."""
    if not isinstance(page, Page):
        return False
    if cancel_event is not None and cancel_event.is_set():
        raise asyncio.CancelledError()
    exam_name = str(exam.get("examName") or exam.get("examId") or "").strip()
    if any(
        _exam_page_matches_exam(str(getattr(candidate, "url", "") or ""), exam)
        for candidate in _iter_context_pages(page)
    ):
        logger.info(f"检测到本场「{exam_name}」已在考试答题页, 直接接管作答.")
        return True

    exam_page = await _open_exam_list_page(page, logger, exam_name, course_url)
    if exam_page is None:
        logger.warn(f"未能打开「{exam_name}」考试列表页.")
        return False
    if _exam_page_matches_exam(str(getattr(exam_page, "url", "") or ""), exam):
        return True
    logger.info(f"已打开「{exam_name}」考试列表页, 正在点击考试入口并等待验证码弹窗...")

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

    dialog_visible = False
    manual_precheck_prompted = False
    modal_deadline = time.monotonic() + EXAM_MODAL_WAIT_SECONDS
    wait_after_click_until = 0.0
    while time.monotonic() < modal_deadline:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError()
        if any(
            _exam_page_matches_exam(str(getattr(candidate, "url", "") or ""), exam)
            for candidate in _iter_context_pages(page)
        ):
            return True
        if _is_page_closed(exam_page):
            logger.warn(f"「{exam_name}」考试列表页或浏览器已关闭, 停止等待人工验证.")
            return False
        if await _exam_dialog_visible(exam_page):
            dialog_visible = True
            break
        dialogs = await _visible_exam_dialogs(exam_page)
        if dialogs:
            text = " ".join(str(item.get("text") or "") for item in dialogs)
            if any(hint in text for hint in _EXAM_SKIP_DIALOG_HINTS):
                logger.warn(f"考试入口提示: {text[:160]}")
                return False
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

    if not dialog_visible:
        if any(
            _exam_page_matches_exam(str(getattr(candidate, "url", "") or ""), exam)
            for candidate in _iter_context_pages(page)
        ):
            return True
        if _is_page_closed(exam_page):
            logger.warn(f"「{exam_name}」考试列表页或浏览器已关闭, 停止等待人工验证.")
            return False
        diag = await _exam_page_diagnostics(exam_page)
        logger.warn(
            f"未检测到「{exam_name}」的验证码弹窗. "
            f"页面状态: {str(diag)[:600]}"
        )
        return False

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
        if any(
            _exam_page_matches_exam(str(getattr(candidate, "url", "") or ""), exam)
            for candidate in _iter_context_pages(page)
        ):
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
    """统一执行单份知到作业或正式考试的接口作答、视觉兜底与统计归档。"""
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
        stats = await _run_zhidao_with_captcha(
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
        image_count = int(stats.get("image_questions", 0) or 0)
        summary_bucket["failed"] += 1
        summary_bucket["details"].append(
            {
                "name": item_name,
                "ok": False,
                "answered": int(stats.get("answered", 0) or 0),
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
            作答=int(stats.get("answered", 0) or 0),
            已交卷=False,
            原因="正式考试图片题暂不支持自动作答",
        )
        await _refresh_exam_page_after_api(page, logger, item_url)
        return

    vision_stats = None
    if stats.get("needs_vision") and item_kind != "考试":
        vision_stats = await _run_vision_fallback_on_url(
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
        if isinstance(vision_stats, dict) and vision_stats.get("skipped"):
            summary_bucket["skipped"] += 1
            summary_bucket["details"].append(
                {
                    "name": item_name,
                    "skipped": True,
                    "reason": vision_stats.get("reason", "no_vision_model"),
                }
            )
        elif int((vision_stats or {}).get("fail", 0) or 0) > 0:
            fail_cnt = int((vision_stats or {}).get("fail", 0) or 0)
            summary_bucket["failed"] += 1
            summary_bucket["details"].append(
                {
                    "name": item_name,
                    "ok": False,
                    "reason": "vision_failed",
                }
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
        else:
            summary_bucket["skipped"] += 1
            summary_bucket["details"].append(
                {"name": item_name, "skipped": True, "reason": "no_questions"}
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
        await _refresh_exam_page_after_api(page, logger, item_url)
        return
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
    if item_kind == "考试":
        await _refresh_exam_page_after_api(page, logger, item_url)


async def run_zhidao_assessment_stage(
    page: Page, course_url: str, parsed: dict, config, logger
) -> dict:
    """共享课/融合课视频完成后: 自动扫描并完成知到作业与进行中的正式考试."""
    build_client_fn = _av("build_page_zhs_client", build_page_zhs_client)

    recruit_secret = str((parsed or {}).get("recruitAndCourseId") or "").strip()
    do_hw = bool(getattr(config, "enableHomeworkApi", True))
    do_exam = bool(getattr(config, "enableFormalExamApi", True))
    if not recruit_secret or (not do_hw and not do_exam):
        return {}

    client = await build_client_fn(page, config)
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
                except Exception:
                    pass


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
    from modules.ai_analysis_api import AiAnalysisApi
    from modules.yidun_fp import get_session_fp, probe_fp_from_page
    from modules.zhidao_exam_api import ZhidaoExamApi, is_exam_started
    from modules.zhidao_exam_worker import ZhidaoExamWorker
    from modules.zhidao_homework_api import (
        ZhidaoHomeworkApi,
        build_exam_page_url,
        check_time_window,
    )
    from modules.zhidao_homework_worker import (
        ZhidaoHomeworkWorker,
        should_redo_submitted,
    )

    resolve_meta_fn = _av("resolve_zhidao_course_meta", resolve_zhidao_course_meta)
    qp_mod = _av("quiz_page", quiz_page)

    def _scan_failure_summary(reason: str) -> dict:
        return {
            "course_id": "",
            "recruit_id": "",
            "homework": {
                "found": 0,
                "done": 0,
                "skipped": 0,
                "failed": 1 if do_hw else 0,
                "details": (
                    [{"name": "作业扫描", "ok": False, "error": reason}]
                    if do_hw
                    else []
                ),
            },
            "exam": {
                "found": 0,
                "done": 0,
                "skipped": 0,
                "failed": 1 if do_exam else 0,
                "details": (
                    [{"name": "考试扫描", "ok": False, "error": reason}]
                    if do_exam
                    else []
                ),
            },
        }

    try:
        meta = await _run_zhidao_with_captcha(
            page,
            client,
            config,
            logger,
            label="课程信息查询",
            captcha_url=course_url,
            run_fn=lambda: resolve_meta_fn(client, recruit_secret),
        )
    except Exception as exc:
        logger.warn(f"查询共享课课程信息失败, 跳过知到作业与考试扫描: {exc}")
        logger.event(
            "知到课程扫描",
            结果="查询失败",
            错误=logger.summarize_exception(exc),
        )
        return _scan_failure_summary(str(exc) or "课程信息查询失败")

    recruit_id = meta.get("recruitId", "")
    course_id = meta.get("courseId", "")
    school_id = meta.get("schoolId", "")
    course_name = meta.get("courseName", "")
    if course_name:
        context_fn = getattr(logger, "context", None)
        if callable(context_fn):
            context_fn(课程名称=course_name)
        event_fn = getattr(logger, "event", None)
        if callable(event_fn):
            event_fn("当前课程", 名称=course_name)
    if not recruit_id or not course_id:
        logger.warn("未能从当前课程解析出 recruitId/courseId, 跳过知到作业与考试扫描.")
        return _scan_failure_summary("未能解析 recruitId/courseId")

    proxy = str(getattr(config, "proxy", "") or "").strip()
    auto_submit = bool(qp_mod.llm.conf().get("auto_submit", False))
    enable_http_captcha = bool(getattr(config, "enableAutoCaptcha", True))
    page_context = getattr(page, "context", None)
    if enable_http_captcha and not get_session_fp(page_context):
        await probe_fp_from_page(page, context=page_context)
    def fp_provider(ctx=page_context):
        return get_session_fp(ctx)
    cancel_event = resolve_cancel_event(config)
    store = AiQuestionStore()
    if not qp_mod.llm.enabled():
        logger.warn(
            "未配置自定义大模型 API Key, 知到作业/考试仅在本地题库命中时生效; "
            "如需自动作答新题请在设置的大模型卡片配置 API Key."
        )

    summary = {
        "course_id": course_id,
        "recruit_id": recruit_id,
        "homework": {"found": 0, "done": 0, "skipped": 0, "failed": 0, "details": []},
        "exam": {"found": 0, "done": 0, "skipped": 0, "failed": 0, "details": []},
    }

    if do_hw:
        logger.section("知到作业")
        threshold = float(getattr(config, "homeworkThreshold", 100) or 0)
        max_redo = int(getattr(config, "homeworkMaxRedo", 3) or 0)
        hw_api = ZhidaoHomeworkApi(client)
        clone_fn = getattr(client, "clone_session", None)
        analysis_session = (
            clone_fn() if callable(clone_fn) else getattr(client, "session", None)
        )
        analysis_api = AiAnalysisApi(
            session=analysis_session,
            proxy=proxy,
            owns_session=callable(clone_fn)
            and analysis_session is not getattr(client, "session", None),
        )
        resources.append(analysis_api)
        hw_worker = ZhidaoHomeworkWorker(
            hw_api,
            course_id=course_id,
            course_name=course_name,
            recruit_id=recruit_id,
            school_id=school_id,
            store=store,
            analysis_api=analysis_api,
            auto_submit=auto_submit,
            target_score=threshold,
            max_rounds=max_redo,
            cancel_event=cancel_event,
            fp_provider=fp_provider,
            enable_http_captcha=enable_http_captcha,
        )
        resources.append(hw_worker)
        try:
            pending_items = await asyncio.to_thread(
                hw_worker.scan, 1, recruit_id=recruit_id, course_id=course_id
            )
        except Exception as exc:
            logger.warn(f"扫描知到待完成作业失败: {exc}")
            pending_items = []

        candidates = list(pending_items)
        seen_keys = {
            (item.get("studentExamId", ""), item.get("examId", ""))
            for item in candidates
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

        hw_summary = summary["homework"]
        hw_summary["found"] = len(candidates)
        if not candidates:
            logger.info("当前课程暂无待处理的知到作业.")
        else:
            logger.info(
                f"扫描到 {len(candidates)} 份待处理知到作业 "
                f"(自动提交={auto_submit}, 达标线={threshold:g}%)..."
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
                    cancel_event=cancel_event,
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

    if do_exam:
        logger.section("知到考试")
        exam_api = ZhidaoExamApi(client)
        exam_worker = ZhidaoExamWorker(
            exam_api,
            course_id=course_id,
            course_name=course_name,
            recruit_id=recruit_id,
            school_id=school_id,
            store=store,
            auto_submit=auto_submit,
            cancel_event=cancel_event,
            fp_provider=fp_provider,
            enable_http_captcha=enable_http_captcha,
            allow_locked_exam=True,
        )
        resources.append(exam_worker)
        exam_summary = summary["exam"]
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
                exam_id = exam.get("examId", "")
                stu_exam_id = exam.get("studentExamId", "")
                exam_name = exam.get("examName") or exam_id or f"考试 {idx}"
                item_recruit = exam.get("recruitId") or recruit_id
                item_course = exam.get("courseId") or course_id
                item_school = exam.get("schoolId") or school_id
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
                    continue
                started = is_exam_started(exam)
                if not started:
                    logger.info(
                        f"[{idx}/{total_ex}] 考试「{exam_name}」已到开放时间且尚未开考, "
                        "将进入考试页并等待手动输入验证码."
                    )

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

                try:
                    verified = await _wait_for_exam_manual_verification(
                        page,
                        exam,
                        config,
                        logger,
                        cancel_event=cancel_event,
                        course_url=course_url,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    exam_summary["failed"] += 1
                    exam_summary["details"].append(
                        {"name": exam_name, "ok": False, "error": str(exc)}
                    )
                    logger.warn(
                        f"[{idx}/{total_ex}] 等待手动输入考试验证码未完成: {exc}"
                    )
                    logger.event(
                        "知到考试",
                        状态="失败",
                        名称=exam_name,
                        序号=f"{idx}/{total_ex}",
                        错误=logger.summarize_exception(exc),
                    )
                    continue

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
                    continue

                if verified:
                    try:
                        ctx_cookies_fn = getattr(getattr(page, "context", None), "cookies", None)
                        if callable(ctx_cookies_fn):
                            sync_zhs_client_cookies(client, await ctx_cookies_fn())
                    except Exception as sync_exc:
                        logger.debug(f"考试人工验证后同步 Cookie 失败: {sync_exc}")
                    if enable_http_captcha and not get_session_fp(page_context):
                        try:
                            await probe_fp_from_page(page, context=page_context)
                        except Exception:
                            pass

                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError()
                in_window_after, reason_after, _ = resolve_exam_window(exam)
                if not in_window_after:
                    logger.info(
                        f"[{idx}/{total_ex}] 验证完成后考试「{exam_name}」已不在开放时间"
                        f"({reason_after}), 跳过接口作答."
                    )
                    exam_summary["skipped"] += 1
                    exam_summary["details"].append(
                        {
                            "name": exam_name,
                            "skipped": True,
                            "reason": reason_after,
                        }
                    )
                    continue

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
                    cancel_event=cancel_event,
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
        logger.event(
            "知到考试汇总",
            发现=exam_summary["found"],
            完成=exam_summary["done"],
            跳过=exam_summary["skipped"],
            失败=exam_summary["failed"],
        )

    return summary
