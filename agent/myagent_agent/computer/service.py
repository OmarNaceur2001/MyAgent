"""ComputerService: runs computer actions behind the policy and verifies what happened.

Flow for every tool call (see Brain._execute):
  1. gate()    - policy.ensure_active, classify the action against the CURRENT window,
                 refuse (Level 3) or return the question the user must approve (Level 2)
  2. handler   - re-classify at execution time (the window may have changed while the user
                 was deciding), perform the action off the event loop, then report the
                 window that is in front afterwards instead of claiming success blindly
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Awaitable, Callable

from .. import events
from ..desktop_apps import APPS, launch_allowed_app
from ..safety import SafetyError, untrusted_data
from .backend import AppMatch, DesktopBackend, UIElement
from .policy import (TERMINAL_PROCESSES, Assessment, ControlPolicy, WindowInfo, normalize_hotkey,
                     valid_key_combo)
from .vision import VisionModel

Emit = Callable[[dict], Awaitable[None]]
MAX_TEXT = 2000
_APP_WORDS = {"cmd", "powershell", "pwsh", "terminal", "wsl", "bash", "putty", "mintty"}
_BLOCKED_APP_WORDS = {"regedit", "registry", "keepass", "bitwarden", "1password", "lastpass", "dashlane",
                      "enpass", "nordpass", "roboform", "defender", "security", "gpedit", "diskpart"}


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


class ComputerService:
    def __init__(self, policy: ControlPolicy, backend: DesktopBackend, vision: VisionModel | None = None,
                 screens_dir: Path | None = None, emit: Emit | None = None):
        self.policy = policy
        self.backend = backend
        self.vision = vision
        self.screens_dir = screens_dir
        self.emit = emit
        self._cache: list[UIElement] = []
        self._cache_window: int | None = None
        self._approved: tuple | None = None  # fingerprint of the action the user was just asked about

    # ------------------------------------------------------------ state & control
    @property
    def is_active(self) -> bool:
        return self.policy.active

    async def _announce(self) -> None:
        if self.emit:
            await self.emit(events.event("computer.state", **self.policy.state(), backend=self.backend.name,
                                         windows=self.backend.can_inspect_windows,
                                         vision=bool(self.vision and self.vision.enabled)))

    async def set_mode(self, mode: str, minutes: float = 30) -> None:
        self.policy.set_mode(mode, minutes)
        await self._announce()

    async def emergency_stop(self) -> None:
        self.policy.emergency_stop()
        await self._announce()

    # ------------------------------------------------------------------ helpers
    async def _window(self) -> WindowInfo | None:
        return await asyncio.to_thread(self.backend.active_window)

    @staticmethod
    def _fingerprint(action: str, args: dict, window: WindowInfo | None) -> tuple:
        return action, json.dumps(args, sort_keys=True, default=str), window.handle if window else None

    def _check_xy(self, x, y) -> tuple[int, int]:
        try:
            x, y = int(x), int(y)
        except (TypeError, ValueError):
            raise SafetyError("Coordinates must be whole numbers.")
        w, h = self.backend.screen_size()
        if not (0 <= x < w and 0 <= y < h):
            raise SafetyError(f"({x}, {y}) is outside the screen ({w}×{h}).")
        return x, y

    def _find_cached(self, args: dict, window: WindowInfo | None) -> UIElement:
        if window is None or self._cache_window != window.handle or not self._cache:
            raise SafetyError("I haven't inspected this window yet. Use inspect_window first.")
        if args.get("index") is not None:
            try:
                idx = int(args["index"])
            except (TypeError, ValueError):
                raise SafetyError("index must be a number from inspect_window.")
            for el in self._cache:
                if el.index == idx:
                    return el
            raise SafetyError(f"There is no control [{idx}]. Inspect the window again.")
        name = str(args.get("name", "")).strip().casefold()
        if not name:
            raise SafetyError("Give the control's index or name.")
        matches = [e for e in self._cache if name in e.name.casefold()]
        exact = [e for e in matches if e.name.casefold() == name]
        pool = exact or matches
        if not pool:
            raise SafetyError(f"I can't find a control named '{args.get('name')}'. Inspect the window to see what's there.")
        if len(pool) > 1:
            listing = "; ".join(e.line() for e in pool[:5])
            raise SafetyError(f"More than one control matches: {listing}. Use the index.")
        return pool[0]

    async def _describe(self, action: str, args: dict, window: WindowInfo | None) -> tuple[str, str, bool]:
        """Return (confirmation sentence, element name for risk checks, element unknown)."""
        where = window.label() if window else "the front window"
        element_name, unknown = "", False
        if action in {"ui_click", "ui_set_text"}:
            el = self._find_cached(args, window)
            element_name = el.name
            if action == "ui_click":
                return f"Click “{el.name or el.role}” in {where}?", element_name, False
            return f"Type {_clip(json.dumps(str(args.get('text', '')), ensure_ascii=False), 120)} into “{el.name or el.role}” in {where}?", element_name, False
        if action == "click":
            x, y = self._check_xy(args.get("x"), args.get("y"))
            el = await asyncio.to_thread(self.backend.element_at, x, y)
            element_name, unknown = (el.name if el else ""), el is None
            target = f"“{el.name or el.role}”" if el and (el.name or el.role) else f"the point ({x}, {y})"
            kind = {"right": "Right-click", "middle": "Middle-click"}.get(str(args.get("button", "left")), "Click")
            if int(args.get("clicks") or 1) == 2:
                kind = "Double-click"
            return f"{kind} {target} in {where}?", element_name, unknown
        if action == "drag":
            return f"Drag from ({args.get('x1')}, {args.get('y1')}) to ({args.get('x2')}, {args.get('y2')}) in {where}?", "", True
        if action == "type_text":
            return f"Type {_clip(json.dumps(str(args.get('text', '')), ensure_ascii=False), 160)} into {where}?", "", False
        if action in {"press_key", "hotkey"}:
            return f"Press {normalize_hotkey(args.get('keys') or args.get('key') or '')} in {where}?", "", False
        if action == "launch_application":
            return f"Open the application “{args.get('name')}”?", "", False
        if action == "close_window":
            return f"Close the window “{args.get('title')}”?", "", False
        if action == "read_clipboard":
            return "Read what's on your clipboard?", "", False
        if action == "write_clipboard":
            return "Replace your clipboard contents?", "", False
        return f"{action} in {where}?", "", False

    # ------------------------------------------------------------------- gating
    async def gate(self, action: str, args: dict) -> str | None:
        """Raise SafetyError to refuse; return a question for the user, or None to proceed."""
        if action not in {"computer_status"}:
            self.policy.ensure_active()
        self._approved = None
        window = await self._window()
        if action == "launch_application":
            return await self._gate_launch(args)
        if action == "close_window":
            return await self._gate_close(args)
        text, element_name, unknown = await self._describe(action, args, window)
        decision = self.policy.assess(action, args, window, element_name, unknown)
        if action in {"type_text", "ui_set_text"} and await asyncio.to_thread(self.backend.focused_is_password):
            raise SafetyError("The focused field is a password field. I never type into those, please enter it yourself.")
        if decision.refused:
            raise SafetyError(decision.reason)
        if decision.needs_confirmation(self.policy.effective_mode):
            self._approved = self._fingerprint(action, args, window)
            return f"{text} ({decision.reason})" if decision.reason else text
        return None

    async def _gate_close(self, args: dict) -> str | None:
        target = await self._target(str(args.get("title", "")) or None)
        decision = self.policy.assess("close_window", args, target)
        if decision.refused or self.policy.window_risk(target)[0] == "blocked":
            raise SafetyError(decision.reason or "I won't touch that window.")
        if decision.needs_confirmation(self.policy.effective_mode):
            self._approved = ("close_window", target.handle)
            return f"Close the window {target.label()}? Unsaved work may be lost unless the app asks first."
        return None

    async def _gate_launch(self, args: dict) -> str | None:
        name = str(args.get("name", "")).strip()
        if not name:
            raise SafetyError("Which application should I open?")
        lowered = re.sub(r"\.exe$", "", name.lower())
        words = set(re.split(r"[\s_\-]+", lowered))
        if words & _BLOCKED_APP_WORDS:
            raise SafetyError(f"I won't open '{name}': it manages passwords, security or system protection.")
        if lowered.replace(" ", "_") in APPS:
            return None  # the built-in allowlist stays a one-step, no-question action
        match = await asyncio.to_thread(self.backend.find_app, name)
        if match is None:
            raise SafetyError(f"I couldn't find an application called '{name}' in the Start menu.")
        is_terminal = bool(words & _APP_WORDS) or match.name.lower() in TERMINAL_PROCESSES
        decision = Assessment(2, "A terminal can run commands." if is_terminal else "", always_confirm=is_terminal)
        if decision.needs_confirmation(self.policy.effective_mode):
            self._approved = ("launch_application", match.name.lower(), None)
            return f"Open “{match.name}”?" + (f" ({decision.reason})" if decision.reason else "")
        return None

    async def _recheck(self, action: str, args: dict) -> WindowInfo | None:
        """Run just before acting: stop if the situation changed since the user approved."""
        self.policy.ensure_active(count=False)
        window = await self._window()
        text, element_name, unknown = await self._describe(action, args, window)
        decision = self.policy.assess(action, args, window, element_name, unknown)
        if decision.refused:
            raise SafetyError(decision.reason)
        approved, self._approved = self._approved, None  # an approval is good for one action only
        fingerprint = self._fingerprint(action, args, window)
        asked_about_this = approved is not None and approved[:2] == fingerprint[:2]
        if (asked_about_this and approved != fingerprint) or (
                decision.needs_confirmation(self.policy.effective_mode) and approved != fingerprint):
            raise SafetyError("The front window changed after you approved this, so I stopped. Ask me again.")
        return window

    async def _after(self, before: WindowInfo | None, note: str) -> str:
        await asyncio.sleep(0.25)  # let the application react
        after = await self._window()
        shown = after.label() if after else "unknown window"
        changed = " (changed)" if before and after and before.handle != after.handle else ""
        return f"{note} Front window now: {shown}{changed}."

    # ----------------------------------------------------------------- observing
    async def computer_status(self, a: dict) -> str:
        w, h = await asyncio.to_thread(self.backend.screen_size)
        window = await self._window()
        s = self.policy.state()
        status = (f"Control mode: {s['mode']}{' (emergency stopped)' if s['stopped'] else ''}. Screen {w}×{h}. "
                  f"Front window: {window.label() if window else 'unknown'}. "
                  f"Window inspection: {'yes' if self.backend.can_inspect_windows else 'no (Windows only)'}. "
                  f"Vision model: {self.vision.model if self.vision and self.vision.enabled else 'none'}.")
        return untrusted_data(status, "computer-status")

    async def list_windows(self, a: dict) -> str:
        wins = await asyncio.to_thread(self.backend.list_windows)
        shown = [w for w in wins if self.policy.window_risk(w)[0] != "blocked"][:30]
        lines = [f"- {w.title[:70]} ({w.process}){' [front]' if w.active else ''}" for w in shown]
        return untrusted_data("\n".join(lines) or "No visible windows.", "window-list")

    async def _target(self, title: str | None) -> WindowInfo:
        if not title:
            window = await self._window()
            if window is None:
                raise SafetyError("I can't tell which window is in front. Name the window.")
            return window
        wanted = title.casefold()
        wins = [w for w in await asyncio.to_thread(self.backend.list_windows) if wanted in w.title.casefold()]
        if not wins:
            raise SafetyError(f"No window title contains '{title}'.")
        wins.sort(key=lambda w: (not w.active, len(w.title)))
        if len(wins) > 1 and wins[0].title.casefold() != wanted and not wins[0].active:
            listing = "; ".join(w.title[:40] for w in wins[:4])
            raise SafetyError(f"More than one window matches: {listing}. Use a more exact title.")
        return wins[0]

    async def inspect_window(self, a: dict) -> str:
        window = await self._target(a.get("title"))
        kind, why = self.policy.window_risk(window)
        if kind == "blocked":
            raise SafetyError(why + " I won't look at it.")
        elements = await asyncio.to_thread(self.backend.inspect, window)
        self._cache, self._cache_window = elements, window.handle
        lines = [e.line() for e in elements] or ["(no readable controls; try a screenshot)"]
        controls = _clip("\n".join(lines), 4500)
        return untrusted_data(
            f"Window {window.label()}:\n{controls}",
            "window-controls",
        )

    async def screenshot(self, a: dict) -> str:
        if self.screens_dir is None:
            raise SafetyError("Screenshots are not configured.")
        window = await self._window()
        scope = str(a.get("scope", "screen"))
        region = None
        origin = (0, 0)
        if scope == "window":
            if window is None:
                raise SafetyError("I can't tell which window is in front.")
            region, origin = window.rect, window.rect[:2]
        self.screens_dir.mkdir(parents=True, exist_ok=True)
        for old in sorted(self.screens_dir.glob("screen-*.png"))[:-7]:
            old.unlink(missing_ok=True)  # keep only the most recent few: screenshots can hold private data
        path = self.screens_dir / f"screen-{int(time.time() * 1000)}.png"
        await asyncio.to_thread(self.backend.screenshot, path, region)
        if not (self.vision and self.vision.enabled):
            return ("Captured a screenshot, but no vision model is configured, so I can't read it. "
                    "inspect_window gives me the window's controls as text instead.")
        text = await self.vision.describe(path, a.get("question"))
        off = f" Image origin is screen point {origin}; add it to image coordinates." if origin != (0, 0) else ""
        return untrusted_data(f"{_clip(text, 3000)}{off}", "screen-image")

    async def read_clipboard(self, a: dict) -> str:
        text = await asyncio.to_thread(self.backend.get_clipboard)
        return untrusted_data(f"Clipboard ({len(text)} characters): {_clip(text, 1500)}", "clipboard")

    async def wait(self, a: dict) -> str:
        seconds = max(0.0, min(float(a.get("seconds", 1)), 10.0))
        await asyncio.sleep(seconds)
        return f"Waited {seconds:g} seconds."

    # --------------------------------------------------------------------- acting
    async def focus_window(self, a: dict) -> str:
        self.policy.ensure_active(count=False)
        window = await self._target(str(a.get("title", "")) or None)
        if self.policy.window_risk(window)[0] == "blocked":
            raise SafetyError("I won't switch to that window.")
        await asyncio.to_thread(self.backend.focus_window, window)
        return await self._after(None, f"Switched to {window.label()}.")

    async def click(self, a: dict) -> str:
        window = await self._recheck("click", a)
        x, y = self._check_xy(a.get("x"), a.get("y"))
        button = str(a.get("button", "left"))
        if button not in {"left", "right", "middle"}:
            raise SafetyError("button must be left, right or middle.")
        clicks = max(1, min(int(a.get("clicks") or 1), 3))
        await asyncio.to_thread(self.backend.click, x, y, button, clicks)
        return await self._after(window, f"Clicked ({x}, {y}) with the {button} button.")

    async def move_mouse(self, a: dict) -> str:
        self.policy.ensure_active(count=False)
        x, y = self._check_xy(a.get("x"), a.get("y"))
        await asyncio.to_thread(self.backend.move, x, y, 0.15)
        return f"Moved the pointer to ({x}, {y})."

    async def drag(self, a: dict) -> str:
        window = await self._recheck("drag", a)
        x1, y1 = self._check_xy(a.get("x1"), a.get("y1"))
        x2, y2 = self._check_xy(a.get("x2"), a.get("y2"))
        await asyncio.to_thread(self.backend.drag, x1, y1, x2, y2, 0.4)
        return await self._after(window, f"Dragged from ({x1}, {y1}) to ({x2}, {y2}).")

    async def scroll(self, a: dict) -> str:
        window = await self._recheck("scroll", a)
        amount = max(-50, min(int(a.get("amount", -3)), 50))
        x = y = None
        if a.get("x") is not None and a.get("y") is not None:
            x, y = self._check_xy(a["x"], a["y"])
        await asyncio.to_thread(self.backend.scroll, amount, x, y)
        return await self._after(window, f"Scrolled {'up' if amount > 0 else 'down'} by {abs(amount)}.")

    async def type_text(self, a: dict) -> str:
        window = await self._recheck("type_text", a)
        text = str(a.get("text", ""))
        if not text:
            raise SafetyError("There is no text to type.")
        if len(text) > MAX_TEXT:
            raise SafetyError(f"That's too much text to type at once (limit {MAX_TEXT} characters).")
        if await asyncio.to_thread(self.backend.focused_is_password):
            raise SafetyError("The focused field is a password field. I never type into those.")
        await asyncio.to_thread(self.backend.type_text, text)
        return await self._after(window, f"Typed {len(text)} characters.")

    async def _keys(self, action: str, a: dict) -> str:
        window = await self._recheck(action, a)
        combo = normalize_hotkey(a.get("keys") or a.get("key") or "")
        if not valid_key_combo(combo):
            raise SafetyError("Use key names like 'enter', 'tab', or 'ctrl+s'.")
        await asyncio.to_thread(self.backend.press, combo)
        return await self._after(window, f"Pressed {combo}.")

    async def press_key(self, a: dict) -> str:
        return await self._keys("press_key", a)

    async def hotkey(self, a: dict) -> str:
        return await self._keys("hotkey", a)

    async def ui_click(self, a: dict) -> str:
        window = await self._recheck("ui_click", a)
        assert window is not None
        el = self._find_cached(a, window)
        if not el.enabled:
            raise SafetyError(f"“{el.name or el.role}” is disabled right now.")
        await asyncio.to_thread(self.backend.click_element, el, window)
        return await self._after(window, f"Clicked “{el.name or el.role}”.")

    async def ui_set_text(self, a: dict) -> str:
        window = await self._recheck("ui_set_text", a)
        assert window is not None
        el = self._find_cached(a, window)
        text = str(a.get("text", ""))
        if len(text) > MAX_TEXT:
            raise SafetyError(f"That's too much text (limit {MAX_TEXT} characters).")
        got = await asyncio.to_thread(self.backend.set_element_text, el, window, text)
        if got and got != text:
            return f"I typed into “{el.name or el.role}”, but it now reads {_clip(got, 60)!r}, not what I intended. It may not have worked."
        return f"Set “{el.name or el.role}” to the requested text" + (" and confirmed it." if got else " (couldn't read it back to confirm).")

    async def write_clipboard(self, a: dict) -> str:
        await self._recheck("write_clipboard", a)
        text = str(a.get("text", ""))[:MAX_TEXT * 5]
        await asyncio.to_thread(self.backend.set_clipboard, text)
        return f"Copied {len(text)} characters to the clipboard."

    async def launch_application(self, a: dict) -> str:
        self.policy.ensure_active(count=False)
        name = str(a.get("name", "")).strip()
        lowered = re.sub(r"\.exe$", "", name.lower()).replace(" ", "_")
        if lowered in APPS:
            return launch_allowed_app(lowered)
        match: AppMatch | None = await asyncio.to_thread(self.backend.find_app, name)
        if match is None:
            raise SafetyError(f"I couldn't find an application called '{name}'.")
        words = set(re.split(r"[\s_\-]+", match.name.lower()))
        if words & _BLOCKED_APP_WORDS:
            raise SafetyError(f"I won't open '{match.name}'.")
        is_terminal = bool(words & _APP_WORDS)
        need = Assessment(2, always_confirm=is_terminal).needs_confirmation(self.policy.effective_mode)
        approved, self._approved = self._approved, None
        if need and approved != ("launch_application", match.name.lower(), None):
            raise SafetyError("That launch wasn't approved, so I did not open it.")
        before = await self._window()
        await asyncio.to_thread(self.backend.launch, match)
        return await self._after(before, f"Asked Windows to open {match.name}.")

    async def close_window(self, a: dict) -> str:
        self.policy.ensure_active(count=False)
        window = await self._target(str(a.get("title", "")) or None)
        decision = self.policy.assess("close_window", a, window)
        if decision.refused or self.policy.window_risk(window)[0] == "blocked":
            raise SafetyError(decision.reason or "I won't touch that window.")
        approved, self._approved = self._approved, None
        if decision.needs_confirmation(self.policy.effective_mode) and approved != ("close_window", window.handle):
            raise SafetyError("That window wasn't the one you approved, so I did not close anything.")
        await asyncio.to_thread(self.backend.close_window, window)
        await asyncio.sleep(0.4)
        still = any(w.handle == window.handle for w in await asyncio.to_thread(self.backend.list_windows))
        return (f"Asked {window.label()} to close, but it is still open (it may be asking to save). "
                if still else f"Closed {window.label()}.")
