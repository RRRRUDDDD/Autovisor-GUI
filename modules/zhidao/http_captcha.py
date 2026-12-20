# encoding=utf-8
"""知到接口纯 HTTP 易盾无感解锁与 code=-12 重试协作器."""
from __future__ import annotations

import inspect

from modules.logger import Logger
from modules.captcha.yidun_fp import get_session_fp, is_valid_fp, normalize_fp
from modules.captcha.yidun_http import (
    DEFAULT_ZHIDAO_REFERER,
    CaptchaTrigger,
    YidunHttpSolver,
)
from modules.zhidao_homework_api import validate_slide_token_passed
from modules.zhs_api import CaptchaRequiredError

_default_logger = Logger()


class HttpCaptchaHelper:
    """封装 code=-12 检测、fp 解析、纯 HTTP 易盾求解与 validateSlideToken 上报."""

    def __init__(
        self,
        *,
        captcha_solver=None,
        fp_provider=None,
        enable_http_captcha: bool = True,
        http_proxy: str = "",
        http_user_agent: str = "",
        logger_getter=None,
    ):
        self.captcha_solver = captcha_solver
        self.fp_provider = fp_provider
        self.enable_http_captcha = bool(enable_http_captcha)
        self.http_proxy = str(http_proxy or "").strip()
        self.http_user_agent = str(http_user_agent or "").strip()
        self._logger_getter = logger_getter or (lambda: _default_logger)

    @property
    def _log(self):
        return self._logger_getter()

    @staticmethod
    def is_minus_12_captcha(exc: CaptchaRequiredError) -> bool:
        code = getattr(exc, "code", None)
        if code is not None:
            return str(code).strip() == "-12"
        text = str(exc)
        return "code=-12" in text or "code: -12" in text

    def resolve_http_fp(self) -> str | None:
        raw = None
        if callable(self.fp_provider):
            try:
                raw = self.fp_provider()
            except Exception as exc:
                self._log.debug(f"fp_provider 获取指纹失败: {exc}")
                raw = None
        else:
            raw = get_session_fp()
        fp_value = normalize_fp(raw)
        return fp_value if is_valid_fp(fp_value) else None

    def invoke_solver(self, trigger: CaptchaTrigger, fp_value: str):
        solver = self.captcha_solver
        if solver is None:
            solver = YidunHttpSolver(
                fp_provider=lambda: fp_value,
                proxy=self.http_proxy,
                user_agent=self.http_user_agent,
            )
            return solver.solve(trigger, fp=fp_value)
        solve_fn = getattr(solver, "solve", solver)
        try:
            params = inspect.signature(solve_fn).parameters
            if "fp" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                return solve_fn(trigger, fp=fp_value)
        except (TypeError, ValueError):
            pass
        return solve_fn(trigger)

    def try_unlock(
        self,
        api,
        *,
        recruit_id,
        exam_id,
        referer: str = DEFAULT_ZHIDAO_REFERER,
        is_cancelled=None,
    ) -> bool:
        """捕获 code=-12 且具备有效 fp 时走纯 HTTP 易盾求解并上报 validateSlideToken。"""
        if not self.enable_http_captcha or (callable(is_cancelled) and is_cancelled()):
            return False
        validate_fn = getattr(api, "validate_slide_token", None)
        if not callable(validate_fn):
            return False
        recruit_str = str(recruit_id or "").strip()
        exam_str = str(exam_id or "").strip()
        if not recruit_str or not exam_str:
            return False
        fp_value = self.resolve_http_fp()
        if not fp_value:
            return False

        trigger = CaptchaTrigger(
            kind="click",
            referer=referer or DEFAULT_ZHIDAO_REFERER,
        )
        try:
            solution = self.invoke_solver(trigger, fp_value)
        except Exception as exc:
            self._log.warn(f"纯 HTTP 易盾求解异常，静默回退浏览器处理: {exc}")
            return False
        validate_token = str(getattr(solution, "validate", "") or "").strip()
        if not validate_token:
            self._log.debug("纯 HTTP 易盾未返回有效 validate，静默回退浏览器处理.")
            return False

        try:
            response = validate_fn(
                recruit_id=recruit_str,
                exam_id=exam_str,
                token=validate_token,
            )
        except Exception as exc:
            self._log.warn(f"validateSlideToken 上报异常，静默回退浏览器处理: {exc}")
            return False

        if validate_slide_token_passed(response):
            self._log.info("纯 HTTP 易盾验证通过并完成风控解锁，重试原请求...")
            return True
        self._log.warn("validateSlideToken 校验未通过，静默回退浏览器处理.")
        return False

    def call_with_captcha(
        self,
        call_fn,
        *,
        api,
        recruit_id,
        exam_id,
        referer: str = DEFAULT_ZHIDAO_REFERER,
        is_cancelled=None,
        try_unlock_fn=None,
    ):
        """执行知到接口请求；若遇 code=-12 且本地有有效 fp 则无感解锁并重试一次。"""
        try:
            return call_fn()
        except CaptchaRequiredError as exc:
            if not self.is_minus_12_captcha(exc):
                raise
            unlock = try_unlock_fn or (
                lambda **kw: self.try_unlock(api, is_cancelled=is_cancelled, **kw)
            )
            if not unlock(
                recruit_id=recruit_id,
                exam_id=exam_id,
                referer=referer,
            ):
                raise
            return call_fn()
