# -*- coding: utf-8 -*-
"""作业 / 考试页面共享的 Playwright DOM 交互原语."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable

from modules.logger import Logger
from modules.quiz_dom import (
    JS_CLICK_OPTION,
    JS_OPTION_CHECKED,
    TargetClosedError,
    click_button_by_text,
)

logger = Logger()

NEXT_TEXTS = ("下一题", "下一页", "下一个", "下一步")
SUBMIT_TEXTS = ("提交作业", "提交试卷", "交卷", "提交")
CONFIRM_TEXTS = ("确定", "确认", "确认提交", "确定提交", "继续提交", "确认交卷")

VISION_PROMPT = """你是一名网课答题助手。图片是智慧树作业/考试的一道题，包含题干和选项。
请直接给出正确答案，只输出一个结果:
- 单选题: 输出一个选项字母，如 B
- 多选题: 输出全部正确选项字母，如 ABD
- 判断题: 按从上到下的顺序把两个选项当作 A、B，输出正确的一个
- 填空题: 输出「FILL: 答案原文」
选项按图片中从上到下的顺序依次为 A、B、C、D、E、F...，不要输出解释或多余文字。"""

JS_IMAGES_READY = r"""
el => {
  const imgs = [...el.querySelectorAll("img")].filter(i => {
    const r = i.getBoundingClientRect();
    return r.width > 0 || r.height > 0 || i.getAttribute("src") || i.getAttribute("data-src");
  });
  return imgs.every(i => {
    if (i.getAttribute("lazy") === "loading") return false;
    return i.complete && i.naturalWidth > 0;
  });
}
"""

__all__ = [
    "CONFIRM_TEXTS",
    "JS_IMAGES_READY",
    "NEXT_TEXTS",
    "SUBMIT_TEXTS",
    "VISION_PROMPT",
    "apply_choice",
    "click_option",
    "confirm_dialog_loop",
    "find_visible_options",
    "find_visible_question",
    "goto_next_by_clicks",
    "save_or_submit_page",
    "wait_for_question_change",
    "wait_question_images",
    "wait_visible_question",
]


async def find_visible_question(
    page,
    selectors: str | Iterable[str],
    *,
    min_width: float = 20,
    min_height: float = 20,
):
    """按选择器顺序查找第一个可见的题目容器元素."""
    selector_list = (selectors,) if isinstance(selectors, str) else tuple(selectors)
    for selector in selector_list:
        try:
            handles = await page.query_selector_all(selector)
        except Exception as exc:
            logger.debug(f"查询题目选择器 {selector!r} 失败: {exc}")
            continue
        for handle in handles:
            try:
                box = await handle.bounding_box()
            except Exception:
                box = None
            if box and box.get("width", 0) > min_width and box.get("height", 0) > min_height:
                return handle
    return None


async def wait_visible_question(
    page,
    visible_fn: Callable[[object], Awaitable[object | None]],
    *,
    timeout: float = 30.0,
    poll_ms: int = 500,
    reraise_target_closed: bool = False,
):
    """轮询等待题目容器出现."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            handle = await visible_fn(page)
        except TargetClosedError:
            if reraise_target_closed:
                raise
            handle = None
        except Exception as exc:
            logger.debug(f"轮询题目容器异常: {exc}")
            handle = None
        if handle is not None:
            return handle
        await page.wait_for_timeout(poll_ms)
    return None


async def find_visible_options(handle, selectors: Iterable[str]) -> list:
    """按候选选择器顺序查找第一组可见选项句柄."""
    for selector in selectors:
        try:
            candidates = await handle.query_selector_all(selector)
        except Exception as exc:
            logger.debug(f"查询选项选择器 {selector!r} 失败: {exc}")
            continue
        visible = []
        for item in candidates:
            try:
                box = await item.bounding_box()
            except Exception:
                box = None
            if box and box.get("width", 0) > 0 and box.get("height", 0) > 0:
                visible.append(item)
        if visible:
            return visible
    return []


async def wait_question_images(
    handle,
    *,
    timeout: float = 5.0,
    js_images_ready: str = JS_IMAGES_READY,
) -> None:
    """等待题干/选项中的懒加载图片渲染完成, 避免视觉模型截到空白占位图."""
    evaluate = getattr(handle, "evaluate", None)
    if not callable(evaluate):
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if bool(await evaluate(js_images_ready)):
                return
        except Exception as exc:
            logger.debug(f"检查题目图片就绪状态失败: {exc}")
            return
        await asyncio.sleep(0.15)


async def click_option(handle) -> bool:
    """确保选项被选中: 已选中直接返回, 否则滚动点击并回退 JS 点击."""
    try:
        if await handle.evaluate(JS_OPTION_CHECKED):
            return True
    except Exception as exc:
        logger.debug(f"读取选项选中状态失败: {exc}")
    try:
        await handle.scroll_into_view_if_needed(timeout=2000)
    except Exception as exc:
        logger.debug(f"滚动选项到视口失败: {exc}")
    try:
        await handle.click(timeout=4000)
    except Exception:
        try:
            if not await handle.evaluate(JS_CLICK_OPTION):
                return False
        except Exception as exc:
            logger.debug(f"JS 兜底点击选项失败: {exc}")
            return False
    await asyncio.sleep(0.2)
    try:
        return bool(await handle.evaluate(JS_OPTION_CHECKED))
    except Exception:
        return True


async def apply_choice(
    options: list,
    idxs: list[int],
    allow_uncheck: bool = False,
) -> int:
    """按目标下标点选; 多选时取消多余的旧选项。返回成功选中的目标个数。"""
    matched = 0
    for pos, option in enumerate(options):
        if pos in idxs:
            if await click_option(option):
                matched += 1
        elif allow_uncheck:
            try:
                if await option.evaluate(JS_OPTION_CHECKED):
                    await option.click(timeout=3000)
                    await asyncio.sleep(0.1)
            except Exception as exc:
                logger.debug(f"取消多余已选选项失败(pos={pos}): {exc}")
    return matched


async def confirm_dialog_loop(
    page,
    confirm_texts=CONFIRM_TEXTS,
    *,
    click_fn=None,
    max_clicks: int = 3,
    wait_ms: int = 800,
) -> bool:
    """连续点击确认弹窗按钮, 最多尝试 max_clicks 次."""
    clicked = False
    for _ in range(max_clicks):
        if click_fn is not None:
            ok = await click_fn(page, confirm_texts)
        else:
            ok = await click_button_by_text(page, confirm_texts, max_len=12)
        if not ok:
            break
        clicked = True
        await page.wait_for_timeout(wait_ms)
    return clicked


async def wait_for_question_change(
    page,
    visible_fn: Callable[[object], Awaitable[object | None]],
    sig_fn: Callable[[object], Awaitable[str]],
    current_sig: str | None,
    *,
    polls: int = 8,
    poll_ms: int = 400,
) -> bool:
    """等待页面题目切换为与 current_sig 不同的新题."""
    for _ in range(polls):
        await page.wait_for_timeout(poll_ms)
        question = await visible_fn(page)
        if question is None:
            continue
        if current_sig is None:
            return True
        if await sig_fn(question) != current_sig:
            return True
    return False


async def goto_next_by_clicks(
    page,
    *,
    click_next_fn: Callable[[], Awaitable[bool]],
    visible_fn: Callable[[object], Awaitable[object | None]],
    sig_fn: Callable[[object], Awaitable[str]],
    current_sig: str | None = None,
    attempts: int = 3,
    polls: int = 8,
    poll_ms: int = 400,
) -> tuple[bool, bool]:
    """反复尝试点击翻页按钮并等待题干签名变化, 返回 (是否切换, 是否点击过按钮)."""
    had_button = False
    for _ in range(attempts):
        if not await click_next_fn():
            return False, had_button
        had_button = True
        if await wait_for_question_change(
            page,
            visible_fn,
            sig_fn,
            current_sig,
            polls=polls,
            poll_ms=poll_ms,
        ):
            return True, True
    return False, had_button


async def save_or_submit_page(
    page,
    auto_submit: bool,
    *,
    click_fn,
    confirm_fn,
    save_texts,
    submit_texts,
    log,
    label: str,
    event_name: str,
) -> bool:
    """根据 auto_submit 策略执行提交或暂存, 并处理确认弹窗与事件上报."""
    if auto_submit:
        if not await click_fn(page, submit_texts):
            log.warn(f"{label}页未找到提交按钮, 请手动提交.")
            log.event(event_name, 结果="未找到按钮")
            return False
        await page.wait_for_timeout(1200)
        await confirm_fn(page)
        log.info(f"{label}页已点击提交并处理确认弹窗.")
        log.event(event_name, 结果="已提交")
        return True
    if await click_fn(page, save_texts):
        await page.wait_for_timeout(800)
        await confirm_fn(page)
        log.info(f"{label}答案已暂存, 请核对后自行提交.")
        log.event(event_name, 结果="已暂存")
    else:
        log.info(f"{label}作答完成, 请核对后自行提交.")
        log.event(event_name, 结果="未提交")
    return False
