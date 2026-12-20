import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules import auth_flow, slider


class _FakeLog:
    def __init__(self, filename=""):
        self.filename = filename
        self.infos = []
        self.warns = []
        self.errors = []
        self.events = []

    def info(self, msg, **_kwargs):
        self.infos.append(msg)

    def warn(self, msg, **_kwargs):
        self.warns.append(msg)

    def error(self, msg, **_kwargs):
        self.errors.append(msg)

    def debug(self, *_args, **_kwargs):
        pass

    def event(self, name, **fields):
        self.events.append((name, fields))

    def log_exception(self, msg, exc):
        self.errors.append(f"{msg}: {exc}")


class _FakePage:
    def __init__(self, url="https://login.zhihuishu.com/?origin=zhs"):
        self.url = url

    async def screenshot(self, path, full_page=False):
        Path(path).write_bytes(b"png")

    async def wait_for_timeout(self, _ms):
        return None


class _FakeRoot:
    def __init__(self, class_name, visible=True):
        self._class_name = class_name
        self._visible = visible

    async def get_attribute(self, _name):
        return self._class_name

    async def is_visible(self):
        return self._visible


class _FakeRoots:
    def __init__(self, roots):
        self._roots = list(roots)

    async def count(self):
        return len(self._roots)

    def nth(self, index):
        return self._roots[index]


class _FakeTarget:
    def __init__(self, roots):
        self._roots = roots

    def locator(self, _selector):
        return _FakeRoots(self._roots)


class WaitVerifyResultTests(unittest.TestCase):
    def test_transient_disappearance_is_not_treated_as_success(self):
        states = [True, False, True, True, True, True]

        async def _visible(_target):
            return states.pop(0) if states else True

        with (
            mock.patch.object(slider, "_puzzle_visible", side_effect=_visible),
            mock.patch.object(slider, "_visible_tip", new=mock.AsyncMock(return_value="")),
            mock.patch.object(slider, "_root_error_state", new=mock.AsyncMock(return_value=False)),
        ):
            ok = asyncio.run(
                slider._wait_verify_result(object(), timeout_ms=900, settle_ms=400)
            )
        self.assertFalse(ok)

    def test_sustained_disappearance_marks_success(self):
        with (
            mock.patch.object(slider, "_puzzle_visible", new=mock.AsyncMock(return_value=False)),
            mock.patch.object(slider, "_root_error_state", new=mock.AsyncMock(return_value=False)),
        ):
            started = time.monotonic()
            ok = asyncio.run(
                slider._wait_verify_result(object(), timeout_ms=4000, settle_ms=300)
            )
            elapsed = time.monotonic() - started
        self.assertTrue(ok)
        self.assertLess(elapsed, 2.0)

    def test_error_state_fails_fast(self):
        with (
            mock.patch.object(slider, "_puzzle_visible", new=mock.AsyncMock(return_value=True)),
            mock.patch.object(
                slider,
                "_visible_tip",
                new=mock.AsyncMock(return_value="向右拖动滑块填充拼图"),
            ),
            mock.patch.object(slider, "_root_error_state", new=mock.AsyncMock(return_value=True)),
        ):
            started = time.monotonic()
            ok = asyncio.run(
                slider._wait_verify_result(object(), timeout_ms=4000, settle_ms=1200)
            )
            elapsed = time.monotonic() - started
        self.assertFalse(ok)
        self.assertLess(elapsed, 1.0)


class RootErrorStateTests(unittest.TestCase):
    def test_detects_visible_error_root(self):
        target = _FakeTarget(
            [_FakeRoot("yidun yidun--light yidun--popup yidun--jigsaw yidun--error")]
        )
        self.assertTrue(asyncio.run(slider._root_error_state(target)))

    def test_ignores_hidden_or_healthy_root(self):
        hidden = _FakeTarget([_FakeRoot("yidun yidun--error", visible=False)])
        healthy = _FakeTarget([_FakeRoot("yidun yidun--jigsaw")])
        self.assertFalse(asyncio.run(slider._root_error_state(hidden)))
        self.assertFalse(asyncio.run(slider._root_error_state(healthy)))

    def test_swallows_locator_errors(self):
        class _Broken:
            def locator(self, _selector):
                raise RuntimeError("detached")

        self.assertFalse(asyncio.run(slider._root_error_state(_Broken())))


class CaptchaGuardTests(unittest.TestCase):
    def test_reengages_once_then_returns_after_login(self):
        page = _FakePage()
        calls = []
        log = _FakeLog()

        async def _solve(_page, _modules, **kwargs):
            calls.append(kwargs)
            page.url = "https://www.zhihuishu.com/"
            return True

        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=log),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(auth_flow, "slider_verify", side_effect=_solve),
        ):
            asyncio.run(
                auth_flow._guard_login_captcha(
                    page, None, max_rounds=3, poll_seconds=0.01
                )
            )

        self.assertEqual(len(calls), 1)
        self.assertIn("appear_timeout_ms", calls[0])
        self.assertTrue(any(name == "滑块任务" for name, _ in log.events))

    def test_returns_without_solving_when_login_page_left(self):
        page = _FakePage("https://onlineweb.zhihuishu.com/onlinestu")
        log = _FakeLog()
        solve = mock.AsyncMock(return_value=True)
        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=log),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(auth_flow, "slider_verify", new=solve),
        ):
            asyncio.run(
                auth_flow._guard_login_captcha(
                    page, None, max_rounds=3, poll_seconds=0.01
                )
            )
        solve.assert_not_awaited()

    def test_raises_when_rounds_are_exhausted(self):
        page = _FakePage()
        log = _FakeLog()
        solve = mock.AsyncMock(return_value=True)
        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=log),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(auth_flow, "slider_verify", new=solve),
        ):
            with self.assertRaises(auth_flow.CaptchaBlockedError) as ctx:
                asyncio.run(
                    auth_flow._guard_login_captcha(
                        page, None, max_rounds=2, poll_seconds=0.01
                    )
                )
        self.assertEqual(ctx.exception.rounds, 2)
        self.assertEqual(solve.await_count, 2)
        self.assertIn("2 轮", str(ctx.exception))

    def test_raises_immediately_when_a_round_reports_failure(self):
        page = _FakePage()
        log = _FakeLog()
        solve = mock.AsyncMock(return_value=False)
        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=log),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(auth_flow, "slider_verify", new=solve),
        ):
            with self.assertRaises(auth_flow.CaptchaBlockedError):
                asyncio.run(
                    auth_flow._guard_login_captcha(
                        page, None, max_rounds=4, poll_seconds=0.01
                    )
                )
        self.assertEqual(solve.await_count, 1)

    def test_waits_for_first_task_before_reengaging(self):
        page = _FakePage()
        log = _FakeLog()
        solve = mock.AsyncMock(return_value=True)

        async def _main():
            task = asyncio.create_task(asyncio.sleep(0.2))
            guard = asyncio.create_task(
                auth_flow._guard_login_captcha(
                    page, None, first_task=task, max_rounds=2, poll_seconds=0.01
                )
            )
            await asyncio.sleep(0.05)
            self.assertEqual(solve.await_count, 0)
            page.url = "https://www.zhihuishu.com/"
            await guard
            await task

        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=log),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(auth_flow, "slider_verify", new=solve),
        ):
            asyncio.run(_main())
        solve.assert_not_awaited()


    def test_resubmits_login_when_captcha_closes_after_failure(self):
        page = _FakePage()
        log = _FakeLog()
        state = {"visible": False}
        resubmit = mock.AsyncMock()
        solve_calls = []

        async def _resubmit(_page, _user, _pwd):
            state["visible"] = True

        resubmit.side_effect = _resubmit

        async def _solve(_page, _modules, **_kwargs):
            solve_calls.append(1)
            page.url = "https://www.zhihuishu.com/"
            return True

        async def _visible(_page):
            return state["visible"]

        async def _main():
            first = asyncio.create_task(asyncio.sleep(0, result=False))
            await first
            await auth_flow._guard_login_captcha(
                page,
                None,
                first_task=first,
                config=SimpleNamespace(username="u", password="p"),
                max_rounds=2,
                max_submits=2,
                poll_seconds=0.01,
            )

        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=log),
            mock.patch.object(auth_flow, "captcha_visible", side_effect=_visible),
            mock.patch.object(auth_flow, "slider_verify", side_effect=_solve),
            mock.patch.object(
                auth_flow, "perform_password_login", new=resubmit
            ),
        ):
            asyncio.run(_main())

        resubmit.assert_awaited_once_with(page, "u", "p")
        self.assertEqual(len(solve_calls), 1)
        self.assertTrue(any(name == "登录重试" for name, _ in log.events))

    def test_raises_when_submit_budget_exhausted(self):
        page = _FakePage()
        resubmit = mock.AsyncMock()

        async def _main():
            first = asyncio.create_task(asyncio.sleep(0, result=False))
            await first
            with self.assertRaises(auth_flow.CaptchaBlockedError) as ctx:
                await auth_flow._guard_login_captcha(
                    page,
                    None,
                    first_task=first,
                    config=SimpleNamespace(username="u", password="p"),
                    max_rounds=2,
                    max_submits=1,
                    poll_seconds=0.01,
                )
            return str(ctx.exception)

        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=_FakeLog()),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=False)
            ),
            mock.patch.object(
                auth_flow, "perform_password_login", new=resubmit
            ),
        ):
            message = asyncio.run(_main())
        resubmit.assert_not_awaited()
        self.assertIn("未通过", message)

    def test_raises_when_resubmit_produces_no_captcha(self):
        page = _FakePage()
        resubmit = mock.AsyncMock()

        async def _main():
            first = asyncio.create_task(asyncio.sleep(0, result=False))
            await first
            with self.assertRaises(auth_flow.CaptchaBlockedError) as ctx:
                await auth_flow._guard_login_captcha(
                    page,
                    None,
                    first_task=first,
                    config=SimpleNamespace(username="u", password="p"),
                    max_rounds=2,
                    max_submits=3,
                    poll_seconds=0.01,
                )
            return str(ctx.exception)

        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=_FakeLog()),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=False)
            ),
            mock.patch.object(
                auth_flow, "perform_password_login", new=resubmit
            ),
            mock.patch.object(auth_flow, "CAPTCHA_GUARD_RESUBMIT_WAIT_SECONDS", 0.05),
        ):
            message = asyncio.run(_main())
        resubmit.assert_awaited_once()
        self.assertIn("重新提交", message)

    def test_raises_when_credentials_missing_for_resubmit(self):
        page = _FakePage()

        async def _main():
            first = asyncio.create_task(asyncio.sleep(0, result=False))
            await first
            with self.assertRaises(auth_flow.CaptchaBlockedError) as ctx:
                await auth_flow._guard_login_captcha(
                    page,
                    None,
                    first_task=first,
                    config=None,
                    max_rounds=2,
                    max_submits=3,
                    poll_seconds=0.01,
                )
            return str(ctx.exception)

        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=_FakeLog()),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=False)
            ),
        ):
            message = asyncio.run(_main())
        self.assertIn("缺少账号密码", message)


class AutoLoginCaptchaBlockedTests(unittest.TestCase):
    def test_fails_fast_without_waiting_full_timeout(self):
        async def _never_complete(_page, timeout=None):
            await asyncio.sleep(3600)

        async def _solve(*_args, **_kwargs):
            return True

        with tempfile.TemporaryDirectory() as tmp:
            log = _FakeLog(os.path.join(tmp, "LogTest.txt"))
            cfg = SimpleNamespace(
                login_url="https://passport.zhihuishu.com/login",
                username="u",
                password="p",
                enableAutoCaptcha=True,
                login_timeout_seconds=120.0,
            )
            with (
                mock.patch.object(auth_flow, "_get_logger", return_value=log),
                mock.patch.object(
                    auth_flow, "perform_password_login", new=mock.AsyncMock()
                ),
                mock.patch.object(
                    auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
                ),
                mock.patch.object(auth_flow, "slider_verify", side_effect=_solve),
                mock.patch.object(
                    auth_flow, "wait_for_login_complete", side_effect=_never_complete
                ),
                mock.patch.object(auth_flow, "CAPTCHA_GUARD_POLL_SECONDS", 0.01),
                mock.patch.object(auth_flow, "CAPTCHA_GUARD_MAX_ROUNDS", 2),
            ):
                started = time.monotonic()
                with self.assertRaises(auth_flow.TimeoutError) as ctx:
                    asyncio.run(auth_flow.auto_login(object(), _FakePage(), cfg))
                elapsed = time.monotonic() - started
            shots = [f for f in os.listdir(tmp) if f.startswith("login_timeout_")]

        message = str(ctx.exception)
        self.assertIn("安全验证", message)
        self.assertIn("诊断截图", message)
        self.assertLess(elapsed, 15.0)
        self.assertEqual(len(shots), 1)
        self.assertTrue(any(name == "登录被阻断" for name, _ in log.events))


if __name__ == "__main__":
    unittest.main()
