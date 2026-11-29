"""Small, local-only foreground-window context for the active work session.

This deliberately reads only the foreground process name and window title. It
does not capture screenshots, page text, form fields, messages, or credentials.
"""
from __future__ import annotations
import ctypes
import os
import re
from ctypes import wintypes
from pathlib import PureWindowsPath
from typing import Any

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]+")
_SPACE = re.compile(r"\s+")
MAX_TITLE_LENGTH = 240


def _clean(value: Any, limit: int) -> str:
    text = _CONTROL_CHARS.sub(" ", str(value or ""))
    return _SPACE.sub(" ", text).strip()[:limit]


class _WindowsWindowApi:
    """Thin wrapper around Win32 APIs, isolated so it can be tested with a fake."""
    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("Foreground-window context is available on Windows only.")
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        # Explicit signatures prevent 64-bit HWND/HANDLE truncation on Windows.
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self.user32.GetWindowTextLengthW.restype = ctypes.c_int
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetWindowTextW.restype = ctypes.c_int
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel32.OpenProcess.restype = wintypes.HANDLE
        self.kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
        ]
        self.kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel32.CloseHandle.restype = wintypes.BOOL

    def foreground_window(self) -> Any:
        return self.user32.GetForegroundWindow()

    def window_title(self, hwnd: Any) -> str:
        length = self.user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buffer = ctypes.create_unicode_buffer(min(length + 1, 4096))
        self.user32.GetWindowTextW(hwnd, buffer, len(buffer))
        return buffer.value

    def process_name(self, hwnd: Any) -> str:
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = self.kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            buffer = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buffer))
            if not self.kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return ""
            return PureWindowsPath(buffer.value).name
        finally:
            self.kernel32.CloseHandle(handle)


def is_context_supported() -> bool:
    """Whether this runtime can read the foreground window metadata."""
    return os.name == "nt"


def get_active_window_context(api: Any | None = None) -> dict[str, str] | None:
    """Return safe foreground metadata, or None when unavailable."""
    if api is None:
        if not is_context_supported():
            return None
        try:
            api = _WindowsWindowApi()
        except (OSError, AttributeError):
            return None
    try:
        hwnd = api.foreground_window()
        if not hwnd:
            return None
        title = _clean(api.window_title(hwnd), MAX_TITLE_LENGTH)
        app = _clean(api.process_name(hwnd), 64)
    except (OSError, RuntimeError, AttributeError, TypeError, ValueError):
        return None
    if not title and not app:
        return None
    if app.casefold() == "myagent.exe" or title.casefold() in {"myagent", "myagent companion"}:
        return None
    return {"application": PureWindowsPath(app).name if app else "unknown", "title": title}
