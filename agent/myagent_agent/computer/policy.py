"""Permission policy for computer control.

The language model is never the security authority. Every computer action is
classified here, in the backend, before it runs:

  Level 1  run automatically (observing, ordinary clicks and typing in normal apps)
  Level 2  ask the user first; "hard" confirmations are asked even in trusted mode
  Level 3  refused (password managers, security tooling, key combinations that
           lock or reboot the machine)

Control is OFF until the user switches it on, and an emergency stop makes every
action fail immediately until the user explicitly resumes.
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from ..safety import SafetyError

MAX_TRUSTED_MINUTES = 60
DEFAULT_TRUSTED_MINUTES = 30
MAX_ACTIONS_PER_MINUTE = 150


class ControlMode(str, Enum):
    OFF = "off"            # no computer control at all (default)
    ASSISTED = "assisted"  # observe freely, ordinary input is automatic, risky steps ask first
    TRUSTED = "trusted"    # time-boxed: soft confirmations are skipped; hard ones remain


@dataclass(frozen=True)
class WindowInfo:
    title: str = ""
    process: str = ""        # executable name, e.g. "chrome.exe"
    pid: int = 0
    handle: int = 0
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)  # left, top, width, height
    active: bool = False

    def label(self) -> str:
        who = self.process or "unknown app"
        return f"'{self.title}' ({who})" if self.title else f"({who})"


@dataclass(frozen=True)
class Assessment:
    level: int                    # 1, 2 or 3
    reason: str = ""
    always_confirm: bool = False  # Level 2 that even trusted mode must ask about

    @property
    def refused(self) -> bool:
        return self.level >= 3

    def needs_confirmation(self, mode: ControlMode) -> bool:
        if self.level != 2:
            return False
        return self.always_confirm or mode != ControlMode.TRUSTED


# --------------------------------------------------------------- classification data
BLOCKED_PROCESSES = {
    "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "lastpass.exe",
    "dashlane.exe", "enpass.exe", "nordpass.exe", "roboform.exe",
    "consent.exe", "credwiz.exe", "secHealthUI.exe".lower(), "regedit.exe", "reg.exe",
    "gpedit.msc", "secpol.msc", "lusrmgr.msc", "netplwiz.exe", "bitlockerwizard.exe",
    "mmc.exe", "taskschd.msc", "wf.msc", "diskpart.exe", "cipher.exe",
}
BLOCKED_TITLE_PARTS = (
    "windows security", "user account control", "registry editor", "local security policy",
    "group policy", "credential manager", "bitlocker", "windows defender", "firewall",
    "keepass", "bitwarden", "1password", "lastpass", "dashlane", "enpass", "nordpass",
)
TERMINAL_PROCESSES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "conhost.exe",
    "wsl.exe", "bash.exe", "mintty.exe", "putty.exe", "terminal", "gnome-terminal", "xterm",
}
SETTINGS_PROCESSES = {"systemsettings.exe", "control.exe", "msconfig.exe", "taskmgr.exe", "services.msc"}

# Words on a button/menu/field that mean "this has consequences": always asked about.
CONSEQUENTIAL = re.compile(
    r"\b(send|submit|post|publish|share|delete|remove|erase|format|uninstall|install|"
    r"pay|purchase|buy|order|checkout|check out|transfer|withdraw|donate|subscribe|"
    r"confirm|accept|agree|allow|sign out|log out|logout|empty recycle bin|reset|factory|"
    r"envoyer|supprimer|payer|acheter|valider|confirmer|installer|désinstaller|"
    r"إرسال|حذف|دفع|شراء|تأكيد)\b",
    re.IGNORECASE,
)

BLOCKED_HOTKEYS = {
    "ctrl+alt+delete", "ctrl+alt+del", "win+l", "win+r", "win+x", "win+pause", "ctrl+shift+esc",
    "alt+f4+ctrl", "win+ctrl+shift+b",
}
CONFIRM_HOTKEYS = {"alt+f4", "ctrl+shift+delete", "shift+delete", "ctrl+shift+n"}
CONFIRM_KEYS = {"delete"}

_MODIFIER_ALIASES = {"control": "ctrl", "cmd": "win", "command": "win", "windows": "win", "super": "win",
                     "option": "alt", "return": "enter", "escape": "esc", "del": "delete"}


def normalize_hotkey(keys: str | list[str]) -> str:
    parts = re.split(r"[+\s,]+", keys.strip().lower()) if isinstance(keys, str) else [str(k).lower() for k in keys]
    parts = [_MODIFIER_ALIASES.get(p, p) for p in parts if p]
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    return "+".join(sorted(parts, key=lambda p: (order.get(p, 9), p)))


_NAMED_KEYS = {
    "enter", "tab", "esc", "space", "backspace", "delete", "insert", "home", "end", "pageup", "pagedown",
    "up", "down", "left", "right", "ctrl", "alt", "shift", "win", "capslock", "printscreen", "numlock",
    "volumemute", "volumeup", "volumedown", "playpause", "nexttrack", "prevtrack", "apps",
} | {f"f{i}" for i in range(1, 25)}
_SINGLE_KEY = re.compile(r"^[a-z0-9\-=\[\]\\;',./`]$")


def valid_key_combo(combo: str) -> bool:
    """Only real key names, at most four at once. Rejects anything that looks like text or a command."""
    parts = combo.split("+")
    return 0 < len(parts) <= 4 and all(p in _NAMED_KEYS or _SINGLE_KEY.match(p) for p in parts)


def _canon(hotkey: str) -> str:
    return "+".join(sorted(hotkey.split("+")))


_BLOCKED_CANON = {_canon(h) for h in BLOCKED_HOTKEYS}
_CONFIRM_CANON = {_canon(h) for h in CONFIRM_HOTKEYS}


@dataclass
class ControlPolicy:
    path: Path | None = None
    mode: ControlMode = ControlMode.OFF
    trusted_until: float = 0.0
    stopped: bool = False
    clock: object = time.time
    _calls: deque = field(default_factory=deque)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # ------------------------------------------------------------- persistence
    def __post_init__(self) -> None:
        if self.path and self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                saved = ControlMode(data.get("mode", "off"))
                # Trusted sessions never survive a restart; assisted does.
                self.mode = ControlMode.ASSISTED if saved == ControlMode.TRUSTED else saved
            except (OSError, ValueError):
                self.mode = ControlMode.OFF

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"mode": self.mode.value}), encoding="utf-8")

    # ------------------------------------------------------------------ state
    def now(self) -> float:
        return float(self.clock())  # type: ignore[operator]

    @property
    def effective_mode(self) -> ControlMode:
        if self.mode == ControlMode.TRUSTED and self.now() >= self.trusted_until:
            self.mode = ControlMode.ASSISTED  # the time box ran out
        return self.mode

    @property
    def active(self) -> bool:
        return self.effective_mode != ControlMode.OFF and not self.stopped

    def set_mode(self, mode: ControlMode | str, minutes: float = DEFAULT_TRUSTED_MINUTES) -> None:
        mode = ControlMode(mode)
        self.stopped = False
        self.mode = mode
        if mode == ControlMode.TRUSTED:
            minutes = max(1.0, min(float(minutes), MAX_TRUSTED_MINUTES))
            self.trusted_until = self.now() + minutes * 60
        self._save()

    def emergency_stop(self) -> None:
        """Every action fails until the user turns control on again."""
        self.stopped = True
        if self.mode == ControlMode.TRUSTED:
            self.mode = ControlMode.ASSISTED

    def state(self) -> dict:
        mode = self.effective_mode
        remaining = max(0, int(self.trusted_until - self.now())) if mode == ControlMode.TRUSTED else 0
        return {"mode": mode.value, "stopped": self.stopped, "trusted_seconds_left": remaining}

    def ensure_active(self, count: bool = True) -> None:
        if self.stopped:
            raise SafetyError("Computer control was emergency-stopped. Turn it back on in the app to continue.")
        if self.effective_mode == ControlMode.OFF:
            raise SafetyError("Computer control is turned off. Turn it on in Talk → Computer control.")
        if count:
            self._rate_limit()

    def _rate_limit(self) -> None:
        with self._lock:
            now = self.now()
            while self._calls and now - self._calls[0] > 60:
                self._calls.popleft()
            if len(self._calls) >= MAX_ACTIONS_PER_MINUTE:
                raise SafetyError("That's too many computer actions in one minute, so I paused to be safe.")
            self._calls.append(now)

    # --------------------------------------------------------- classification
    @staticmethod
    def window_risk(window: WindowInfo | None) -> tuple[str, str]:
        """Return (kind, reason) where kind is 'blocked' | 'terminal' | 'settings' | 'normal' | 'unknown'."""
        if window is None:
            return "unknown", "I can't tell which window is in front."
        proc = window.process.lower()
        title = window.title.lower()
        if proc in BLOCKED_PROCESSES or any(p in title for p in BLOCKED_TITLE_PARTS):
            return "blocked", f"{window.label()} is a password, security or system-protection tool."
        if proc in TERMINAL_PROCESSES:
            return "terminal", f"{window.label()} is a terminal."
        if proc in SETTINGS_PROCESSES:
            return "settings", f"{window.label()} changes system settings."
        return "normal", ""

    def assess(self, action: str, args: dict, window: WindowInfo | None, element_name: str = "",
               element_unknown: bool = False) -> Assessment:
        """Classify one computer action. Observation of a blocked window is refused too."""
        kind, why = self.window_risk(window)
        observe = action in {"screenshot", "inspect_window", "list_windows", "computer_status", "wait"}
        if action in {"list_windows", "computer_status", "wait"}:
            return Assessment(1)
        if kind == "blocked":
            return Assessment(3, f"{why} I won't look at it or control it.")
        if action == "read_clipboard":
            return Assessment(2, "Reading the clipboard can expose copied passwords or private text.", always_confirm=True)
        if observe:
            return Assessment(1)

        if action == "hotkey" or action == "press_key":
            combo = normalize_hotkey(args.get("keys") or args.get("key") or "")
            canon = _canon(combo)
            if canon in _BLOCKED_CANON:
                return Assessment(3, f"The shortcut {combo} locks, interrupts or reconfigures the computer.")
            if canon in _CONFIRM_CANON or combo in CONFIRM_KEYS:
                return Assessment(2, f"The shortcut {combo} can close or delete things.", always_confirm=True)
            if kind == "terminal" and combo in {"enter", "ctrl+enter", "return"}:
                return Assessment(2, f"Pressing Enter in {window.label() if window else 'a terminal'} runs what is typed.", always_confirm=True)
        if action in {"type_text", "ui_set_text"} and kind == "terminal":
            return Assessment(2, "Typing into a terminal. I will show you exactly what I type.", always_confirm=True)
        if action in {"launch_application", "close_window"}:
            return Assessment(2, "Opening or closing applications changes what's on your computer.")
        if action == "write_clipboard":
            return Assessment(2, "Replacing the clipboard overwrites what you copied.")
        if kind == "settings":
            return Assessment(2, why, always_confirm=True)
        if element_name and CONSEQUENTIAL.search(element_name):
            return Assessment(2, f"'{element_name}' looks like an action with consequences.", always_confirm=True)
        if action in {"click", "drag"} and not element_name and (kind == "unknown" or element_unknown):
            return Assessment(2, why or "I can't tell what is under the pointer.")
        if action == "type_text" and kind == "unknown":
            return Assessment(2, why)
        return Assessment(1)
