"""Desktop backends: the only code that actually touches the mouse, keyboard and windows.

`DesktopBackend` is a small synchronous interface. Real implementations:
  * PyAutoGuiBackend - mouse, keyboard, screenshots, clipboard (Windows, macOS, Linux/X11)
  * WindowsBackend   - adds window enumeration, focus/close, UI Automation inspection,
                       element lookup by name, password-field detection and Start-menu app lookup

Both import their GUI libraries lazily, so the agent still starts (and the tests still
run) on machines where these optional packages are not installed.
"""
from __future__ import annotations

import os
import platform
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..safety import SafetyError
from .policy import WindowInfo


class BackendUnavailable(SafetyError):
    """A needed GUI library or OS feature is missing."""


@dataclass(frozen=True)
class UIElement:
    index: int
    name: str
    role: str
    automation_id: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)  # left, top, width, height
    enabled: bool = True
    value: str = ""
    password: bool = False

    def center(self) -> tuple[int, int]:
        left, top, w, h = self.rect
        return left + w // 2, top + h // 2

    def line(self) -> str:
        bits = [f"[{self.index}] {self.role}"]
        if self.name:
            bits.append(f'"{self.name[:60]}"')
        if self.value and not self.password:
            bits.append(f"value={self.value[:40]!r}")
        if self.password:
            bits.append("(password field)")
        if not self.enabled:
            bits.append("(disabled)")
        return " ".join(bits)


@dataclass(frozen=True)
class AppMatch:
    name: str
    target: str  # shortcut or identifier the backend can open; never shown as a raw command


class DesktopBackend(Protocol):
    name: str
    can_inspect_windows: bool

    def screen_size(self) -> tuple[int, int]: ...
    def cursor_pos(self) -> tuple[int, int]: ...
    def screenshot(self, path: Path, region: tuple[int, int, int, int] | None = None) -> Path: ...
    def move(self, x: int, y: int, duration: float = 0.15) -> None: ...
    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None: ...
    def drag(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.4) -> None: ...
    def scroll(self, amount: int, x: int | None = None, y: int | None = None) -> None: ...
    def type_text(self, text: str) -> None: ...
    def press(self, keys: str) -> None: ...
    def get_clipboard(self) -> str: ...
    def set_clipboard(self, text: str) -> None: ...
    def active_window(self) -> WindowInfo | None: ...
    def list_windows(self) -> list[WindowInfo]: ...
    def focus_window(self, window: WindowInfo) -> None: ...
    def close_window(self, window: WindowInfo) -> None: ...
    def inspect(self, window: WindowInfo, max_items: int = 80) -> list[UIElement]: ...
    def click_element(self, element: UIElement, window: WindowInfo) -> None: ...
    def set_element_text(self, element: UIElement, window: WindowInfo, text: str) -> str: ...
    def element_at(self, x: int, y: int) -> UIElement | None: ...
    def focused_is_password(self) -> bool: ...
    def find_app(self, name: str) -> AppMatch | None: ...
    def launch(self, match: AppMatch) -> None: ...


# ------------------------------------------------------------------ helpers
_SEND_KEYS_SPECIAL = re.compile(r"([{}+^%~()\[\]])")


def escape_send_keys(text: str) -> str:
    """Escape pywinauto send_keys metacharacters so text is typed literally."""
    return _SEND_KEYS_SPECIAL.sub(lambda m: "{" + m.group(1) + "}", text)


def _pyautogui():
    try:
        import pyautogui
    except Exception as exc:  # ImportError, or a display error on headless machines
        raise BackendUnavailable(
            "Computer control needs the optional packages. Run: pip install -r requirements-computer.txt "
            f"({exc.__class__.__name__}: {exc})"
        ) from exc
    pyautogui.FAILSAFE = True   # slam the mouse into a screen corner to abort any action
    pyautogui.PAUSE = 0.03
    return pyautogui


class PyAutoGuiBackend:
    name = "pyautogui"
    can_inspect_windows = False

    # --- screen & pointer
    def screen_size(self) -> tuple[int, int]:
        size = _pyautogui().size()
        return int(size.width), int(size.height)

    def cursor_pos(self) -> tuple[int, int]:
        pos = _pyautogui().position()
        return int(pos.x), int(pos.y)

    def screenshot(self, path: Path, region: tuple[int, int, int, int] | None = None) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        _pyautogui().screenshot(str(path), region=region)
        return path

    def move(self, x: int, y: int, duration: float = 0.15) -> None:
        _pyautogui().moveTo(x, y, duration=duration)

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        _pyautogui().click(x=x, y=y, button=button, clicks=clicks, interval=0.08)

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.4) -> None:
        pg = _pyautogui()
        pg.moveTo(x1, y1, duration=0.15)
        pg.dragTo(x2, y2, duration=duration, button="left")

    def scroll(self, amount: int, x: int | None = None, y: int | None = None) -> None:
        pg = _pyautogui()
        if x is not None and y is not None:
            pg.moveTo(x, y, duration=0.1)
        pg.scroll(amount)

    # --- keyboard
    def type_text(self, text: str) -> None:
        pg = _pyautogui()
        if text.isascii():
            pg.write(text, interval=0.01)
            return
        # Non-ASCII (French accents, Arabic...): paste through the clipboard, then restore it.
        previous = self.get_clipboard()
        try:
            self.set_clipboard(text)
            pg.hotkey("ctrl", "v")
        finally:
            self.set_clipboard(previous)

    def press(self, keys: str) -> None:
        parts = [p for p in keys.split("+") if p]
        pg = _pyautogui()
        if len(parts) == 1:
            pg.press(parts[0])
        else:
            pg.hotkey(*parts)

    # --- clipboard
    def get_clipboard(self) -> str:
        try:
            import pyperclip
        except ImportError as exc:
            raise BackendUnavailable("Clipboard access needs: pip install pyperclip") from exc
        return pyperclip.paste()

    def set_clipboard(self, text: str) -> None:
        try:
            import pyperclip
        except ImportError as exc:
            raise BackendUnavailable("Clipboard access needs: pip install pyperclip") from exc
        pyperclip.copy(text)

    # --- windows: unavailable on the generic backend
    def active_window(self) -> WindowInfo | None:
        return None

    def list_windows(self) -> list[WindowInfo]:
        raise BackendUnavailable("Listing windows is only supported on Windows.")

    def focus_window(self, window: WindowInfo) -> None:
        raise BackendUnavailable("Focusing windows is only supported on Windows.")

    def close_window(self, window: WindowInfo) -> None:
        raise BackendUnavailable("Closing windows is only supported on Windows.")

    def inspect(self, window: WindowInfo, max_items: int = 80) -> list[UIElement]:
        raise BackendUnavailable("Reading window controls is only supported on Windows (UI Automation).")

    def click_element(self, element: UIElement, window: WindowInfo) -> None:
        x, y = element.center()
        self.click(x, y)

    def set_element_text(self, element: UIElement, window: WindowInfo, text: str) -> str:
        raise BackendUnavailable("Setting control text is only supported on Windows.")

    def element_at(self, x: int, y: int) -> UIElement | None:
        return None

    def focused_is_password(self) -> bool:
        return False

    def find_app(self, name: str) -> AppMatch | None:
        return None

    def launch(self, match: AppMatch) -> None:
        raise BackendUnavailable("Launching applications by name is only supported on Windows.")


# ------------------------------------------------------------------ Windows
class WindowsBackend(PyAutoGuiBackend):
    """Windows desktop: Win32 for windows and processes, UI Automation (pywinauto) for controls."""

    name = "windows"
    can_inspect_windows = True

    def __init__(self) -> None:
        self._elements: dict[int, object] = {}  # index -> pywinauto wrapper from the last inspect()
        try:  # without this, screen coordinates and UI Automation rectangles disagree on scaled displays
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

    # --- Win32 plumbing (ctypes with explicit signatures so 64-bit handles are not truncated)
    @staticmethod
    def _user32():
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        return u

    @staticmethod
    def _process_name(pid: int) -> str:
        import ctypes
        from ctypes import wintypes

        k = ctypes.windll.kernel32
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
            return ""
        finally:
            k.CloseHandle(handle)

    def _info(self, hwnd: int, foreground: int) -> WindowInfo | None:
        import ctypes
        from ctypes import wintypes

        u = self._user32()
        length = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        u.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        return WindowInfo(
            title=buf.value,
            process=self._process_name(pid.value),
            pid=int(pid.value),
            handle=int(hwnd or 0),
            rect=(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top),
            active=bool(hwnd) and hwnd == foreground,
        )

    def active_window(self) -> WindowInfo | None:
        try:
            u = self._user32()
            hwnd = u.GetForegroundWindow()
            return self._info(hwnd, hwnd) if hwnd else None
        except Exception:
            return None  # unknown window => the policy treats it conservatively

    def list_windows(self) -> list[WindowInfo]:
        import ctypes
        from ctypes import wintypes

        u = self._user32()
        foreground = u.GetForegroundWindow()
        found: list[WindowInfo] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if u.IsWindowVisible(hwnd) and u.GetWindowTextLengthW(hwnd) > 0:
                info = self._info(hwnd, foreground)
                if info and info.rect[2] > 0 and info.rect[3] > 0:
                    found.append(info)
            return True

        u.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        u.EnumWindows(callback_type(callback), 0)
        return found

    def focus_window(self, window: WindowInfo) -> None:
        u = self._user32()
        u.ShowWindow(window.handle, 9)  # SW_RESTORE, so a minimized window comes back
        if not u.SetForegroundWindow(window.handle):
            # Windows may refuse focus stealing; a synthetic Alt press lets it through.
            _pyautogui().press("alt")
            u.SetForegroundWindow(window.handle)

    def close_window(self, window: WindowInfo) -> None:
        self._user32().PostMessageW(window.handle, 0x0010, 0, 0)  # WM_CLOSE: a polite close, apps may ask to save

    # --- UI Automation
    @staticmethod
    def _uia():
        try:
            from pywinauto import Desktop
        except Exception as exc:
            raise BackendUnavailable("Reading controls needs: pip install pywinauto") from exc
        return Desktop(backend="uia")

    def inspect(self, window: WindowInfo, max_items: int = 80) -> list[UIElement]:
        from pywinauto.controls.uiawrapper import UIAWrapper

        top = self._uia().window(handle=window.handle).element_info
        interesting = {"Button", "Edit", "CheckBox", "RadioButton", "ComboBox", "ListItem", "MenuItem",
                       "TabItem", "Hyperlink", "TreeItem", "Document", "Slider", "SplitButton", "Text", "DataItem"}
        self._elements = {}
        out: list[UIElement] = []
        queue = [(top, 0)]
        while queue and len(out) < max_items:
            info, depth = queue.pop(0)
            try:
                children = info.children() if depth < 7 else []
            except Exception:
                children = []
            queue.extend((c, depth + 1) for c in children)
            if depth == 0:
                continue
            try:
                role = info.control_type or ""
                name = info.name or ""
                if role not in interesting or not info.visible or (role == "Text" and not name):
                    continue
                r = info.rectangle
                if r.width() <= 0 or r.height() <= 0:
                    continue
                wrapper = UIAWrapper(info)
                password = self._is_password(info)
                value = ""
                if role in {"Edit", "ComboBox"} and not password:
                    try:
                        value = wrapper.get_value() if hasattr(wrapper, "get_value") else ""
                    except Exception:
                        value = ""
                index = len(out) + 1
                self._elements[index] = wrapper
                out.append(UIElement(index, name, role, info.automation_id or "",
                                     (r.left, r.top, r.width(), r.height()), bool(info.enabled), value or "", password))
            except Exception:
                continue  # one unreadable control must not abort the whole inspection
        return out

    @staticmethod
    def _is_password(info) -> bool:
        try:
            return bool(info.element.CurrentIsPassword)
        except Exception:
            return False

    def click_element(self, element: UIElement, window: WindowInfo) -> None:
        wrapper = self._elements.get(element.index)
        if wrapper is None:
            raise SafetyError("That control is no longer available. Inspect the window again.")
        try:
            wrapper.click_input()
        except Exception as exc:
            raise SafetyError(f"I couldn't click that control ({exc.__class__.__name__}).") from exc

    def set_element_text(self, element: UIElement, window: WindowInfo, text: str) -> str:
        wrapper = self._elements.get(element.index)
        if wrapper is None:
            raise SafetyError("That field is no longer available. Inspect the window again.")
        if element.password:
            raise SafetyError("I don't type into password fields. Please enter it yourself.")
        try:
            wrapper.set_edit_text(text)
            return str(wrapper.get_value())
        except Exception:
            wrapper.click_input()
            self._keyboard_send(escape_send_keys(text))
            try:
                return str(wrapper.get_value())
            except Exception:
                return ""

    def element_at(self, x: int, y: int) -> UIElement | None:
        try:
            import ctypes.wintypes

            from pywinauto.uia_defines import IUIA
            from pywinauto.uia_element_info import UIAElementInfo

            info = UIAElementInfo(IUIA().iuia.ElementFromPoint(ctypes.wintypes.POINT(int(x), int(y))))
            r = info.rectangle
            return UIElement(0, info.name or "", info.control_type or "", info.automation_id or "",
                             (r.left, r.top, r.width(), r.height()), bool(info.enabled), "", self._is_password(info))
        except Exception:
            return None

    def focused_is_password(self) -> bool:
        try:
            from pywinauto.uia_element_info import UIAElementInfo

            return self._is_password(UIAElementInfo())  # no argument = the control that has keyboard focus
        except Exception:
            return False

    # --- typing: real Unicode input, no clipboard needed
    @staticmethod
    def _keyboard_send(escaped: str) -> None:
        from pywinauto import keyboard

        keyboard.send_keys(escaped, with_spaces=True, with_tabs=True, with_newlines=True, pause=0.005)

    def type_text(self, text: str) -> None:
        try:
            self._keyboard_send(escape_send_keys(text))
        except ImportError:
            super().type_text(text)

    # --- launching by name, like picking from the Start menu
    _start_apps_cache: tuple[float, list[tuple[str, str]]] | None = None

    @staticmethod
    def parse_start_apps(raw: str) -> list[tuple[str, str]]:
        """Parse `Get-StartApps | ConvertTo-Json` output into (display name, AppID) pairs."""
        import json

        raw = raw.strip().lstrip("\ufeff")
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, dict):  # PowerShell emits a bare object when there is exactly one app
            data = [data]
        return [(str(d["Name"]), str(d["AppID"])) for d in data if isinstance(d, dict) and d.get("Name") and d.get("AppID")]

    def _start_apps(self) -> list[tuple[str, str]]:
        """Every app in the Start menu, including Microsoft Store apps (Notepad, Calculator, ...)."""
        import time

        cached = WindowsBackend._start_apps_cache
        if cached and time.time() - cached[0] < 300:
            return cached[1]
        apps: list[tuple[str, str]] = []
        try:
            script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                      "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
            out = subprocess.run(  # fixed command: nothing the user or the model typed is ever put in it
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=20, creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
            apps = self.parse_start_apps(out.stdout.decode("utf-8", errors="replace"))
        except Exception:
            apps = []
        WindowsBackend._start_apps_cache = (time.time(), apps)
        return apps

    @staticmethod
    def _score(wanted: str, candidate: str) -> int:
        stem = re.sub(r"[^\w ]", "", candidate.lower()).strip()
        if stem == wanted:
            return 100
        if wanted in stem or all(t in stem for t in wanted.split()):
            return 50 - len(stem)
        return -1

    def find_app(self, name: str) -> AppMatch | None:
        wanted = re.sub(r"[^\w ]", "", name.lower()).strip()
        if not wanted:
            return None
        best: tuple[int, AppMatch] | None = None
        for app_name, app_id in self._start_apps():
            score = self._score(wanted, app_name)
            if score >= 0 and (best is None or score > best[0]):
                best = (score, AppMatch(app_name, "shell:AppsFolder\\" + app_id))
        if best:
            return best[1]
        # Fallback: classic Start-menu shortcuts.
        roots = [Path(os.environ.get(v, "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
                 for v in ("ProgramData", "APPDATA")]
        for root in roots:
            if not root.is_dir():
                continue
            for link in root.rglob("*.lnk"):
                score = self._score(wanted, link.stem)
                if score >= 0 and (best is None or score > best[0]):
                    best = (score, AppMatch(link.stem, str(link)))
        return best[1] if best else None

    def launch(self, match: AppMatch) -> None:
        os.startfile(match.target)  # type: ignore[attr-defined]  # opens the shortcut as a click in the Start menu would


def default_backend() -> DesktopBackend:
    return WindowsBackend() if platform.system() == "Windows" else PyAutoGuiBackend()
