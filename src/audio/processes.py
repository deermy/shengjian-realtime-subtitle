"""Enumerate visible Windows application processes for profile matching."""

from __future__ import annotations

from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import os
import sys


@dataclass
class WindowApp:
    pid: int
    exe_name: str
    window_title: str

    @property
    def label(self) -> str:
        title = self.window_title[:36] + ("..." if len(self.window_title) > 36 else "")
        return f"{self.exe_name}  ({title})"


def list_visible_apps() -> list[WindowApp]:
    """List top-level visible windows on Windows using ctypes (no extra deps)."""
    if sys.platform != "win32":
        return []

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    seen_pids: set[int] = set()
    apps: list[WindowApp] = []

    def _get_exe_name(pid: int) -> str:
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf_len = wintypes.DWORD(260)
            buf = ctypes.create_unicode_buffer(260)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                return os.path.basename(buf.value)
            return ""
        finally:
            kernel32.CloseHandle(handle)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        title = title_buf.value.strip()
        if not title:
            return True

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == 0 or pid.value in seen_pids or pid.value == os.getpid():
            return True

        exe = _get_exe_name(pid.value)
        if not exe:
            return True

        seen_pids.add(pid.value)
        apps.append(WindowApp(pid=pid.value, exe_name=exe, window_title=title))
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    apps.sort(key=lambda a: a.exe_name.lower())
    return apps
