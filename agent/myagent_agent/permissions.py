"""Persisted, default-off grants for assistant-issued capabilities."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .safety import SafetyError

log = logging.getLogger("myagent.permissions")
CAPABILITIES = {
    "web_access": ("T0", "Search the web and open websites"),
    "media": ("T1", "Open YouTube media"),
    "games": ("T1", "Open MyAgent games"),
    "timers": ("T1", "Start and manage timers"),
    "desktop_apps": ("T1", "Open allowlisted desktop apps"),
    "local_files_read": ("T0", "Read files within explicitly granted folders"),
    "local_files_write": ("T2", "Create, replace, and delete files in granted folders"),
    "computer_observe": ("T0", "Inspect computer windows and status"),
    "computer_reversible": ("T1", "Perform reversible computer actions"),
    "computer_confirmed": ("T2", "Perform actions requiring a separate confirmation"),
    "screen_capture": ("T0", "Capture a screen image"),
    "window_text": ("T0", "Read text from computer windows"),
    "camera": ("T0", "Capture a camera frame"),
    "clipboard_read": ("T2", "Read clipboard contents"),
    "gemini_text": ("T2", "Send typed conversation text to Google Gemini Live"),
    "gemini_audio": ("T2", "Send microphone audio to Google Gemini Live"),
}
DEFAULT_PERMISSIONS = {name: False for name in CAPABILITIES}

_TOOL_CAPABILITY = {
    "web_search": "web_access",
    "open_website": "web_access",
    "play_youtube": "media",
    "start_game": "games",
    "start_timer": "timers",
    "start_pomodoro": "timers",
    "timer.pause": "timers",
    "timer.resume": "timers",
    "timer.stop": "timers",
    "timer.skip": "timers",
    "open_app": "desktop_apps",
    "list_folder": "local_files_read",
    "read_file": "local_files_read",
    "write_file": "local_files_write",
    "delete_file": "local_files_write",
}
_COMPUTER_OBSERVE = {
    "computer_status", "list_windows", "wait",
}
_TOOL_CAPABILITY.update({
    "inspect_window": "window_text",
    "screenshot": "screen_capture",
    "read_clipboard": "clipboard_read",
})
_COMPUTER_CONFIRMED = {
    "close_window", "click", "ui_click", "ui_set_text", "move_mouse", "drag",
    "scroll", "type_text", "press_key", "hotkey", "write_clipboard",
}


class CapabilityPermissions:
    """Stores explicit capability grants; unrecognized capabilities are denied."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.values = dict(DEFAULT_PERMISSIONS)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError):
            log.warning("could not load capability permissions; all capabilities remain disabled")
            return
        if isinstance(saved, dict):
            self.values.update({
                key: value
                for key, value in saved.items()
                if key in CAPABILITIES and type(value) is bool
            })

    def set(self, name: str, enabled: object) -> bool:
        if name not in CAPABILITIES or type(enabled) is not bool:
            return False
        next_values = {**self.values, name: enabled}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(json.dumps(next_values, indent=2), encoding="utf-8")
            temporary.replace(self.path)
        except OSError as exc:
            log.error("could not save capability permissions: %s", exc)
            raise SafetyError("Could not save that permission change.") from exc
        self.values = next_values
        return True

    def allows(self, capability: str) -> bool:
        return self.values.get(capability, False) is True

    def capability_for_tool(self, name: str, *, computer: bool = False) -> str:
        if name in _TOOL_CAPABILITY:
            return _TOOL_CAPABILITY[name]
        if computer:
            if name in _COMPUTER_OBSERVE:
                return "computer_observe"
            if name in _COMPUTER_CONFIRMED:
                return "computer_confirmed"
            return "computer_reversible"
        return "unmapped"

    def prompt_section(
        self,
        *,
        max_tool_calls_per_turn: int = 8,
        max_repeats: int = 2,
        max_actions_per_minute: int = 30,
    ) -> str:
        rows = [
            f"- {name} ({tier}): {'enabled' if self.allows(name) else 'disabled'} — {description}"
            for name, (tier, description) in CAPABILITIES.items()
        ]
        return (
            "Capability permissions (disabled capabilities must not be used):\n"
            + "\n".join(rows)
            + f"\nLimits: at most {max_tool_calls_per_turn} tool calls per turn; "
            + f"no more than {max_repeats} identical actions or {max_actions_per_minute} actions per minute. "
            + "No shell or code execution; no T3 capability exists. "
            "Folder grants and computer-control mode are separate required gates."
        )

    def public_state(self) -> dict[str, bool]:
        return dict(self.values)

    def require(self, capability: str) -> None:
        if not self.allows(capability):
            raise SafetyError(f"The {capability.replace('_', ' ')} permission is off.")
