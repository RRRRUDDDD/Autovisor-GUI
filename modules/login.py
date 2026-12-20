from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlparse

from playwright.async_api import Error as PlaywrightError, Page, TimeoutError
from modules.paths import get_resource_path
from modules.quiz_dom import TargetClosedError


LOGIN_HOSTS = {"login.zhihuishu.com", "passport.zhihuishu.com"}
# 账号/密码登录选项卡: 兼容新版 login.zhihuishu.com 与旧版 passport.zhihuishu.com
LOGIN_TAB_SELECTOR = "[id='tab-1.1'], #qSignin"
# 账号输入框: 新版登录页(2026-12)把 name 从 mobile 改成 username, 旧选择器保留兜底;
# placeholder 与 autocomplete 作为最后一道兜底, 避免改版后直接找不到控件。
LOGIN_USERNAME_SELECTOR = (
    "input[name='username'], input[name='mobile'], #lUsername, "
    "input[autocomplete='username'], input[placeholder*='手机号'], input[placeholder*='用户名']"
)
LOGIN_PASSWORD_SELECTOR = (
    "input[name='password'], input[type='password'], #lPassword, "
    "input[autocomplete='current-password']"
)
LOGIN_SUBMIT_SELECTOR = ".btn-block__grandient_login, .wall-sub-btn, button[type='submit']"
# 登录页就绪标记: 新版 Element Plus 登录页与旧版 passport 登录页的顶层容器/输入框
LOGIN_READY_SELECTOR = (
    ".login-tabs, #qStudentID, #qSignin, "
    "input[name='username'], input[name='mobile'], input[name='unid'], #lUsername, #clCode"
)
# 登录失败提示: 兼容新版 Element Plus 提示与旧版表单字段/弹层提示
LOGIN_ERROR_SELECTORS = (
    ".el-message__content",
    ".el-form-item__error",
    ".el-notification__content",
    ".error-tips-pop",
    ".form-ipt-error",
)
# 登录表单加载超时(毫秒): 页面通常 3~5 秒渲染完成, 留足余量又不至于长时间空等
LOGIN_FORM_TIMEOUT_MS = 15_000
# 点击登录按钮的超时(毫秒): 按钮是 div, 只等 actionability, 不需要 30 秒
LOGIN_CLICK_TIMEOUT_MS = 8_000

_LOGIN_FORM_PROBE_JS = """() => {
    const visible = (el) => {
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
    };
    const inputs = Array.from(document.querySelectorAll('input'))
        .filter(visible)
        .slice(0, 6)
        .map((el) => [
            (el.getAttribute('type') || 'text').slice(0, 10),
            (el.getAttribute('name') || '-').slice(0, 14),
            (el.getAttribute('placeholder') || '-').slice(0, 16),
        ]);
    const buttons = Array.from(document.querySelectorAll(
        '.btn-block__grandient_login, .wall-sub-btn, button[type=submit], button, .el-button'
    ))
        .filter(visible)
        .slice(0, 4)
        .map((el) => {
            const cls = String(el.className || '');
            const blocked = el.hasAttribute('disabled')
                || el.getAttribute('aria-disabled') === 'true'
                || cls.includes('is-disabled');
            return [(el.innerText || '').trim().slice(0, 10) || '-', blocked ? '禁用' : '可用'];
        });
    return {inputs: inputs, buttons: buttons, url: location.href};
}"""


@dataclass(frozen=True)
class LoginCredentials:
    mode: str = "phone"  # "phone" | "student"
    username: str = ""
    password: str = ""
    school_id: str = ""
    school_name: str = ""
    student_id: str = ""

    @property
    def is_complete(self) -> bool:
        if self.mode == "student":
            return bool(self.school_name and self.student_id and self.password)
        return bool(self.username and self.password)

    @property
    def label(self) -> str:
        return "学号密码" if self.mode == "student" else "账号密码"


def resolve_login_credentials(config) -> LoginCredentials:
    """从配置对象解析当前生效的自动登录方式与凭据（兼容旧版仅含 username/password 的配置）。"""
    if config is None:
        return LoginCredentials()
    username = str(getattr(config, "username", "") or "").strip()
    password = str(getattr(config, "password", "") or "")
    school_id = str(getattr(config, "school_id", "") or "").strip()
    school_name = str(getattr(config, "school_name", "") or "").strip()
    student_id = str(getattr(config, "student_id", "") or "").strip()
    raw_mode = str(getattr(config, "login_mode", "") or "").strip().lower()
    if raw_mode in ("phone", "student"):
        mode = raw_mode
    elif student_id and school_name and not username:
        mode = "student"
    else:
        mode = "phone"
    return LoginCredentials(
        mode=mode,
        username=username,
        password=password,
        school_id=school_id,
        school_name=school_name,
        student_id=student_id,
    )


def has_auto_login_credentials(config) -> bool:
    """判断配置中是否已完整提供当前登录方式所需的自动登录凭据。"""
    return resolve_login_credentials(config).is_complete


@lru_cache(maxsize=1)
def _load_login_autofill_script() -> str:
    """读取与桌面端共用的登录页自动填充脚本，保证学号/账号登录行为一致。"""
    path = get_resource_path("resources", "scripts", "zhs_login_autofill.js")
    with open(path, encoding="utf-8") as file:
        return file.read().strip()


def _is_navigation_race_error(exc: Exception) -> bool:
    msg = str(exc)
    return (
        "Execution context was destroyed" in msg
        or "most likely because of a navigation" in msg
        or "Element is not attached" in msg
    )


def is_login_page(url: str) -> bool:
    """判断 URL 是否仍处于智慧树登录流程。"""
    hostname = (urlparse(url).hostname or "").lower()
    return hostname in LOGIN_HOSTS


async def wait_for_login_complete(
    page: Page, timeout: float = 24 * 3600 * 1000
) -> None:
    """等待页面离开智慧树登录域名。"""
    if not is_login_page(page.url):
        return
    await page.wait_for_url(
        lambda url: not is_login_page(str(url)),
        wait_until="commit",
        timeout=timeout,
    )


async def wait_for_login_page_settled(page: Page, timeout: float = 5000) -> None:
    """旧版 passport.zhihuishu.com 会通过前端 JS 重定向到 login.zhihuishu.com, 先等跳转稳定。"""
    hostname = (urlparse(page.url).hostname or "").lower()
    if hostname != "passport.zhihuishu.com":
        return
    try:
        await page.wait_for_url(
            lambda url: (urlparse(str(url)).hostname or "").lower() != "passport.zhihuishu.com",
            wait_until="domcontentloaded",
            timeout=timeout,
        )
    except TimeoutError:
        # 若未重定向(例如旧版仍直接提供登录页), 则继续在当前页操作
        pass


async def describe_login_form(page: Page) -> str:
    """采集登录表单现状(可见输入框与提交按钮状态), 用于诊断"找不到登录控件"。"""
    try:
        data = await page.evaluate(_LOGIN_FORM_PROBE_JS)
    except Exception:
        return "无法读取登录表单结构"
    if not isinstance(data, dict):
        return "登录表单结构异常"
    inputs = [
        f"{item[0]}:{item[1]}:{item[2]}"
        for item in (data.get("inputs") or [])
        if isinstance(item, (list, tuple)) and len(item) >= 3
    ]
    buttons = [
        f"{item[0]}({item[1]})"
        for item in (data.get("buttons") or [])
        if isinstance(item, (list, tuple)) and len(item) >= 2
    ]
    summary = (
        f"表单输入框=[{', '.join(inputs) or '无'}] "
        f"按钮=[{', '.join(buttons) or '无'}]"
    )
    return summary[:220]


async def accept_login_terms(page: Page) -> bool:
    """勾选登录页协议复选框; 返回是否已勾选(页面没有该复选框时视为 True)。"""
    try:
        checkbox = page.locator("input.el-checkbox__original").first
        if not await checkbox.count():
            return True
        if await checkbox.is_checked():
            return True
        # Element UI / Element Plus 的原始 checkbox 被隐藏, 不能使用 Playwright check。
        await checkbox.evaluate("element => element.click()")
        if await checkbox.is_checked():
            return True
        # 兜底: 个别版本忽略隐藏 input 的合成点击, 改点可见 label
        for selector in (
            "label.el-checkbox__input",
            ".el-checkbox__inner",
            "label.el-checkbox",
        ):
            label = page.locator(selector).first
            try:
                if await label.count() and await label.is_visible():
                    await label.click(timeout=3000)
                    if await checkbox.is_checked():
                        return True
            except Exception:
                continue
        return bool(await checkbox.is_checked())
    except Exception:
        return False


async def _open_password_tab(page: Page) -> None:
    """切到账号密码登录选项卡; 已在目标 tab 时点击失败无影响。"""
    tab = page.locator(LOGIN_TAB_SELECTOR).first
    try:
        if await tab.count() and await tab.is_visible():
            await tab.click(timeout=5000)
    except Exception:
        pass


async def _wait_login_field(page: Page, selector: str, label: str):
    """等待登录表单控件出现; 缺失时抛出带表单现状的 TimeoutError。"""
    try:
        return await page.wait_for_selector(
            selector, state="visible", timeout=LOGIN_FORM_TIMEOUT_MS
        )
    except TimeoutError as exc:
        detail = await describe_login_form(page)
        raise TimeoutError(
            f"未找到{label}(选择器: {selector}); 当前{detail}"
        ) from exc


async def perform_password_login(page: Page, username: str, password: str) -> None:
    """在登录页填写账号密码并提交; 控件未就绪时抛 TimeoutError。"""
    for attempt in range(2):
        await wait_for_login_page_settled(page)
        if not is_login_page(page.url):
            return
        try:
            await _open_password_tab(page)

            username_el = await _wait_login_field(
                page, LOGIN_USERNAME_SELECTOR, "账号输入框"
            )
            password_el = await _wait_login_field(
                page, LOGIN_PASSWORD_SELECTOR, "密码输入框"
            )
            await username_el.fill(username)
            await password_el.fill(password)
            await accept_login_terms(page)

            submit = await _wait_login_field(page, LOGIN_SUBMIT_SELECTOR, "登录按钮")
            await page.wait_for_timeout(500)
            try:
                await submit.click(timeout=LOGIN_CLICK_TIMEOUT_MS)
            except TargetClosedError:
                raise
            except PlaywrightError as exc:
                is_closed_fn = getattr(page, "is_closed", None)
                if callable(is_closed_fn) and is_closed_fn():
                    raise
                detail = await describe_login_form(page)
                raise TimeoutError(
                    f"点击登录按钮失败({exc}); 当前{detail}"
                ) from exc
            return
        except PlaywrightError as exc:
            # 页面在填写期间从 passport.zhihuishu.com 跳转到 login.zhihuishu.com 时自动重试一次
            if attempt == 0 and _is_navigation_race_error(exc):
                await page.wait_for_timeout(800)
                continue
            raise


async def perform_student_login(
    page: Page,
    school_name: str,
    student_id: str,
    password: str,
    school_id: str = "",
) -> None:
    """在登录页切换到学号登录并填写学校、学号、密码提交（复用桌面端 zhs_login_autofill.js）。"""
    script = _load_login_autofill_script()
    payload = {
        "mode": "student",
        "username": "",
        "schoolId": str(school_id or "").strip(),
        "schoolName": str(school_name or "").strip(),
        "studentId": str(student_id or "").strip(),
        "password": str(password or ""),
    }
    for attempt in range(2):
        await wait_for_login_page_settled(page)
        if not is_login_page(page.url):
            return
        try:
            await _wait_login_field(page, LOGIN_READY_SELECTOR, "学号登录控件")
            result = await page.evaluate(f"({script})", payload)
            if not is_login_page(page.url):
                return
            if not isinstance(result, dict):
                detail = await describe_login_form(page)
                raise TimeoutError(f"学号登录脚本返回异常结果({result!r}); 当前{detail}")
            if result.get("schoolPicked") is False:
                detail = await describe_login_form(page)
                raise TimeoutError(
                    f"未能自动选中学校({payload['schoolName']}); 当前{detail}"
                )
            if not result.get("ok") or result.get("submitted") is False:
                detail = await describe_login_form(page)
                raise TimeoutError(f"自动填写学号登录表单未完成; 当前{detail}")
            return
        except TargetClosedError:
            raise
        except PlaywrightError as exc:
            if attempt == 0 and _is_navigation_race_error(exc):
                await page.wait_for_timeout(800)
                continue
            is_closed_fn = getattr(page, "is_closed", None)
            if callable(is_closed_fn) and is_closed_fn():
                raise
            detail = await describe_login_form(page)
            raise TimeoutError(f"执行学号登录失败({exc}); 当前{detail}") from exc


async def perform_login(page: Page, config_or_creds) -> None:
    """按配置中的登录方式统一执行账号密码或学号登录。"""
    creds = (
        config_or_creds
        if isinstance(config_or_creds, LoginCredentials)
        else resolve_login_credentials(config_or_creds)
    )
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


async def describe_login_error(page: Page) -> str | None:
    """提交后仍停留在登录页时, 收集页面可见的错误提示文本。"""
    texts = []
    for selector in LOGIN_ERROR_SELECTORS:
        try:
            locator = page.locator(f"{selector}:visible")
            count = await locator.count()
        except Exception:
            continue
        for index in range(min(count, 3)):
            try:
                text = " ".join((await locator.nth(index).text_content() or "").split())
            except Exception:
                continue
            if text and text not in texts:
                texts.append(text)
    if not texts:
        return None
    return "; ".join(texts)[:200]
