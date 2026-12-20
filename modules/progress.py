# encoding=utf-8
import os
import random
import sys
import time
from playwright.async_api import Page, TimeoutError
from modules.lesson_navigation import (
    CatalogSelectors,
    lesson_progress,
    parse_progress_value,
)
from modules.logger import Logger

logger = Logger()

_progress_sink = None
_nontty_progress_state: dict[str, tuple[float, float]] = {}


def _stdout_is_tty() -> bool:
    if os.environ.get("NO_COLOR", "").strip():
        return False
    stream = sys.stdout
    isatty = getattr(stream, "isatty", None)
    try:
        return bool(stream is not None and callable(isatty) and isatty())
    except Exception:
        return False


def reset_nontty_progress_state() -> None:
    _nontty_progress_state.clear()


def _should_print_nontty(
    key: str,
    percent: float,
    *,
    step: float = 5.0,
    interval_sec: float = 60.0,
) -> bool:
    now = time.monotonic()
    prev = _nontty_progress_state.get(key)
    if prev is None:
        _nontty_progress_state[key] = (percent, now)
        return True
    last_percent, last_ts = prev
    if (
        percent < last_percent
        or (percent >= 100 and last_percent < 100)
        or (percent - last_percent >= step)
        or (now - last_ts >= interval_sec)
    ):
        _nontty_progress_state[key] = (percent, now)
        return True
    return False


def set_progress_sink(sink):
    """注册可选的结构化进度回调（供内置桌面后端使用，不影响 CLI）。"""
    global _progress_sink
    _progress_sink = sink


def _emit_progress(desc, percent, remaining=None):
    sink = _progress_sink
    if sink is None:
        return
    try:
        sink(str(desc or ""), float(percent), None if remaining is None else float(remaining))
    except Exception:
        pass


# 视频区域内移动鼠标
async def move_mouse(page: Page):
    try:
        await page.wait_for_selector(".videoArea", state="attached", timeout=5000)
        elem = page.locator(".videoArea")
        await elem.hover(timeout=4000)
        pos = await elem.bounding_box()
        if not pos:
            return
        # Calculate the target position to move the mouse
        target_x = pos['x'] + random.uniform(-10, 10)
        target_y = pos['y'] + random.uniform(-10, 10)
        await page.mouse.move(target_x, target_y)
    except TimeoutError:
        return


# 获取课程进度
async def get_course_progress(page: Page, catalog: CatalogSelectors) -> str:
    await move_mouse(page)
    current_lesson = page.locator(catalog.active).first
    if await current_lesson.count() == 0:
        return "0%"
    return f"{await lesson_progress(current_lesson, catalog)}%"


# 打印课程播放进度
def show_course_progress(desc, cur_time=None, limit_time=0):
    assert limit_time >= 0, "limit_time 必须为非负数!"
    if limit_time == 0:
        cur_time = "0%" if cur_time == '' or cur_time is None else cur_time
        percent = parse_progress_value(str(cur_time).rstrip("%"))
        length = int(percent * 30 // 100)
        progress = ("█" * length).ljust(30, " ")
        if _stdout_is_tty():
            print(f"\r{desc} |{progress}| {percent}%\t".ljust(50), end="", flush=True)
        elif _should_print_nontty(f"course:{desc}", float(percent), step=5.0, interval_sec=60.0):
            print(f"{desc} |{progress}| {percent}%", flush=True)
        _emit_progress(desc, percent, None)
    else:
        cur_time = 0 if cur_time == '' or cur_time is None else cur_time
        if isinstance(cur_time, str):
            cur_time = 0
        left_time = round(limit_time - cur_time, 1)
        percent = int(cur_time / limit_time * 100)
        if left_time <= 0:
            percent = 100
        percent = max(0, min(percent, 100))
        length = int(percent * 20 // 100)
        progress = ("█" * length).ljust(20, " ")
        if _stdout_is_tty():
            print(f"\r{desc} |{progress}| {percent}%\t剩余 {left_time} min\t".ljust(50), end="", flush=True)
        elif _should_print_nontty(f"course:{desc}", float(percent), step=5.0, interval_sec=60.0):
            print(f"{desc} |{progress}| {percent}%\t剩余 {left_time} min", flush=True)
        _emit_progress(desc, percent, max(0.0, left_time))


# 打印通用版进度条
def show_progress(desc, current, total, suffix="", width=30):
    if total <= 0:
        if _stdout_is_tty():
            print(f"\r{desc} 已下载 {current} bytes\t{suffix}".ljust(50), end="", flush=True)
        elif _should_print_nontty(f"dl:{desc}", float(current), step=1024 * 1024, interval_sec=5.0):
            print(f"{desc} 已下载 {current} bytes\t{suffix}".rstrip(), flush=True)
        return
    percent = int(current / total * 100)
    length = int(percent * width // 100)
    progress = ("█" * length).ljust(width, " ")
    if _stdout_is_tty():
        print(f"\r{desc} |{progress}| {percent}%\t{suffix}".ljust(50), end="", flush=True)
    elif _should_print_nontty(f"dl:{desc}", float(percent), step=10.0, interval_sec=10.0):
        print(f"{desc} |{progress}| {percent}%\t{suffix}".rstrip(), flush=True)
    _emit_progress(desc, max(0, min(percent, 100)), None)
