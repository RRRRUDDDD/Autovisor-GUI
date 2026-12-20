import asyncio
import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse

from playwright.async_api import Locator, Page, TimeoutError

from modules.course_runner import CourseOutcome
from modules.logger import Logger
from modules.popups import dismiss_course_popups
from modules.progress import show_course_progress
from modules.text_utils import normalize_text, parse_percent as _parse_percent_shared
from modules.utils import get_video_attr

_mod_logger = Logger()


AI_SMART_HOST = "ai-smart-course-student-pro.zhihuishu.com"

# 上一轮已经逐个核对过的知识点标题, 供后续「必学资源补齐」阶段做差集,
# 避免已完成课程每次重跑都把 95 个知识点全量再扫一遍.
_last_run_course_url: str = ""
_last_run_checked: set[str] = set()
_last_run_failed: set[str] = set()
_last_run_uncertain: set[str] = set()


def _normalize_course_key(course_url: str | None) -> str:
    return str(course_url or "").strip()


def get_last_run_summary(
    course_url: str | None = None,
) -> tuple[set[str], set[str], set[str]]:
    if course_url is not None and _normalize_course_key(course_url) != _last_run_course_url:
        return set(), set(), set()
    return set(_last_run_checked), set(_last_run_failed), set(_last_run_uncertain)


def _record_run_summary(
    checked: set[str],
    failed: set[str],
    uncertain: set[str] | None = None,
    *,
    course_url: str = "",
) -> None:
    global _last_run_course_url, _last_run_checked, _last_run_failed, _last_run_uncertain
    _last_run_course_url = _normalize_course_key(course_url)
    _last_run_checked = set(checked)
    _last_run_failed = set(failed)
    _last_run_uncertain = set(uncertain or ())
KNOWLEDGE_CONTENT = ".knowledge-content"
MODULE_ITEM = ".knowledge-content > div[id^='knowledgeItem-']"
UNIT_ITEM = ":scope > .content-list > .conlist-sub-content"
SUB_ITEM = ":scope > .conlist-content-box > .item-content"
REQUIRED_SECTION_TITLE = "必学资源"
RESOURCE_CARD = ".resources-list .basic-info-video-card-container"
VIDEO_READY_TIMEOUT_MS = 45_000
RESOURCE_COMPLETE_TIMEOUT_MS = 5_000
STALL_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class AiSmartTarget:
    module: str
    unit: str
    title: str
    progress: int = 0

    @property
    def label(self) -> str:
        return " / ".join(part for part in (self.module, self.unit, self.title) if part)


def is_ai_smart_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        hostname = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return hostname == AI_SMART_HOST


def parse_percent(value: str | None) -> int:
    result = _parse_percent_shared(value, default=0, require_symbol=True)
    return int(result) if result is not None else 0


def parse_clock(value: str | None) -> int | None:
    parts = [part.strip() for part in (value or "").split(":")]
    if len(parts) not in (2, 3) or not all(part.isdigit() for part in parts):
        return None
    numbers = [int(part) for part in parts]
    if len(numbers) == 2:
        minutes, seconds = numbers
        return minutes * 60 + seconds
    hours, minutes, seconds = numbers
    return hours * 3600 + minutes * 60 + seconds


def parse_segment_range(value: str | None) -> tuple[int | None, int | None]:
    clocks = re.findall(r"\d{1,3}:\d{2}(?::\d{2})?", value or "")
    if len(clocks) < 2:
        return None, None
    return parse_clock(clocks[0]), parse_clock(clocks[1])


def build_targets(outline: dict | None) -> list[AiSmartTarget]:
    if not isinstance(outline, dict):
        return []
    targets: list[AiSmartTarget] = []
    for module in outline.get("modules") or []:
        if not isinstance(module, dict):
            continue
        module_title = normalize_text(module.get("title"))
        for unit in module.get("units") or []:
            if not isinstance(unit, dict):
                continue
            unit_title = normalize_text(unit.get("title"))
            for item in unit.get("items") or []:
                if not isinstance(item, dict):
                    continue
                item_title = normalize_text(item.get("title"))
                if not item_title:
                    continue
                targets.append(
                    AiSmartTarget(
                        module=module_title,
                        unit=unit_title,
                        title=item_title,
                        progress=parse_percent(item.get("progress")),
                    )
                )
    return targets


def incomplete_targets(outline: dict | None) -> list[AiSmartTarget]:
    return [target for target in build_targets(outline) if target.progress < 100]


async def extract_outline(page: Page) -> dict:
    await page.wait_for_selector(KNOWLEDGE_CONTENT, state="attached", timeout=20_000)
    await page.wait_for_selector(
        ".knowledge-content .content-list-title", state="attached", timeout=10_000
    )
    await page.wait_for_selector(
        ".knowledge-content .item-content", state="attached", timeout=10_000
    )
    return await page.evaluate(
        """() => {
            const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
            const toItem = (itemEl) => ({
                title: normalize(itemEl.querySelector('.item-title')?.textContent),
                progress: normalize(itemEl.innerText),
            });
            const modules = [...document.querySelectorAll(
                '.knowledge-content > div[id^="knowledgeItem-"]'
            )].map((moduleEl) => {
                const title = normalize(
                    moduleEl.querySelector(
                        ':scope > .content-list-title .title-left-text'
                    )?.textContent
                );
                if (!title) {
                    return null;
                }
                const units = [...moduleEl.querySelectorAll(
                    ':scope > .content-list > .conlist-sub-content'
                )].map((unitEl) => {
                    const unitTitle = normalize(
                        unitEl.querySelector(
                            ':scope > .content-list-title .title-left-sub-text'
                        )?.textContent
                    );
                    if (!unitTitle) {
                        return null;
                    }
                    const items = [...unitEl.querySelectorAll(
                        ':scope > .conlist-content-box > .item-content'
                    )].map(toItem).filter((item) => item.title);
                    return { title: unitTitle, items };
                }).filter(Boolean);
                // 兼容没有「知识单元」分组、知识点直接挂在模块下的课程结构
                const flatItems = [...moduleEl.querySelectorAll('.item-content')]
                    .filter((itemEl) => !itemEl.closest('.conlist-sub-content'))
                    .map(toItem)
                    .filter((item) => item.title);
                if (flatItems.length) {
                    units.push({ title: '', items: flatItems });
                }
                return { title, units };
            }).filter(Boolean);
            return { modules };
        }"""
    )


async def _select_module_tab(page: Page, module_name: str) -> None:
    if not module_name:
        return
    # 目录标签横向滚动, 远端的标签用 Playwright 点击会报 "outside of the viewport",
    # 这里直接派发 DOM click 由 Vue 处理.
    clicked = await page.evaluate(
        """(name) => {
            const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
            const tab = [...document.querySelectorAll('.ant-tabs-tab-btn')]
                .find((el) => normalize(el.textContent) === name);
            if (!tab) {
                return false;
            }
            tab.click();
            return true;
        }""",
        normalize_text(module_name),
    )
    if clicked:
        await page.wait_for_timeout(500)


_FIND_ITEM_JS = """({module, unit, title, token}) => {
    const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
    const moduleEl = [...document.querySelectorAll(
        '.knowledge-content > div[id^="knowledgeItem-"]'
    )].find((el) => normalize(
        el.querySelector(':scope > .content-list-title .title-left-text')?.textContent
    ) === module);
    if (!moduleEl) {
        return null;
    }
    let scope = moduleEl;
    if (unit) {
        scope = [...moduleEl.querySelectorAll(
            ':scope > .content-list > .conlist-sub-content'
        )].find((el) => normalize(
            el.querySelector(':scope > .content-list-title .title-left-sub-text')?.textContent
        ) === unit);
        if (!scope) {
            return null;
        }
    }
    const items = [...scope.querySelectorAll('.item-content')].filter((itemEl) => {
        const group = itemEl.closest('.conlist-sub-content');
        return unit ? group === scope : !group;
    });
    const textOf = (el) => normalize(el.querySelector('.item-title')?.textContent);
    const loose = (value) => (value || '').replace(/[\\s（）()？?！!，,。.、"“”'']/g, '');
    let itemEl = items.find((el) => textOf(el) === title);
    if (!itemEl) {
        const targetLoose = loose(title);
        if (targetLoose) {
            itemEl = items.find((el) => loose(textOf(el)) === targetLoose);
            if (!itemEl) {
                itemEl = items.find((el) => {
                    const text = loose(textOf(el));
                    return text && (text.includes(targetLoose) || targetLoose.includes(text));
                });
            }
        }
    }
    if (!itemEl) {
        return null;
    }
    if (itemEl.id) {
        return { kind: 'id', value: itemEl.id };
    }
    if (token) {
        itemEl.setAttribute('data-av-item-token', token);
        return { kind: 'token', value: token };
    }
    return null;
}"""


def _css_attr_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


async def _find_target_item(page: Page, target: AiSmartTarget) -> Locator | None:
    token = f"av-{time.monotonic_ns()}"
    matched = await page.evaluate(
        _FIND_ITEM_JS,
        {
            "module": target.module,
            "unit": target.unit,
            "title": target.title,
            "token": token,
        },
    )
    if not matched:
        return None
    if isinstance(matched, str):
        return page.locator(f'[id="{_css_attr_escape(matched)}"]').first
    if isinstance(matched, dict):
        kind = matched.get("kind")
        value = str(matched.get("value") or "")
        if not value:
            return None
        if kind == "token":
            return page.locator(f'[data-av-item-token="{_css_attr_escape(value)}"]').first
        return page.locator(f'[id="{_css_attr_escape(value)}"]').first
    return None


async def open_target_status(
    page: Page, target: AiSmartTarget, home_url: str | None = None
) -> str:
    """打开知识点并判断它是不是「资源型」节点.

    返回:
    - "opened": 资源区已出现, 可以按必学资源处理;
    - "no_resources": 点开了但页面没有资源区(如「期末复习参考题」这类复习题节点),
      应跳过而不是记为失败;
    - "not_found": 目录里找不到该知识点/模块。
    """
    await _select_module_tab(page, target.module)
    item = await _find_target_item(page, target)
    if item is None:
        return "not_found"
    await item.scroll_into_view_if_needed()
    await item.click()
    for attempt in range(2):
        try:
            await page.wait_for_selector(".resources-section", state="attached", timeout=12_000)
            return "opened"
        except TimeoutError:
            if attempt == 0 and home_url:
                # 资源区偶尔加载很慢, 给一次重新进入的机会, 避免误判成"复习题节点"
                await _load_home(page, home_url)
                await _select_module_tab(page, target.module)
                item = await _find_target_item(page, target)
                if item is None:
                    return "not_found"
                await item.scroll_into_view_if_needed()
                await item.click()
                continue
            return "no_resources"
    return "no_resources"


async def open_target(page: Page, target: AiSmartTarget) -> bool:
    return await open_target_status(page, target) == "opened"


async def get_required_section(page: Page) -> Locator | None:
    """返回「必学资源」区域; 该知识点只有选学资源时返回 None(不视为错误)."""
    try:
        await page.wait_for_selector(".resources-section", state="attached", timeout=10_000)
    except TimeoutError:
        return None
    sections = page.locator(".resources-section")
    for index in range(await sections.count()):
        section = sections.nth(index)
        title = await section.locator(".resources-detail-title").first.text_content()
        if normalize_text(title) == REQUIRED_SECTION_TITLE:
            return section
    return None


async def list_required_resources(page: Page) -> list[Locator]:
    section = await get_required_section(page)
    if section is None:
        return []
    return await section.locator(RESOURCE_CARD).all()


async def resource_title(resource: Locator) -> str:
    return normalize_text(await resource.locator(".video-title").first.text_content())


async def resource_type(resource: Locator) -> str:
    icon_class = await resource.locator(".icon-box").first.get_attribute("class") or ""
    if "video" in icon_class:
        return "video"
    if "book" in icon_class:
        return "book"
    return "other"


async def is_resource_completed(resource: Locator) -> bool:
    try:
        text = await resource.inner_text()
    except Exception:
        text = await resource.text_content()
    return "已完成" in normalize_text(text)


async def wait_for_resource_active(
    page: Page, resource: Locator, timeout_ms: int = 10_000
) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        class_name = await resource.get_attribute("class") or ""
        if "active" in class_name.split():
            return True
        await page.wait_for_timeout(200)
    return False


async def activate_resource(page: Page, resource: Locator) -> bool:
    await resource.scroll_into_view_if_needed()
    await resource.click()
    return await wait_for_resource_active(page, resource)


async def complete_document_resource(
    page: Page, resource: Locator, logger, rounds: int = 6
) -> bool:
    """文档/PPT/文献类资源: 打开后要翻页/滚到底才算「已完成」, 只点开是不算的."""
    await activate_resource(page, resource)
    await page.wait_for_timeout(1500)
    for _ in range(rounds):
        if await is_resource_completed(resource):
            logger.info("文档/PPT 资源已标记完成.")
            logger.event("ai-smart 文档资源", 完成=True)
            return True
        # PPT/文档阅读器要先点一下内容区拿到焦点, 键盘翻页才生效
        try:
            await page.mouse.click(760, 460)
            await page.wait_for_timeout(300)
        except Exception:
            pass
        for _ in range(8):
            await page.keyboard.press("ArrowRight")
            await page.wait_for_timeout(180)
        for _ in range(6):
            await page.keyboard.press("PageDown")
            await page.wait_for_timeout(180)
        for _ in range(6):
            await page.mouse.wheel(0, 1200)
            await page.wait_for_timeout(180)
        await page.wait_for_timeout(800)
    completed = await is_resource_completed(resource)
    if completed:
        logger.info("文档/PPT 资源已标记完成.")
    else:
        logger.warn("文档资源翻页/滚动后仍未标记完成, 稍后再试.", shift=True)
    logger.event("ai-smart 文档资源", 完成=completed)
    return completed


async def get_segment_range(page: Page) -> tuple[int | None, int | None]:
    try:
        text = await page.locator(".resources-talk .segment-btn").first.text_content(
            timeout=1000
        )
    except Exception as exc:
        _mod_logger.debug(f"读取视频分段范围失败: {exc}")
        return None, None
    return parse_segment_range(text)


async def get_display_time(page: Page) -> int | None:
    try:
        text = await page.locator(".nPlayTime .currentTime").first.text_content(
            timeout=1000
        )
    except Exception as exc:
        _mod_logger.debug(f"读取播放器当前时间失败: {exc}")
        return None
    return parse_clock(normalize_text(text))


async def is_ai_segment_finished(page: Page, tolerance_seconds: int = 1) -> bool:
    _, segment_end = await get_segment_range(page)
    if segment_end is None:
        return False
    current_time = await get_display_time(page)
    if current_time is None:
        value = await get_video_attr(page, "currentTime")
        if not isinstance(value, (int, float)):
            return False
        current_time = int(value)
    return current_time >= segment_end - tolerance_seconds


async def _wait_for_verification(page: Page) -> bool:
    from modules.tasks import has_visible_verification, wait_until_verification_hidden

    if not await has_visible_verification(page):
        return False
    await wait_until_verification_hidden(page)
    return True


async def _play_video(page: Page) -> None:
    await page.evaluate(
        """() => {
            const video = document.querySelector('video');
            // 已播完的视频再调 play() 会从头重播, 会造成无限循环, 必须排除
            if (video && video.paused && !video.ended) {
                video.play().catch(() => {});
            }
        }"""
    )


async def _seek_video(page: Page, target_seconds: float) -> None:
    try:
        await page.evaluate(
            """(target) => {
                const list = [...document.querySelectorAll('video')].sort(
                    (a, b) =>
                        (Number.isFinite(b.duration) ? b.duration : 0) -
                        (Number.isFinite(a.duration) ? a.duration : 0)
                );
                const video = list[0];
                if (!video) return;
                video.currentTime = Math.max(0, target);
                if (video.paused && video.play) {
                    video.play().catch(() => {});
                }
            }""",
            float(target_seconds),
        )
    except Exception:
        pass


def _time_limit_reached(config, started_at: float) -> bool:
    limit = getattr(config, "limitMaxTime", 0) or 0
    return 0 < limit <= (time.monotonic() - started_at) / 60


def segment_exceeds_media(
    segment_end: int | None, media_duration: float | None, tolerance: float = 5.0
) -> bool:
    """平台分段总时长比实际媒体长时返回 True.

    有些 AI 智慧课资源的分段按钮写的是原始时长(如 00:02:39), 但播放器实际加载的
    renditions 只有 83 秒; 继续按分段末尾等会永远等不到, 必须按媒体真实结束判定.
    """
    if segment_end is None or not isinstance(media_duration, (int, float)):
        return False
    return media_duration > 0 and segment_end > media_duration + tolerance


async def _wait_for_resource_completed(
    page: Page, resource: Locator, timeout_ms: int = RESOURCE_COMPLETE_TIMEOUT_MS
) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if await is_resource_completed(resource):
            return True
        await page.wait_for_timeout(250)
    return False


async def _mute_player(page: Page) -> None:
    """把播放器静音: 先设 video.muted, 再点一下控制条上的静音按钮."""
    try:
        await page.evaluate(
            """() => {
                const v = document.querySelector('video');
                if (v) { v.muted = true; v.volume = 0; }
            }"""
        )
    except Exception as exc:
        _mod_logger.debug(f"设置 ai-smart 播放器静音状态失败: {exc}")
    for selector in (
        ".vjs-mute-control",
        "[class*=mute]",
        "[title*='静音']",
        "[aria-label*='静音']",
        "[title*='Mute' i]",
    ):
        try:
            locator = page.locator(selector).first
            if await locator.count():
                await locator.click(timeout=2000)
                return
        except Exception as exc:
            _mod_logger.debug(f"点击静音控件 ({selector}) 失败: {exc}")
            continue


async def get_video_duration(page: Page) -> float | None:
    """页面上可能挂了多个 video(广告/预览/正片), 取最长的那个的时长."""
    try:
        return await page.evaluate(
            """() => {
                const ds = [...document.querySelectorAll('video')]
                    .map((v) => (Number.isFinite(v.duration) ? v.duration : 0))
                    .filter((d) => d > 0);
                return ds.length ? Math.max(...ds) : null;
            }"""
        )
    except Exception:
        return None


async def get_video_state(page: Page) -> dict | None:
    try:
        return await page.evaluate(
            """() => {
                const list = [...document.querySelectorAll('video')]
                    .map((v) => ({
                        d: Number.isFinite(v.duration) ? v.duration : 0,
                        c: v.currentTime,
                        p: v.paused,
                        e: v.ended,
                    }))
                    .sort((a, b) => b.d - a.d);
                return list.length ? list[0] : null;
            }"""
        )
    except Exception:
        return None


async def is_completed_by_title(page: Page, title: str) -> bool:
    """按标题重新查卡片是否已完成(比持有旧 Locator 可靠)."""
    try:
        return await page.evaluate(
            """(title) => [...document.querySelectorAll(
                '.basic-info-video-card-container'
            )].some((el) => {
                const name = (el.querySelector('.video-title')?.innerText || '').trim();
                return name === title && (el.innerText || '').includes('已完成');
            })""",
            title,
        )
    except Exception:
        return False


async def _wait_until_completed(
    page: Page,
    resource: Locator,
    logger,
    config,
    started_at: float,
    title: str = "",
    max_minutes: float = 60.0,
) -> tuple[bool, bool]:
    """读不到视频时长时的兜底: 一直播到平台把它标成「已完成」."""
    deadline = time.monotonic() + max_minutes * 60
    last_report = 0.0
    while time.monotonic() < deadline:
        if _time_limit_reached(config, started_at):
            return False, True
        if await is_resource_completed(resource) or (
            title and await is_completed_by_title(page, title)
        ):
            return True, False
        await _play_if_paused(page)
        now = time.monotonic()
        if now - last_report >= 300:
            last_report = now
            logger.info(f"仍在等待资源完成: {title or '当前资源'}")
        await asyncio.sleep(5)
    logger.warn("等待资源完成超时.", shift=True)
    return False, False


async def _play_if_paused(page: Page) -> bool:
    try:
        paused = await page.evaluate(
            """() => {
                const v = document.querySelector('video');
                if (!v) return null;
                // 播完后 play() 会从头重播, 这里只恢复真正暂停中的视频
                if (v.paused && !v.ended) v.play().catch(() => {});
                return true;
            }"""
        )
        return bool(paused)
    except Exception as exc:
        _mod_logger.debug(f"检测 ai-smart 视频暂停状态失败: {exc}")
        return False


async def watch_video_resource(
    page: Page,
    resource: Locator,
    config,
    logger,
    started_at: float,
    playback_enabled: asyncio.Event,
    review_mode: bool = False,
) -> tuple[bool, bool]:
    await page.wait_for_selector("video", state="attached", timeout=VIDEO_READY_TIMEOUT_MS)
    playback_enabled.set()
    # 有些播放器不响应 video.play(), 先点一下视频区域
    try:
        await page.locator("video").first.click(timeout=3000)
    except Exception as exc:
        _mod_logger.debug(f"点击 video 元素激活播放失败: {exc}")
    await _mute_player(page)
    await _play_video(page)
    segment_start, segment_end = await get_segment_range(page)
    # 有些资源没有分段信息, 会解析成 0:00-0:00, 这种要按视频总时长来等
    if segment_end is not None and (segment_end <= 0 or (
        segment_start is not None and segment_end <= segment_start
    )):
        segment_start = segment_end = None
    metadata_deadline = time.monotonic() + VIDEO_READY_TIMEOUT_MS / 1000
    while segment_end is None and time.monotonic() < metadata_deadline:
        duration = await get_video_duration(page)
        if isinstance(duration, (int, float)) and duration > 0:
            break
        await _play_video(page)
        await asyncio.sleep(0.5)
        segment_start, segment_end = await get_segment_range(page)
        if segment_end is not None and (segment_end <= 0 or (
            segment_start is not None and segment_end <= segment_start
        )):
            segment_start = segment_end = None
            break
    if review_mode:
        # 复习模式从分段起点(或视频 0 秒)重播, 避免已完成视频停在末尾立刻结束
        await _seek_video(page, segment_start if segment_start is not None else 0)
        await asyncio.sleep(0.3)
    logger.event(
        "ai-smart 视频分段",
        开始=segment_start,
        结束=segment_end,
        复习模式=review_mode,
    )
    media_duration = await get_video_duration(page)
    media_mismatch = segment_exceeds_media(segment_end, media_duration)
    if media_mismatch:
        logger.warn(
            f"分段时长 {segment_end}s 超过媒体实际时长 {float(media_duration):.0f}s, "
            "按媒体播完判定该资源完成.",
            shift=True,
        )
    last_time = -1.0
    last_activity = time.monotonic()
    last_complete_check = 0.0
    metadata_deadline = last_activity + VIDEO_READY_TIMEOUT_MS / 1000
    try:
        while True:
            if _time_limit_reached(config, started_at):
                return False, True
            if await _wait_for_verification(page):
                last_activity = time.monotonic()
                metadata_deadline = last_activity + VIDEO_READY_TIMEOUT_MS / 1000
                continue

            current_time = await get_display_time(page)
            if current_time is None:
                value = await get_video_attr(page, "currentTime")
                if isinstance(value, (int, float)):
                    current_time = int(value)
            logger.event(
                "ai-smart 播放进度",
                interval=30,
                当前=current_time,
                分段结束=segment_end,
                复习模式=review_mode,
            )

            state = await get_video_state(page)
            ended = bool(state.get("e")) if state else False
            state_duration = state.get("d") if isinstance(state, dict) else None
            if isinstance(state_duration, (int, float)) and state_duration > 0:
                media_duration = float(state_duration)
                if not media_mismatch and segment_exceeds_media(segment_end, media_duration):
                    media_mismatch = True
                    logger.warn(
                        f"分段时长 {segment_end}s 超过媒体实际时长 {media_duration:.0f}s, "
                        "按媒体播完判定该资源完成.",
                        shift=True,
                    )
            now = time.monotonic()
            if not review_mode and now - last_complete_check >= 5:
                last_complete_check = now
                # 平台可能在我们等待分段末尾期间就把它标成已完成, 及时退出避免死等
                if await is_resource_completed(resource):
                    logger.info("平台已标记该资源完成, 提前结束等待.")
                    return True, False

            duration = None
            if segment_end is not None and current_time is not None:
                if current_time >= segment_end - 1:
                    if not review_mode and not await _wait_for_resource_completed(page, resource):
                        logger.warn("视频分段已播完, 但页面尚未标记资源完成.", shift=True)
                    return True, False
                if (
                    ended
                    and isinstance(media_duration, (int, float))
                    and media_duration > 0
                    and current_time >= media_duration - 2
                ) or (
                    media_mismatch
                    and (
                        ended
                        or (
                            isinstance(media_duration, (int, float))
                            and current_time >= media_duration - 1
                        )
                    )
                ):
                    if not review_mode:
                        await _wait_for_resource_completed(page, resource)
                    return True, False
            else:
                duration = await get_video_duration(page)
                if (
                    isinstance(duration, (int, float))
                    and duration > 0
                    and current_time is not None
                    and current_time >= duration - 1
                ):
                    if not review_mode:
                        await _wait_for_resource_completed(page, resource)
                    return True, False
                if time.monotonic() >= metadata_deadline:
                    if review_mode:
                        logger.warn("复习模式下无法读取视频时长/分段, 跳过当前资源.", shift=True)
                        return False, False
                    logger.warn("视频时长/分段读不到, 改为轮询「已完成」标记.", shift=True)
                    return await _wait_until_completed(
                        page,
                        resource,
                        logger,
                        config,
                        started_at,
                        title=await resource_title(resource),
                    )

            if review_mode:
                limit = getattr(config, "limitMaxTime", 0) or 0
                if limit > 0:
                    elapsed_min = max(0.0, (time.monotonic() - started_at) / 60)
                    show_course_progress(
                        desc="复习进度:",
                        cur_time=elapsed_min,
                        limit_time=limit,
                    )
                else:
                    if segment_end is not None and current_time is not None:
                        seg_start = segment_start or 0
                        span = max(1, segment_end - seg_start)
                        pct = int(min(max((current_time - seg_start) / span, 0.0), 1.0) * 100)
                    elif isinstance(duration, (int, float)) and duration > 0 and current_time is not None:
                        pct = int(min(max(current_time / duration, 0.0), 1.0) * 100)
                    else:
                        pct = 0
                    show_course_progress(desc="复习进度:", cur_time=f"{pct}%")

            if state and state.get("p") and not state.get("e"):
                await _play_video(page)
            if current_time is not None and abs(current_time - last_time) > 0.25:
                last_time = current_time
                last_activity = time.monotonic()
            if time.monotonic() - last_activity >= STALL_TIMEOUT_SECONDS:
                logger.warn("ai-smart 视频连续 120 秒未推进.", shift=True)
                return False, False
            await asyncio.sleep(0.5)
    finally:
        playback_enabled.clear()


async def _load_home(page: Page, home_url: str) -> None:
    await page.goto(home_url, wait_until="domcontentloaded")
    await page.wait_for_selector(KNOWLEDGE_CONTENT, state="attached", timeout=20_000)
    await dismiss_course_popups(page, max_rounds=3, settle_ms=200)


async def complete_resources_for_node(
    page: Page,
    learn_url: str,
    config,
    logger,
    playback_enabled: asyncio.Event,
    started_at: float,
) -> dict:
    """直接在学习页上补齐某知识点的「必学资源」(视频播放/文档翻页).

    大纲接口对「绪论」这类 default 单元会漏项, 所以按知识点逐个核对更可靠.
    """
    try:
        await page.goto(learn_url, wait_until="domcontentloaded")
        await page.wait_for_selector(".resources-section", state="attached", timeout=25_000)
        await dismiss_course_popups(page, max_rounds=3, settle_ms=200)
    except Exception as error:
        return {"ok": False, "reason": f"资源区未加载:{type(error).__name__}"}
    try:
        resources = await list_required_resources(page)
    except Exception as error:
        return {"ok": False, "reason": f"必学资源区缺失:{type(error).__name__}"}

    done = skipped = failed = 0
    for resource in resources:
        if _time_limit_reached(config, started_at):
            return {"ok": True, "done": done, "skipped": skipped, "failed": failed,
                    "time_limit": True}
        if await is_resource_completed(resource):
            skipped += 1
            continue
        title = await resource_title(resource)
        kind = await resource_type(resource)
        logger.info(f"正在补齐资源: {title} ({kind})")
        logger.event("资源开始", 标题=title, 类型=kind, 阶段="补齐")
        if kind == "video":
            if not await activate_resource(page, resource):
                logger.warn(f"资源无法激活: {title}", shift=True)
                failed += 1
                continue
            completed, reached_limit = await watch_video_resource(
                page, resource, config, logger, started_at, playback_enabled
            )
            if reached_limit:
                return {"ok": True, "done": done, "skipped": skipped,
                        "failed": failed, "time_limit": True}
            if completed:
                done += 1
                logger.info(f"资源补齐完成: {title}")
                logger.event("ai-smart 资源完成", 标题=title, 类型=kind, 阶段="补齐")
            else:
                logger.warn(f"视频未完成: {title}", shift=True)
                failed += 1
        else:
            if await complete_document_resource(page, resource, logger):
                done += 1
                logger.info(f"资源补齐完成: {title}")
                logger.event("ai-smart 资源完成", 标题=title, 类型=kind, 阶段="补齐")
            else:
                failed += 1
    return {"ok": True, "done": done, "skipped": skipped, "failed": failed}


async def _try_complete_non_video_via_api(page: Page, config, logger) -> bool:
    """文档页 DOM 滚动失败时的轻量 API 兜底（不改变视频播放路线）。"""
    import re as _re

    url = str(getattr(page, "url", "") or "")
    match = _re.search(
        r"/knowledgeStudy/([^/?#]+)/([^/?#]+)/([^/?#]+)", url
    )
    if not match:
        return False
    course_id, node_uid, class_id = match.groups()
    api = None
    try:
        from modules.exam_api import complete_non_video_resources_via_api
        from modules.runtime_bootstrap import build_page_exam_api

        api = await build_page_exam_api(page, config)
        res = await asyncio.to_thread(
            complete_non_video_resources_via_api,
            api,
            course_id,
            class_id,
            node_uid,
            logger=logger,
        )
        return bool(
            isinstance(res, dict)
            and res.get("ok")
            and int(res.get("failed") or 0) == 0
            and int(res.get("unhandled") or 0) == 0
            and (int(res.get("done") or 0) > 0 or int(res.get("skipped") or 0) > 0)
        )
    except Exception as exc:
        logger.debug(f"ai-smart 非视频文档 API 兜底失败: {exc}")
        return False
    finally:
        close_fn = getattr(api, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception as exc:
                logger.debug(f"关闭 ai-smart 文档兜底客户端失败: {exc}")


async def run_ai_smart_course(
    page: Page,
    home_url: str,
    config,
    logger,
    playback_enabled: asyncio.Event,
) -> CourseOutcome:
    _record_run_summary(set(), set(), set(), course_url=home_url)
    page.set_default_timeout(10_000)
    started_at = time.monotonic()
    review_mode = getattr(config, "reviewMode", False) is True
    await _load_home(page, home_url)
    outline = await extract_outline(page)
    targets = build_targets(outline)
    if not targets:
        logger.error("ai-smart 课程大纲为空, 未找到可学习的子项目.", shift=True)
        return CourseOutcome.FAILED

    if review_mode:
        logger.event(
            "ai-smart 课程大纲",
            模式="复习",
            子项目=len(targets),
            待核对=len(targets),
        )
        logger.info(f"ai-smart 进入复习模式，共 {len(targets)} 个子项目（仅重播视频资源）")
        round_num = 1
        while not page.is_closed():
            videos_played = 0
            for index, target in enumerate(targets, 1):
                if _time_limit_reached(config, started_at):
                    return CourseOutcome.TIME_LIMIT
                playback_enabled.clear()
                logger.info(f"正在复习子项目 {index}/{len(targets)}: {target.label}")
                logger.context(
                    子项目序号=f"{index}/{len(targets)}",
                    子项目名称=target.label,
                    模式="复习",
                )
                try:
                    await _load_home(page, home_url)
                    status = await open_target_status(page, target, home_url)
                    if status != "opened":
                        logger.warn(f"跳过非资源子项目: {target.label}", shift=True)
                        continue
                    resources = await list_required_resources(page)
                    if not resources:
                        continue
                    for resource in resources:
                        if _time_limit_reached(config, started_at):
                            return CourseOutcome.TIME_LIMIT
                        kind = await resource_type(resource)
                        if kind != "video":
                            continue
                        title = await resource_title(resource)
                        logger.info(f"正在复习资源: {title} ({kind})")
                        logger.event("资源开始", 标题=title, 类型=kind, 阶段="复习")
                        if not await activate_resource(page, resource):
                            logger.warn(f"资源无法激活: {title}", shift=True)
                            continue
                        completed, reached_limit = await watch_video_resource(
                            page,
                            resource,
                            config,
                            logger,
                            started_at,
                            playback_enabled,
                            review_mode=True,
                        )
                        if reached_limit:
                            return CourseOutcome.TIME_LIMIT
                        if completed:
                            videos_played += 1
                            logger.info(f"资源复习完成: {title}")
                            logger.event(
                                "ai-smart 资源复习完成",
                                标题=title,
                                类型=kind,
                                轮次=round_num,
                            )
                        else:
                            logger.warn(f"复习资源未完成: {title}", shift=True)
                except Exception as exc:
                    playback_enabled.clear()
                    logger.log_exception(
                        f"ai-smart 子项目复习失败: {target.label}", exc, shift=True
                    )
                finally:
                    playback_enabled.clear()

            if videos_played == 0:
                logger.warn("ai-smart 课程中未找到可复习的视频资源.", shift=True)
                return CourseOutcome.FAILED
            limit = getattr(config, "limitMaxTime", 0) or 0
            if limit > 0 and not _time_limit_reached(config, started_at):
                round_num += 1
                logger.info(
                    f"ai-smart 本轮复习已播完全部视频资源，未达时长上限，开始第 {round_num} 轮循环复习..."
                )
                logger.event("ai-smart 复习循环", 轮次=round_num, 时限=f"{limit:g}min")
                continue
            logger.info("ai-smart 课程视频复习已完成!", shift=True)
            logger.event("ai-smart 课程完成", 模式="复习")
            return CourseOutcome.COMPLETED
        return CourseOutcome.FAILED

    pending = incomplete_targets(outline)
    # 学习进度 100% 不代表「必学资源」都做完了: 文档/PPT/文献也要点开并翻完,
    # 所以这里不再只跑进度未满的子项目, 而是全部过一遍, 已完成的资源会被跳过.
    pending = targets
    logger.event(
        "ai-smart 课程大纲",
        模式="学习",
        子项目=len(targets),
        进度未满=len(incomplete_targets(outline)),
        待核对=len(pending),
    )
    if not pending:
        logger.info("ai-smart 课程全部子项目已完成!", shift=True)
        logger.event("ai-smart 课程完成", 模式="学习")
        return CourseOutcome.COMPLETED

    logger.info(f"ai-smart 待核对子项目: {len(pending)} 个")
    failed: list[AiSmartTarget] = []
    # 「点开但没有资源区」的节点属于不确定项: 第二阶段的补齐可能还能查出东西,
    # 不能因为第一遍跳过了就不再复核。
    uncertain: list[AiSmartTarget] = []
    for index, target in enumerate(pending, 1):
        if _time_limit_reached(config, started_at):
            return CourseOutcome.TIME_LIMIT
        playback_enabled.clear()
        logger.info(f"正在处理子项目 {index}/{len(pending)}: {target.label}")
        logger.context(
            子项目序号=f"{index}/{len(pending)}",
            子项目名称=target.label,
            模式="学习",
        )
        target_failed = False
        try:
            await _load_home(page, home_url)
            status = await open_target_status(page, target, home_url)
            if status == "not_found":
                logger.warn(f"未找到子项目: {target.label}", shift=True)
                failed.append(target)
                continue
            if status == "no_resources":
                logger.warn(f"该知识点没有资源区(复习题类), 跳过: {target.label}", shift=True)
                uncertain.append(target)
                continue
            resources = await list_required_resources(page)
            if not resources:
                logger.warn(f"子项目没有必学资源: {target.label}", shift=True)
                continue
            for resource in resources:
                if _time_limit_reached(config, started_at):
                    return CourseOutcome.TIME_LIMIT
                if await is_resource_completed(resource):
                    continue
                title = await resource_title(resource)
                kind = await resource_type(resource)
                logger.info(f"正在学习资源: {title} ({kind})")
                logger.event("资源开始", 标题=title, 类型=kind, 阶段="学习")
                if kind != "video":
                    # 文档/PPT/文献要滚到底才会被平台记为完成；DOM 失败时尝试 API 兜底
                    if await complete_document_resource(page, resource, logger):
                        logger.info(f"资源已完成: {title}")
                        logger.event("ai-smart 资源完成", 标题=title, 类型=kind)
                    elif await _try_complete_non_video_via_api(page, config, logger):
                        logger.info(f"资源已通过 API 兜底完成: {title}")
                        logger.event(
                            "ai-smart 资源完成", 标题=title, 类型=kind, 方式="API"
                        )
                    else:
                        target_failed = True
                    continue
                if not await activate_resource(page, resource):
                    logger.warn(f"资源无法激活: {title}", shift=True)
                    target_failed = True
                    break
                completed, reached_limit = await watch_video_resource(
                    page,
                    resource,
                    config,
                    logger,
                    started_at,
                    playback_enabled,
                )
                if reached_limit:
                    return CourseOutcome.TIME_LIMIT
                if not completed:
                    logger.warn(f"资源未完成: {title}", shift=True)
                    target_failed = True
                    break
                logger.info(f"资源已完成: {title}")
                logger.event("ai-smart 资源完成", 标题=title, 类型=kind)
        except Exception as exc:
            playback_enabled.clear()
            logger.log_exception(f"ai-smart 子项目处理失败: {target.label}", exc, shift=True)
            target_failed = True
        finally:
            playback_enabled.clear()
        if target_failed:
            failed.append(target)

    if failed:
        logger.warn(f"仍有 {len(failed)} 个 ai-smart 子项目未完成.", shift=True)
        for target in failed:
            logger.warn(f"- {target.label}", shift=True)
        _record_run_summary(
            {t.title for t in pending},
            {t.title for t in failed},
            {t.title for t in uncertain},
            course_url=home_url,
        )
        return CourseOutcome.FAILED
    logger.info("ai-smart 课程全部必学资源已处理完成!", shift=True)
    logger.event("ai-smart 课程完成", 模式="学习")
    _record_run_summary(
        {t.title for t in pending},
        set(),
        {t.title for t in uncertain},
        course_url=home_url,
    )
    return CourseOutcome.COMPLETED
