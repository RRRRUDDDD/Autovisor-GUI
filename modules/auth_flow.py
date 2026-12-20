# encoding=utf-8
"""登录认证流、Cookies 变更检测持久化、二维码登录与终端凭据引导。"""
from __future__ import annotations

import asyncio
import getpass
import math
import os
import re
import sys
import time

from playwright.async_api import BrowserContext, Page, TimeoutError

from modules.logger import Logger
from modules.login import (
    describe_login_error,
    has_auto_login_credentials,
    is_login_page,
    perform_password_login,
    perform_student_login,
    resolve_login_credentials,
    wait_for_login_complete,
)
from modules.qr_login import qr_login_for_cookies
from modules.runtime_bootstrap import RunContext
from modules.captcha.slider import captcha_visible, slider_verify
from modules.utils import (
    clear_cookies,
    filter_zhihuishu_cookies,
    get_runtime_path,
    save_cookies,
)
from modules.zhs_api import SessionStatus, ZhsApiClient

_ORIGINAL_SLIDER_VERIFY = slider_verify

# 运行期间周期性落盘 Cookies 的间隔(秒): 服务器中途续期后, 崩溃/断电也不丢凭证
COOKIE_SYNC_INTERVAL_SECONDS = 300
# 安全验证弹窗守护: 首轮滑块任务结束后弹窗仍在/再次出现时自动续跑;
# 自动验证失败后易盾会收起浮层, 此时重新提交登录表单换取新的验证(有次数上限);
# 轮次/提交次数用尽立即失败并保留诊断截图, 不再干等到登录超时才退出。
CAPTCHA_GUARD_POLL_SECONDS = 0.8
CAPTCHA_GUARD_MAX_ROUNDS = 5
CAPTCHA_GUARD_MAX_SUBMITS = 5
CAPTCHA_GUARD_ROUND_TIMEOUT_SECONDS = 45.0
CAPTCHA_GUARD_APPEAR_TIMEOUT_MS = 8_000
CAPTCHA_GUARD_RESUBMIT_WAIT_SECONDS = 12.0

_logger = Logger()
_saved_cookies_sig = None


class CaptchaBlockedError(RuntimeError):
    """自动验证结束后登录页仍被安全验证弹窗拦截。"""

    def __init__(self, message: str, *, rounds: int = 0):
        super().__init__(message)
        self.rounds = rounds


def _get_logger(logger=None):
    return logger if logger is not None else _logger


def _get_cookie_path(ctx: RunContext | None = None) -> str:
    if ctx is not None and ctx.cookie_path:
        return ctx.cookie_path
    return get_runtime_path("data", "cookies.json")


def _cookies_signature(cookies):
    if not cookies:
        return None
    return frozenset(
        (
            cookie.get("name"),
            cookie.get("domain"),
            cookie.get("path"),
            cookie.get("value"),
        )
        for cookie in cookies
    )


def remember_login_cookies(cookies, *, ctx: RunContext | None = None) -> None:
    """记录已经落盘的凭证, 用于跳过重复写入。"""
    global _saved_cookies_sig
    sig = _cookies_signature(cookies)
    _saved_cookies_sig = sig
    if ctx is not None:
        ctx.saved_cookies_sig = sig


async def persist_login_cookies(
    context: BrowserContext,
    *,
    ctx: RunContext | None = None,
    logger=None,
) -> None:
    """凭证有变化时才写盘: 登录完成、Cookie 续期后立即保存, 中断也不丢。"""
    global _saved_cookies_sig
    log = logger if logger is not None else _get_logger()
    cookie_path = _get_cookie_path(ctx)
    # 按域名筛选而非固定 URL 列表, 新子域下发 cookies 也能收进来
    cookies = filter_zhihuishu_cookies(await context.cookies())
    signature = _cookies_signature(cookies)
    prev_sig = ctx.saved_cookies_sig if ctx is not None else _saved_cookies_sig
    if signature is None or signature == prev_sig:
        return
    try:
        save_cookies(cookies, cookie_path)
    except Exception as exc:
        log.log_exception("保存登录 Cookies 失败.", exc)
        return
    _saved_cookies_sig = signature
    if ctx is not None:
        ctx.saved_cookies_sig = signature
    log.event("保存登录凭证", 条数=len(cookies), 文件=cookie_path)


async def periodic_cookie_sync(
    context: BrowserContext,
    *,
    ctx: RunContext | None = None,
    logger=None,
) -> None:
    """运行期间周期性落盘 Cookies, 与 persist_login_cookies 共用变更检测, 无变化时不写盘。"""
    while True:
        await asyncio.sleep(COOKIE_SYNC_INTERVAL_SECONDS)
        try:
            await persist_login_cookies(context, ctx=ctx, logger=logger)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            (logger if logger is not None else _get_logger()).log_exception(
                "周期保存登录 Cookies 失败.", exc
            )


def _resolve_login_timeout_ms(config) -> float | None:
    """解析登录等待超时(毫秒): 配置或环境变量 > 0 时启用限时，否则不限时。"""
    raw = getattr(config, "login_timeout_seconds", None)
    if raw is None:
        env_raw = os.environ.get("AUTOVISOR_LOGIN_TIMEOUT", "").strip()
        if env_raw:
            try:
                raw = float(env_raw)
            except ValueError:
                raw = None
    if raw is None:
        return None
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return seconds * 1000.0


def _log_error(log, message: str) -> None:
    err_fn = getattr(log, "error", None)
    if callable(err_fn):
        err_fn(message, shift=True)
    else:
        log.warn(message, shift=True)


async def _capture_login_timeout_diagnostics(page: Page, log):
    """登录超时时采集当前 URL、页面错误提示、风控类型、验证码拦截状态及截图路径。"""
    current_url = str(getattr(page, "url", "") or "")
    detail = None
    try:
        detail = await describe_login_error(page)
    except Exception as exc:
        log.debug(f"采集登录错误提示失败: {exc}")
        detail = None
    unsupported = None
    try:
        from modules.captcha.captcha_router import describe_other_mode

        unsupported = await describe_other_mode(page)
    except Exception as exc:
        log.debug(f"采集风控验证类型失败: {exc}")
        unsupported = None
    try:
        blocked = bool(await captcha_visible(page))
    except Exception as exc:
        log.debug(f"检测安全验证弹窗可见性失败: {exc}")
        blocked = False
    screenshot_path = None
    shot_fn = getattr(page, "screenshot", None)
    if callable(shot_fn):
        try:
            log_filename = getattr(log, "filename", "") or ""
            log_dir = os.path.dirname(log_filename) if log_filename else get_runtime_path("logs")
            os.makedirs(log_dir, exist_ok=True)
            candidate = os.path.join(
                log_dir, f"login_timeout_{time.strftime('%Y%m%d_%H%M%S')}.png"
            )
            await shot_fn(path=candidate, full_page=False)
            if os.name != "nt" and os.path.exists(candidate):
                os.chmod(candidate, 0o600)
            screenshot_path = candidate
        except Exception as exc:
            log.debug(f"保存登录超时诊断截图失败: {exc}")
            screenshot_path = None
    return current_url, detail, unsupported, blocked, screenshot_path


async def report_login_error_later(
    page: Page, captcha_task: asyncio.Task | None = None, *, logger=None
) -> None:
    """提交账号密码后若仍停留在登录页, 收集并输出页面错误提示。"""
    log = logger if logger is not None else _get_logger()
    await page.wait_for_timeout(6000)
    if not is_login_page(page.url):
        return
    if await captcha_visible(page):
        if captcha_task is not None and not captcha_task.done():
            # 滑块/验证码尚未结束时先等待其完成，再检查是否仍停留在登录页并收集错误提示
            try:
                await captcha_task
            except asyncio.CancelledError:
                return
            except Exception as exc:
                log.debug(f"等待首轮验证码任务结束时捕获异常: {exc}")
            await page.wait_for_timeout(2000)
            if not is_login_page(page.url):
                return
        if await captcha_visible(page):
            # 验证码还开着时提示"登录未完成"会误导, 交给人工继续处理。
            return
    detail = await describe_login_error(page)
    if detail:
        log.warn(f"登录未完成, 页面提示: {detail}", shift=True)
    else:
        log.warn(
            "登录未完成: 账号密码有误或安全验证未通过, 请查看日志或在浏览器中手动完成登录.",
            shift=True,
        )


async def _run_captcha_round(page: Page, modules) -> bool:
    """守护协程发起的一轮自动验证(带单轮超时)。"""
    return await asyncio.wait_for(
        slider_verify(
            page,
            modules,
            appear_timeout_ms=CAPTCHA_GUARD_APPEAR_TIMEOUT_MS,
        ),
        timeout=CAPTCHA_GUARD_ROUND_TIMEOUT_SECONDS,
    )


def _has_slider_modules(modules) -> bool:
    return bool(
        modules
        and len(modules) >= 2
        and modules[0] is not None
        and modules[1] is not None
    )


async def _detect_unsupported_captcha(page: Page, *, logger=None) -> str | None:
    try:
        from modules.captcha.captcha_router import describe_other_mode

        return await describe_other_mode(page)
    except Exception as exc:
        (logger if logger is not None else _get_logger()).debug(
            f"检测不支持的安全验证类型失败: {exc}"
        )
        return None


async def _guard_login_captcha(
    page: Page,
    modules,
    *,
    first_task: asyncio.Task | None = None,
    config=None,
    max_rounds: int | None = None,
    max_submits: int | None = None,
    poll_seconds: float | None = None,
    fail_fast: bool = True,
    allow_resubmit: bool = True,
    logger=None,
) -> None:
    """登录等待期间闭环处理安全验证。

    提交表单后由 ``auto_login`` 启动首轮滑块任务, 本协程随后负责三件事:
    1. 弹窗仍在/再次出现 -> 续跑自动验证(最多 ``max_rounds`` 轮);
    2. 自动验证失败但易盾已收起弹窗 -> 重新提交登录表单换取新的验证
       (最多提交 ``max_submits`` 次, 含首轮);
    3. 轮次/提交次数用尽, 或重提后既未跳转也未出现安全验证 -> 非交互模式
       (``fail_fast=True``) 抛 ``CaptchaBlockedError`` 快速失败, 交互模式
       (``fail_fast=False``) 提示人工接管并退出守护, 让 ``wait_for_login_complete``
       继续等待用户手动完成。
    一旦页面离开登录域名立刻结束。
    """
    log = logger if logger is not None else _get_logger()
    rounds_limit = CAPTCHA_GUARD_MAX_ROUNDS if max_rounds is None else int(max_rounds)
    submits_limit = (
        CAPTCHA_GUARD_MAX_SUBMITS if max_submits is None else int(max_submits)
    )
    interval = (
        CAPTCHA_GUARD_POLL_SECONDS if poll_seconds is None else float(poll_seconds)
    )

    def _blocked(message: str, *, cause: Exception | None = None) -> None:
        if fail_fast:
            if cause is not None:
                raise CaptchaBlockedError(message, rounds=rounds) from cause
            raise CaptchaBlockedError(message, rounds=rounds)
        log.warn(f"{message}, 请在浏览器中手动完成安全验证与登录.", shift=True)
        log.event("人工介入", 状态="需要", 原因=message)

    rounds = 0
    submits = 1
    task = first_task
    task_from_guard = False
    resubmit_deadline = None
    try:
        while True:
            await asyncio.sleep(interval)
            if not is_login_page(page.url):
                return
            if task is not None and not task.done():
                continue

            result = None
            from_guard = False
            if task is not None:
                from_guard = task_from_guard
                cancelled = task.cancelled()
                exc = None if cancelled else task.exception()
                if from_guard and exc is not None:
                    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
                        _blocked("单轮自动验证超时, 页面仍停留在安全验证弹窗")
                        return
                    _blocked(f"单轮自动验证异常({type(exc).__name__})", cause=exc)
                    return
                if cancelled:
                    result = None
                elif exc is not None:
                    result = False
                else:
                    result = bool(task.result())
                task = None
                task_from_guard = False

            visible = await captcha_visible(page)
            if visible:
                resubmit_deadline = None
                unsupported = await _detect_unsupported_captcha(page)
                if unsupported:
                    _blocked(f"检测到需要人工完成的安全验证({unsupported})")
                    return
                if result is False and from_guard:
                    _blocked("自动验证未能通过页面上的安全验证弹窗")
                    return
                if rounds >= rounds_limit:
                    _blocked(f"安全验证弹窗持续存在, 已连续自动验证 {rounds} 轮")
                    return
                rounds += 1
                log.event("滑块任务", 状态="续跑", 轮次=rounds)
                task = asyncio.create_task(_run_captcha_round(page, modules))
                task_from_guard = True
                continue

            if result is False:
                if not allow_resubmit:
                    _blocked("自动验证未通过, 等待人工完成登录")
                    return
                unsupported = await _detect_unsupported_captcha(page)
                if unsupported:
                    _blocked(f"检测到需要人工完成的安全验证({unsupported})")
                    return
                # 自动验证失败且易盾已收起浮层: 重新提交登录表单, 触发一次新的验证
                if submits >= submits_limit:
                    _blocked(
                        f"自动验证连续 {submits} 次未通过, 安全验证弹窗已关闭且登录未完成"
                    )
                    return
                creds = resolve_login_credentials(config)
                if not creds.is_complete:
                    missing_kind = "学号登录信息" if creds.mode == "student" else "账号密码"
                    _blocked(
                        f"自动验证未通过且安全验证弹窗已关闭, 缺少{missing_kind}无法重新提交登录"
                    )
                    return
                submits += 1
                log.event("登录重试", 状态="重新提交表单", 方式=creds.label, 次数=submits)
                try:
                    if creds.mode == "student":
                        await perform_student_login(
                            page,
                            creds.school_name,
                            creds.student_id,
                            creds.password,
                            creds.school_id,
                        )
                    else:
                        await perform_password_login(page, creds.username, creds.password)
                except Exception as exc:
                    _blocked(
                        f"重新提交登录表单失败({type(exc).__name__})", cause=exc
                    )
                    return
                resubmit_deadline = time.monotonic() + CAPTCHA_GUARD_RESUBMIT_WAIT_SECONDS
                continue

            if resubmit_deadline is not None and time.monotonic() >= resubmit_deadline:
                _blocked("重新提交登录表单后既未跳转也未出现安全验证")
                return
    finally:
        if task is not None and task_from_guard and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _wait_login_complete(page: Page, login_timeout_ms: float | None) -> None:
    if login_timeout_ms is None:
        await wait_for_login_complete(page)
    else:
        await wait_for_login_complete(page, timeout=login_timeout_ms)


async def _wait_login_with_captcha_guard(
    page: Page, login_timeout_ms: float | None, guard_task: asyncio.Task | None
) -> None:
    """等待离开登录页; 同时运行验证码守护协程, 任一先结束即返回/抛错。"""
    if guard_task is None:
        await _wait_login_complete(page, login_timeout_ms)
        return
    wait_task = asyncio.create_task(_wait_login_complete(page, login_timeout_ms))
    try:
        await asyncio.wait({wait_task, guard_task}, return_when=asyncio.FIRST_COMPLETED)
        if guard_task.done() and not guard_task.cancelled():
            guard_error = guard_task.exception()
            if guard_error is not None:
                wait_task.cancel()
                await asyncio.gather(wait_task, return_exceptions=True)
                raise guard_error
        await wait_task
    finally:
        if not wait_task.done():
            wait_task.cancel()
            await asyncio.gather(wait_task, return_exceptions=True)


async def auto_login(
    context: BrowserContext,
    page: Page,
    config,
    modules=None,
    *,
    ctx: RunContext | None = None,
    logger=None,
) -> None:
    log = logger if logger is not None else _get_logger()
    cookie_path = _get_cookie_path(ctx)
    wait_start = time.time()
    if not is_login_page(page.url):
        await page.goto(config.login_url, wait_until="domcontentloaded")
    if not is_login_page(page.url):
        log.info("检测到已登录,跳过登录步骤.")
        return

    login_submitted = False
    creds = resolve_login_credentials(config)
    if creds.is_complete:
        try:
            if creds.mode == "student":
                log.event("自动登录", 方式="学号密码", 学校=creds.school_name, 账号="已填写")
                await perform_student_login(
                    page,
                    creds.school_name,
                    creds.student_id,
                    creds.password,
                    creds.school_id,
                )
                log.info("已自动填写学校、学号与密码并提交登录表单.")
            else:
                log.event("自动登录", 方式="账号密码", 账号="已填写")
                await perform_password_login(page, creds.username, creds.password)
                log.info("已自动填写账号密码并提交登录表单.")
            login_submitted = True
        except TimeoutError as exc:
            if is_login_page(page.url):
                detail = " ".join(str(exc).split())[:240]
                reason = (
                    f"未找到自动登录控件({detail}),请在浏览器中手动完成登录."
                    if detail
                    else "未找到自动登录控件,请在浏览器中手动完成登录."
                )
                log.warn(reason, shift=True)
                log.event("自动登录", 方式="手动", 原因="未找到登录控件", 详情=detail)
                log.event("人工介入", 状态="需要", 原因=reason)
        except Exception as exc:
            if is_login_page(page.url):
                log.log_exception("自动填写登录表单失败, 请在浏览器中手动完成登录.", exc)
                log.event("自动登录", 方式="手动", 原因=type(exc).__name__)
                log.event("人工介入", 状态="需要", 原因="自动填写登录表单失败, 请在浏览器中手动完成登录.")
    else:
        missing_hint = (
            "配置文件未完整填写学号登录信息(学校/学号/密码),请在浏览器中手动登录."
            if creds.mode == "student"
            else "配置文件未填写账号密码,请在浏览器中手动登录."
        )
        log.info(missing_hint, shift=True)
        log.event("自动登录", 方式="手动", 原因="未配置登录凭据")
        log.event("人工介入", 状态="需要", 原因=missing_hint)

    login_timeout_ms = _resolve_login_timeout_ms(config)
    slider_available = _has_slider_modules(modules) or (
        slider_verify is not _ORIGINAL_SLIDER_VERIFY
    )
    captcha_task = None
    if config.enableAutoCaptcha:
        log.event("滑块任务", 状态="启动")
        captcha_task = asyncio.create_task(
            slider_verify(page, modules or [None, None])
        )
    error_task = (
        asyncio.create_task(
            report_login_error_later(page, captcha_task=captcha_task, logger=logger)
        )
        if login_submitted
        else None
    )
    guard_task = (
        asyncio.create_task(
            _guard_login_captcha(
                page,
                modules,
                first_task=captcha_task,
                config=config,
                fail_fast=login_timeout_ms is not None,
                allow_resubmit=login_submitted,
                logger=logger,
            )
        )
        if config.enableAutoCaptcha and login_submitted and slider_available
        else None
    )

    try:
        await _wait_login_with_captcha_guard(page, login_timeout_ms, guard_task)
    except (CaptchaBlockedError, TimeoutError, asyncio.TimeoutError) as exc:
        for task in (error_task, captcha_task, guard_task):
            if task and not task.done():
                task.cancel()
        pending = [task for task in (error_task, captcha_task, guard_task) if task]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        current_url, detail, unsupported, blocked, screenshot_path = (
            await _capture_login_timeout_diagnostics(page, log)
        )
        reason_parts = []
        if isinstance(exc, CaptchaBlockedError):
            reason_parts.append(f"登录被安全验证弹窗阻断({exc})")
        elif login_timeout_ms is not None:
            reason_parts.append(
                f"等待登录超时({login_timeout_ms / 1000:g}s), 当前地址: {current_url or '未知'}"
            )
        else:
            reason_parts.append(f"登录等待异常中断, 当前地址: {current_url or '未知'}")
        if blocked and not isinstance(exc, CaptchaBlockedError):
            reason_parts.append("页面仍被安全验证弹窗拦截")
        if unsupported:
            reason_parts.append(f"需要人工验证({unsupported})")
        if detail:
            reason_parts.append(f"页面提示: {detail}")
        if screenshot_path:
            reason_parts.append(f"诊断截图: {screenshot_path}")
        summary = "; ".join(reason_parts)
        _log_error(log, summary)
        log.event(
            "登录被阻断" if isinstance(exc, CaptchaBlockedError) else "登录超时",
            超时秒=round(login_timeout_ms / 1000, 1) if login_timeout_ms else 0,
            地址=current_url,
            安全验证拦截=bool(blocked),
            验证轮次=getattr(exc, "rounds", 0),
            验证类型=unsupported or "",
            页面提示=detail or "",
            截图=screenshot_path or "",
        )
        raise TimeoutError(summary) from exc
    finally:
        for task in (error_task, captcha_task, guard_task):
            if task and not task.done():
                task.cancel()
        pending = [task for task in (error_task, captcha_task, guard_task) if task]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    log.event("登录完成", 耗时=f"{time.time() - wait_start:.1f}s", 地址=page.url)
    log.event("人工介入", 状态="已解除", 原因="登录完成")
    await persist_login_cookies(context, ctx=ctx, logger=logger)
    log.info(f"已保存登录凭证到: {cookie_path},下次可免密登录.")


def _verify_cookie_status(cookies, proxy: str = "", *, logger=None) -> SessionStatus:
    """使用 CAS + getLoginUserInfo 二次校验 Cookie 状态，异常时视为不可用避免误删凭证。"""
    try:
        with ZhsApiClient(cookies, proxy=proxy) as client:
            return client.verify_session_status()
    except Exception as exc:
        (logger if logger is not None else _get_logger()).debug(
            f"二次校验 Cookie 会话状态失败: {exc}"
        )
        return SessionStatus.UNAVAILABLE


async def ensure_login(
    context: BrowserContext,
    page: Page,
    cookies,
    config,
    modules=None,
    *,
    ctx: RunContext | None = None,
    logger=None,
) -> bool:
    log = logger if logger is not None else _get_logger()
    cookie_path = _get_cookie_path(ctx)
    if cookies:
        log.info("正在校验 Cookies 登录状态...")
        await page.goto(config.login_url, wait_until="domcontentloaded")
        try:
            await wait_for_login_complete(page, timeout=10000)
        except TimeoutError:
            pass
        if not is_login_page(page.url):
            log.info("使用Cookies登录成功!")
            log.event("登录状态", 结果="Cookies 有效", 地址=page.url)
            await persist_login_cookies(context, ctx=ctx, logger=logger)
            return True
        status = await asyncio.to_thread(
            _verify_cookie_status, cookies, getattr(config, "proxy", "")
        )
        if status is SessionStatus.EXPIRED:
            log.warn("检测到 Cookies 已失效, 将重新登录.", shift=True)
            log.event("登录状态", 结果="Cookies 失效", 地址=page.url)
            clear_cookies(cookie_path)
            from modules.captcha.yidun_fp import clear_session_fp

            clear_session_fp(context)
            remember_login_cookies(None, ctx=ctx)
            cookies = None
            clear_ctx_cookies = getattr(context, "clear_cookies", None)
            if callable(clear_ctx_cookies):
                try:
                    await clear_ctx_cookies()
                except Exception as exc:
                    log.debug(f"清理浏览器上下文 Cookies 失败: {exc}")
            if is_login_page(page.url):
                try:
                    await page.goto(config.login_url, wait_until="domcontentloaded")
                except Exception as exc:
                    log.debug(f"失效凭证清理后刷新登录页失败: {exc}")
        elif status is SessionStatus.UNAVAILABLE:
            log.warn(
                "校验登录状态时网络波动或服务端异常, 已保留本地 Cookies 不予删除, 将继续登录流程.",
                shift=True,
            )
            log.event("登录状态", 结果="校验不可用(保留Cookies)", 地址=page.url)
        else:
            log.warn(
                "服务端会话仍有效但登录页跳转超时, 已保留本地 Cookies 不予删除, 将继续等待登录.",
                shift=True,
            )
            log.event("登录状态", 结果="页面超时(保留Cookies)", 地址=page.url)

    if not has_auto_login_credentials(config):
        log.info("请手动填写登录信息...")
    log.info("正在等待登录完成...")
    if logger is not None:
        await auto_login(context, page, config, modules, ctx=ctx, logger=logger)
    else:
        await auto_login(context, page, config, modules, ctx=ctx)
    log.info("登录成功!")
    return False


async def maybe_qr_login(
    config, cookies, *, ctx: RunContext | None = None, logger=None
):
    """启用二维码登录且本地无可用 Cookie 时，先通过终端/图片扫码换取 Cookies。"""
    if cookies or not getattr(config, "qr_login", False):
        return cookies
    log = logger if logger is not None else _get_logger()
    cookie_path = _get_cookie_path(ctx)
    log.info("已启用二维码登录，正在获取智慧树登录二维码...", shift=True)
    show_in_terminal = bool(
        getattr(config, "qr_terminal", False) or not getattr(config, "qr_save_dir", "")
    )
    new_cookies = await asyncio.to_thread(
        qr_login_for_cookies,
        show_in_terminal=show_in_terminal,
        ensure_unicode=bool(getattr(config, "qr_unicode", False)),
        save_dir=getattr(config, "qr_save_dir", ""),
        proxy=getattr(config, "proxy", ""),
        logger=log,
    )
    if new_cookies:
        try:
            save_cookies(new_cookies, cookie_path)
            remember_login_cookies(new_cookies, ctx=ctx)
            log.info(
                f"二维码登录成功，已保存 {len(new_cookies)} 条凭证到: {cookie_path}",
                shift=True,
            )
        except Exception as exc:
            log.log_exception("保存二维码登录 Cookies 失败.", exc)
    return new_cookies


def save_credentials_to_config(
    config_path: str, username: str, password: str, *, logger=None
) -> bool:
    """把账号密码写回 config.ini, 只替换目标行, 保留文件中的其余内容和注释。"""
    log = logger if logger is not None else _get_logger()
    raw = None
    used_encoding = "utf-8"
    for encoding in ("utf-8-sig", "gbk"):
        try:
            with open(config_path, encoding=encoding) as file:
                raw = file.read()
            # utf-8-sig 仅用于剥离 BOM, 回写统一用 utf-8, 避免给原文件追加 BOM
            used_encoding = "utf-8" if encoding == "utf-8-sig" else encoding
            break
        except UnicodeDecodeError:
            continue
    if raw is None:
        log.warn("配置文件读取失败,账号密码仅本次运行生效.", shift=True)
        return False

    def replace_field(text: str, key: str, value: str) -> str:
        # 只匹配行内空白: \s 会吞掉换行, 导致下一行被整体替换掉
        pattern = re.compile(rf"(?m)^([ \t]*{key}[ \t]*=[ \t]*).*$")
        if pattern.search(text):
            return pattern.sub(lambda match: match.group(1) + value, text, count=1)
        if "[user-account]" in text:
            return text.replace("[user-account]", f"[user-account]\n{key} = {value}", 1)
        return text.rstrip("\r\n") + f"\n[user-account]\n{key} = {value}\n"

    raw = replace_field(raw, "username", username)
    raw = replace_field(raw, "password", password)
    try:
        with open(config_path, "w", encoding=used_encoding) as file:
            file.write(raw)
    except OSError as exc:
        log.log_exception("保存账号密码到配置文件失败.", exc)
        return False
    return True


def ensure_credentials(config, *, logger=None) -> None:
    """配置文件未填登录凭据时, 在终端引导输入并回存, 之后即可全自动登录。"""
    if has_auto_login_credentials(config):
        return
    if not config.config_path or not sys.stdin.isatty() or not sys.stdout.isatty():
        return
    log = logger if logger is not None else _get_logger()
    try:
        log.info("配置文件未填写账号密码,现在输入一次即可永久自动登录(直接回车可跳过).", shift=True)
        username = input("请输入账号(手机号): ").strip()
        if not username:
            return
        password = getpass.getpass("请输入密码: ").strip()
        if not password:
            return
    except (EOFError, KeyboardInterrupt):
        log.info("", shift=True)
        return
    if save_credentials_to_config(config.config_path, username, password, logger=log):
        log.event("自动登录", 方式="账号密码", 状态="已保存到配置文件", 文件=config.config_path)
    config.username = username
    config.password = password
    log.info("已记录本次输入的账号密码,正在自动登录...")
