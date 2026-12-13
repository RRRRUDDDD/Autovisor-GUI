import unittest

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from modules.login import (
    LOGIN_PASSWORD_SELECTOR,
    LOGIN_SUBMIT_SELECTOR,
    LOGIN_USERNAME_SELECTOR,
    accept_login_terms,
    describe_login_form,
    perform_password_login,
)


class LoginSelectorTests(unittest.TestCase):
    def test_username_selector_covers_renamed_element_plus_field(self):
        # 2026-12 新版把账号输入框 name 由 mobile 改为 username
        self.assertIn("input[name='username']", LOGIN_USERNAME_SELECTOR)
        self.assertIn("input[name='mobile']", LOGIN_USERNAME_SELECTOR)
        self.assertIn("#lUsername", LOGIN_USERNAME_SELECTOR)
        self.assertIn("autocomplete='username'", LOGIN_USERNAME_SELECTOR)

    def test_password_and_submit_selectors_stay_compatible(self):
        self.assertIn("input[name='password']", LOGIN_PASSWORD_SELECTOR)
        self.assertIn("#lPassword", LOGIN_PASSWORD_SELECTOR)
        self.assertIn(".btn-block__grandient_login", LOGIN_SUBMIT_SELECTOR)
        self.assertIn("button[type='submit']", LOGIN_SUBMIT_SELECTOR)


class _ProbePage:
    def __init__(self, payload=None, error=None):
        self._payload = payload
        self._error = error

    async def evaluate(self, _script):
        if self._error is not None:
            raise self._error
        return self._payload


class DescribeLoginFormTests(unittest.IsolatedAsyncioTestCase):
    async def test_summarizes_inputs_and_buttons(self):
        page = _ProbePage(
            {
                "inputs": [["text", "username", "请输入手机号或用户名"]],
                "buttons": [["登录", "可用"]],
                "url": "https://login.zhihuishu.com/?origin=zhs",
            }
        )
        summary = await describe_login_form(page)
        self.assertIn("username", summary)
        self.assertIn("请输入手机号或用户名", summary)
        self.assertIn("登录(可用)", summary)

    async def test_falls_back_when_probe_fails(self):
        page = _ProbePage(error=RuntimeError("page detached"))
        self.assertEqual(await describe_login_form(page), "无法读取登录表单结构")


class _StubbornCheckbox:
    """模拟隐藏 input 的合成 click 无效, 只有点可见 label 才生效。"""

    def __init__(self):
        self._checked = False
        self.evaluated = False

    @property
    def first(self):
        return self

    async def count(self):
        return 1

    async def is_checked(self):
        return self._checked

    async def evaluate(self, _script):
        self.evaluated = True

    async def click(self, timeout=None):
        return None


class _LabelLocator:
    def __init__(self, checkbox):
        self._checkbox = checkbox
        self.clicked = False

    @property
    def first(self):
        return self

    async def count(self):
        return 1

    async def is_visible(self):
        return True

    async def click(self, timeout=None):
        self.clicked = True
        self._checkbox._checked = True


class AcceptLoginTermsTests(unittest.IsolatedAsyncioTestCase):
    async def test_falls_back_to_visible_label_when_hidden_input_click_fails(self):
        checkbox = _StubbornCheckbox()
        label = _LabelLocator(checkbox)

        class _Page:
            def locator(self, selector):
                return checkbox if "el-checkbox__original" in selector else label

        self.assertTrue(await accept_login_terms(_Page()))
        self.assertTrue(checkbox.evaluated)
        self.assertTrue(label.clicked)

    async def test_skips_when_no_checkbox_on_page(self):
        class _EmptyCheckbox:
            @property
            def first(self):
                return self

            async def count(self):
                return 0

        class _Page:
            def locator(self, _selector):
                return _EmptyCheckbox()

        self.assertTrue(await accept_login_terms(_Page()))

    async def test_returns_false_when_probe_raises(self):
        class _Page:
            def locator(self, _selector):
                raise RuntimeError("no page")

        self.assertFalse(await accept_login_terms(_Page()))


class _BrokenFormPage:
    """登录页上找不到任何表单控件(老 DOM 改版场景)。"""

    def __init__(self):
        self.url = "https://login.zhihuishu.com/?origin=zhs"

    def locator(self, _selector):
        return _NoTab()

    async def wait_for_selector(self, selector, state=None, timeout=None):
        raise PlaywrightTimeoutError(f"Timeout {timeout}ms exceeded")

    async def wait_for_timeout(self, _ms):
        return None

    async def evaluate(self, _script):
        return {
            "inputs": [["text", "username", "请输入手机号或用户名"]],
            "buttons": [["登录", "禁用"]],
            "url": "https://login.zhihuishu.com/?origin=zhs",
        }


class _NoTab:
    @property
    def first(self):
        return self

    async def count(self):
        return 0

    async def is_visible(self):
        return False

    async def click(self, timeout=None):
        return None


class PerformPasswordLoginFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_controls_raise_descriptive_timeout(self):
        page = _BrokenFormPage()
        with self.assertRaises(PlaywrightTimeoutError) as ctx:
            await perform_password_login(page, "13800138000", "secret")
        message = str(ctx.exception)
        self.assertIn("账号输入框", message)
        self.assertIn("选择器", message)
        self.assertIn("username", message)


if __name__ == "__main__":
    unittest.main()
