import unittest
from unittest import mock

from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

from modules.login import (
    LOGIN_ERROR_SELECTORS,
    LOGIN_TAB_SELECTOR,
    is_login_page,
    perform_password_login,
    wait_for_login_page_settled,
)
from modules.slider import image_to_display_point
from modules.browser import _launch_args, create_browser_session


class _FakeLocator:
    def __init__(self, count_val=0, visible=False, checked=True):
        self._count = count_val
        self._visible = visible
        self._checked = checked
        self.clicked = False
        self.evaluated = False

    @property
    def first(self):
        return self

    async def count(self):
        return self._count

    async def is_visible(self):
        return self._visible

    async def click(self, timeout=None):
        self.clicked = True

    async def is_checked(self):
        return self._checked

    async def evaluate(self, script):
        self.evaluated = True
        self._checked = True


class _FakeElement:
    def __init__(self, fail_once=None):
        self.value = None
        self.clicked = False
        self._fail_once = fail_once

    async def fill(self, value):
        if self._fail_once:
            err = self._fail_once
            self._fail_once = None
            raise err
        self.value = value

    async def click(self, timeout=None):
        self.clicked = True


class _FakePage:
    def __init__(self, url, elements, redirect_to=None):
        self.url = url
        self._elements = elements
        self._redirect_to = redirect_to
        self.checkbox = _FakeLocator(count_val=1, visible=False, checked=False)
        self.tab = _FakeLocator(count_val=1, visible=True)

    async def wait_for_url(self, predicate, wait_until=None, timeout=None):
        if self._redirect_to:
            self.url = self._redirect_to
            self._redirect_to = None
            return
        raise PlaywrightTimeoutError("timeout")

    def locator(self, selector):
        if "el-checkbox__original" in selector:
            return self.checkbox
        return self.tab

    async def wait_for_selector(self, selector, state=None, timeout=None):
        return self._elements[selector]

    async def wait_for_timeout(self, ms):
        return None


class LoginUrlTests(unittest.TestCase):
    def test_recognizes_current_and_legacy_login_hosts(self):
        self.assertTrue(is_login_page("https://login.zhihuishu.com/?origin=zhs"))
        self.assertTrue(is_login_page("https://passport.zhihuishu.com/login"))

    def test_rejects_authenticated_destination_hosts(self):
        self.assertFalse(is_login_page("https://www.zhihuishu.com/"))
        self.assertFalse(is_login_page("https://onlineweb.zhihuishu.com/"))

    def test_does_not_match_login_text_outside_the_hostname(self):
        self.assertFalse(is_login_page("https://example.com/login.zhihuishu.com"))

    def test_selectors_support_new_element_plus_login_page(self):
        self.assertIn("tab-1.1", LOGIN_TAB_SELECTOR)
        self.assertIn(".el-message__content", LOGIN_ERROR_SELECTORS)
        self.assertIn(".el-form-item__error", LOGIN_ERROR_SELECTORS)

    def test_converts_opencv_point_to_display_coordinates(self):
        self.assertEqual(
            image_to_display_point((240, 120), 480, 240, 400, 200),
            (200, 100),
        )

    def test_browser_starts_maximized(self):
        from types import SimpleNamespace
        import os

        launch = _launch_args(SimpleNamespace(driver="chrome", exe_path="", proxy=""))
        self.assertIn("--window-position=0,0", launch["args"])
        self.assertIn("--no-default-browser-check", launch["args"])
        self.assertIn("--no-first-run", launch["args"])
        if os.name == "nt":
            self.assertIn("--start-maximized", launch["args"])
        self.assertIn(("viewport",), create_browser_session.__code__.co_consts)


class PasswordLoginFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_passport_redirect_before_filling(self):
        user_el = _FakeElement()
        pwd_el = _FakeElement()
        submit_el = _FakeElement()
        from modules.login import (
            LOGIN_PASSWORD_SELECTOR,
            LOGIN_SUBMIT_SELECTOR,
            LOGIN_USERNAME_SELECTOR,
        )

        page = _FakePage(
            "https://passport.zhihuishu.com/login",
            {
                LOGIN_USERNAME_SELECTOR: user_el,
                LOGIN_PASSWORD_SELECTOR: pwd_el,
                LOGIN_SUBMIT_SELECTOR: submit_el,
            },
            redirect_to="https://login.zhihuishu.com/?origin=zhs",
        )
        await perform_password_login(page, "13800138000", "secret")
        self.assertEqual(page.url, "https://login.zhihuishu.com/?origin=zhs")
        self.assertEqual(user_el.value, "13800138000")
        self.assertEqual(pwd_el.value, "secret")
        self.assertTrue(page.checkbox.evaluated)
        self.assertTrue(submit_el.clicked)

    async def test_retries_once_on_navigation_context_destroyed(self):
        user_el = _FakeElement(
            fail_once=PlaywrightError(
                "Execution context was destroyed, most likely because of a navigation"
            )
        )
        pwd_el = _FakeElement()
        submit_el = _FakeElement()
        from modules.login import (
            LOGIN_PASSWORD_SELECTOR,
            LOGIN_SUBMIT_SELECTOR,
            LOGIN_USERNAME_SELECTOR,
        )

        page = _FakePage(
            "https://login.zhihuishu.com/?origin=zhs",
            {
                LOGIN_USERNAME_SELECTOR: user_el,
                LOGIN_PASSWORD_SELECTOR: pwd_el,
                LOGIN_SUBMIT_SELECTOR: submit_el,
            },
        )
        await perform_password_login(page, "13800138000", "secret")
        self.assertEqual(user_el.value, "13800138000")
        self.assertEqual(pwd_el.value, "secret")
        self.assertTrue(submit_el.clicked)

    async def test_settle_helper_skips_when_already_on_new_login(self):
        page = _FakePage("https://login.zhihuishu.com/?origin=zhs", {})
        with mock.patch.object(page, "wait_for_url", side_effect=AssertionError("should not wait")):
            await wait_for_login_page_settled(page)


class AuthFlowTimeoutAndDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_login_error_later_waits_for_captcha_task(self):
        import asyncio
        from modules import auth_flow

        class _FakeLog:
            def __init__(self):
                self.warns = []

            def warn(self, msg, **_kw):
                self.warns.append(msg)

        class _FakeLoginPage:
            url = "https://login.zhihuishu.com/?origin=zhs"

            async def wait_for_timeout(self, _ms):
                return None

        fake_log = _FakeLog()
        captcha_done = False

        async def _fake_captcha():
            nonlocal captcha_done
            await asyncio.sleep(0)
            captcha_done = True
            return True

        task = asyncio.create_task(_fake_captcha())
        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=fake_log),
            mock.patch.object(
                auth_flow,
                "captcha_visible",
                new=mock.AsyncMock(side_effect=[True, False]),
            ),
            mock.patch.object(
                auth_flow, "describe_login_error", new=mock.AsyncMock(return_value="账号或密码错误")
            ),
        ):
            await auth_flow.report_login_error_later(_FakeLoginPage(), captcha_task=task)

        self.assertTrue(captcha_done)
        self.assertTrue(any("账号或密码错误" in msg for msg in fake_log.warns))

    async def test_report_login_error_later_does_not_block_when_no_captcha_visible(self):
        import asyncio
        from modules import auth_flow

        class _FakeLog:
            def __init__(self):
                self.warns = []

            def warn(self, msg, **_kw):
                self.warns.append(msg)

        class _FakeLoginPage:
            url = "https://login.zhihuishu.com/?origin=zhs"

            async def wait_for_timeout(self, _ms):
                return None

        fake_log = _FakeLog()
        never_done = asyncio.create_task(asyncio.sleep(3600))
        try:
            with (
                mock.patch.object(auth_flow, "_get_logger", return_value=fake_log),
                mock.patch.object(
                    auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=False)
                ),
                mock.patch.object(
                    auth_flow,
                    "describe_login_error",
                    new=mock.AsyncMock(return_value="账号或密码错误"),
                ),
            ):
                await asyncio.wait_for(
                    auth_flow.report_login_error_later(
                        _FakeLoginPage(), captcha_task=never_done
                    ),
                    timeout=1.0,
                )
            self.assertFalse(never_done.done())
            self.assertTrue(any("账号或密码错误" in msg for msg in fake_log.warns))
        finally:
            never_done.cancel()
            await asyncio.gather(never_done, return_exceptions=True)

    async def test_auto_login_raises_timeout_with_diagnostics_and_screenshot(self):
        import os
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from modules import auth_flow

        class _FakeLog:
            def __init__(self, filename):
                self.filename = filename
                self.errors = []
                self.events = []

            def info(self, *_a, **_kw):
                pass

            def warn(self, msg, **_kw):
                self.errors.append(msg)

            def error(self, msg, **_kw):
                self.errors.append(msg)

            def event(self, name, **fields):
                self.events.append((name, fields))

        class _FakeTimeoutPage:
            url = "https://login.zhihuishu.com/?origin=zhs"

            async def screenshot(self, path, full_page=False):
                Path(path).write_bytes(b"png")

            async def wait_for_timeout(self, _ms):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            fake_log = _FakeLog(os.path.join(tmp, "LogTest.txt"))
            cfg = SimpleNamespace(
                login_url="https://passport.zhihuishu.com/login",
                username="u",
                password="p",
                enableAutoCaptcha=False,
                login_timeout_seconds=1.5,
            )
            with (
                mock.patch.object(auth_flow, "_get_logger", return_value=fake_log),
                mock.patch.object(auth_flow, "perform_password_login", new=mock.AsyncMock()),
                mock.patch.object(auth_flow, "wait_for_login_complete", side_effect=PlaywrightTimeoutError("timeout")),
                mock.patch.object(
                    auth_flow,
                    "describe_login_error",
                    new=mock.AsyncMock(return_value="请先完成短信验证"),
                ),
                mock.patch("modules.slider.describe_unsupported_mode", new=mock.AsyncMock(return_value="短信验证")),
            ):
                with self.assertRaises(PlaywrightTimeoutError) as ctx_err:
                    await auth_flow.auto_login(object(), _FakeTimeoutPage(), cfg)

            msg = str(ctx_err.exception)
            self.assertIn("等待登录超时(1.5s)", msg)
            self.assertIn("请先完成短信验证", msg)
            self.assertIn("短信验证", msg)
            shots = [f for f in os.listdir(tmp) if f.startswith("login_timeout_") and f.endswith(".png")]
            self.assertEqual(len(shots), 1)
            self.assertTrue(any(name == "登录超时" for name, _ in fake_log.events))


class LoginTimeoutConfigTests(unittest.TestCase):
    def test_apply_cli_overrides_sets_and_validates_login_timeout(self):
        from types import SimpleNamespace
        from modules.configs import Config, ConfigError

        cfg = Config()
        cfg.apply_cli_overrides(SimpleNamespace(login_timeout=90))
        self.assertEqual(cfg.login_timeout_seconds, 90.0)
        with self.assertRaises(ConfigError):
            cfg.apply_cli_overrides(SimpleNamespace(login_timeout=-1))


class StudentLoginUnifiedFlowTests(unittest.IsolatedAsyncioTestCase):
    def test_resolve_login_credentials_and_config_parsing(self):
        import os
        import tempfile
        from types import SimpleNamespace
        from modules.configs import CONFIG_TEMPLATE, Config
        from modules.login import has_auto_login_credentials, resolve_login_credentials

        student_cfg = SimpleNamespace(
            login_mode="student",
            username="13800138000",
            school_id="1001",
            school_name="清华大学",
            student_id="20240001",
            password="secret",
        )
        creds = resolve_login_credentials(student_cfg)
        self.assertEqual(creds.mode, "student")
        self.assertEqual(creds.school_name, "清华大学")
        self.assertEqual(creds.student_id, "20240001")
        self.assertTrue(creds.is_complete)
        self.assertTrue(has_auto_login_credentials(student_cfg))

        # 省略 login_mode 且仅有学号与学校时自动推断为 student
        inferred = resolve_login_credentials(
            SimpleNamespace(
                username="",
                school_name="清华大学",
                student_id="20240001",
                password="secret",
            )
        )
        self.assertEqual(inferred.mode, "student")
        self.assertTrue(inferred.is_complete)

        # config.ini 读写学号字段
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.ini")
            mirrors_path = os.path.join(tmp, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as f:
                f.write('{"Official": "https://pypi.org"}\n')
            content = (
                CONFIG_TEMPLATE.replace("loginMode = phone", "loginMode = student")
                .replace("schoolId =", "schoolId = 1001")
                .replace("schoolName =", "schoolName = 清华大学")
                .replace("studentId =", "studentId = 20240001")
                .replace("password =", "password = mypass")
            )
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write(content)
            parsed = Config(cfg_path, mirrors_path=mirrors_path)
            self.assertEqual(parsed.login_mode, "student")
            self.assertEqual(parsed.school_id, "1001")
            self.assertEqual(parsed.school_name, "清华大学")
            self.assertEqual(parsed.student_id, "20240001")
            self.assertEqual(parsed.password, "mypass")

    async def test_perform_student_login_uses_shared_autofill_script(self):
        from modules.login import perform_student_login

        captured = {}

        class _StudentFakePage:
            url = "https://login.zhihuishu.com/?origin=zhs"

            async def wait_for_selector(self, selector, state=None, timeout=None):
                captured["selector"] = selector
                return object()

            async def evaluate(self, script, payload=None):
                captured["script"] = script
                captured["payload"] = payload
                return {
                    "ok": True,
                    "page": "new",
                    "mode": "student",
                    "schoolPicked": True,
                    "submitted": True,
                }

            async def wait_for_timeout(self, _ms):
                return None

        await perform_student_login(
            _StudentFakePage(), "清华大学", "20240001", "secret", school_id="1001"
        )
        self.assertIn("cfg.mode === 'student'", captured["script"])
        self.assertEqual(
            captured["payload"],
            {
                "mode": "student",
                "username": "",
                "schoolId": "1001",
                "schoolName": "清华大学",
                "studentId": "20240001",
                "password": "secret",
            },
        )

    async def test_auto_login_dispatches_student_mode_without_falling_back_to_phone(self):
        from types import SimpleNamespace
        from modules import auth_flow

        class _FakeLog:
            def info(self, *_a, **_kw):
                pass

            def warn(self, *_a, **_kw):
                pass

            def event(self, *_a, **_kw):
                pass

        class _FakePage:
            url = "https://login.zhihuishu.com/?origin=zhs"

        cfg = SimpleNamespace(
            login_url="https://passport.zhihuishu.com/login",
            login_mode="student",
            username="13800138000",
            school_id="1001",
            school_name="清华大学",
            student_id="20240001",
            password="secret",
            enableAutoCaptcha=False,
            login_timeout_seconds=None,
        )
        student_mock = mock.AsyncMock()
        phone_mock = mock.AsyncMock()
        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=_FakeLog()),
            mock.patch.object(auth_flow, "perform_student_login", new=student_mock),
            mock.patch.object(auth_flow, "perform_password_login", new=phone_mock),
            mock.patch.object(auth_flow, "wait_for_login_complete", new=mock.AsyncMock()),
            mock.patch.object(auth_flow, "persist_login_cookies", new=mock.AsyncMock()),
        ):
            await auth_flow.auto_login(object(), _FakePage(), cfg)

        student_mock.assert_awaited_once_with(
            mock.ANY, "清华大学", "20240001", "secret", "1001"
        )
        phone_mock.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
