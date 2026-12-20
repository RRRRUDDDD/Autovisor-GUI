# encoding=utf-8
"""全局快捷键 Ctrl+Alt+H：在「屏幕外」与「前台」之间切换播放窗口.

GUI 还没提供按钮时，用这个快捷键就能随时把浏览器拉出来看一眼再收回，
不影响任务运行。实现上用 Win32 RegisterHotKey + 独立消息循环线程，按到
快捷键时把协程调度回主事件循环执行窗口操作。
"""
from __future__ import annotations

import asyncio
import ctypes
import sys
import threading

from modules.logger import Logger
from modules.window_control import is_window_hidden, toggle_window

logger = Logger()

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
HOTKEY_ID = 0xA171
VK_H = 0x48
HOTKEY_LABEL = "Ctrl+Alt+H"


def _create_user32_dll():
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.RegisterHotKey.argtypes = [
        wintypes.HWND,
        ctypes.c_int,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    return user32


class WindowHotkey:
    def __init__(self, page, loop: asyncio.AbstractEventLoop, log=None) -> None:
        self._page = page
        self._loop = loop
        self._log = log or logger
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._ok = False
        self._user32 = None

    def register(self) -> bool:
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, name="window-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=1.5)
        return self._ok

    def unregister(self) -> None:
        if sys.platform != "win32" or not self._thread_id:
            return
        user32 = self._user32
        if user32 is None:
            try:
                user32 = _create_user32_dll()
            except Exception:
                user32 = None
        if user32 is not None:
            for _ in range(5):
                try:
                    if user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0):
                        break
                except Exception:
                    break
                if self._thread is None or not self._thread.is_alive():
                    break
                self._thread.join(timeout=0.05)
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            if self._thread.is_alive() and user32 is not None:
                try:
                    user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
                    self._thread.join(timeout=0.5)
                except Exception:
                    pass

    async def _toggle(self) -> None:
        try:
            await toggle_window(self._page)
            state = "屏幕外" if is_window_hidden(self._page) else "前台"
            self._log.event("快捷键切换窗口", 快捷键=HOTKEY_LABEL, 结果=state)
        except Exception as exc:  # noqa: BLE001
            self._log.warn(f"快捷键切换窗口失败: {type(exc).__name__}: {exc}")

    def _run(self) -> None:
        from ctypes import wintypes

        user32 = _create_user32_dll()
        self._user32 = user32
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        self._thread_id = int(kernel32.GetCurrentThreadId())
        # 强制创建线程消息队列，避免 unregister 在进入 GetMessageW 前发 WM_QUIT 丢消息
        message = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_NOREMOVE)
        registered = bool(
            user32.RegisterHotKey(
                None, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_H
            )
        )
        self._ok = registered
        self._ready.set()
        if not registered:
            self._log.warn(f"注册全局快捷键 {HOTKEY_LABEL} 失败(可能被其它程序占用).")
            return
        self._log.info(f"已注册全局快捷键 {HOTKEY_LABEL}: 切换播放窗口显示/移出.")

        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY and int(message.wParam) == HOTKEY_ID:
                try:
                    asyncio.run_coroutine_threadsafe(self._toggle(), self._loop)
                except Exception:
                    pass
        user32.UnregisterHotKey(None, HOTKEY_ID)