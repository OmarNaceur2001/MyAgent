"""User preferences that survive restarts (agent/data/prefs.json)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re

from .gemini_live_support import DEFAULT_MODEL

log = logging.getLogger("myagent.prefs")

DEFAULTS = {
    "wake_word": True,
    "speak_replies": True,
    "voice_engine": "local",
    "gemini_live_model": DEFAULT_MODEL,
    "panic_hotkey": "CommandOrControl+Alt+Shift+X",
    "panic_active": False,
}
VOICE_ENGINES = {"local", "gemini_live"}
PANIC_HOTKEYS = {
    "CommandOrControl+Alt+Shift+X",
    "CommandOrControl+Shift+Escape",
    "CommandOrControl+Alt+Shift+P",
    "CommandOrControl+Alt+Shift+F12",
}
_MODEL_ID = re.compile(r"[A-Za-z0-9._/-]{1,128}")


def _valid_value(key: str, value) -> bool:
    if key == "voice_engine":
        return isinstance(value, str) and value in VOICE_ENGINES
    if key == "gemini_live_model":
        return isinstance(value, str) and _MODEL_ID.fullmatch(value) is not None
    if key == "panic_hotkey":
        return isinstance(value, str) and value in PANIC_HOTKEYS
    return key in DEFAULTS and isinstance(value, type(DEFAULTS[key]))


class Prefs:
    def __init__(self, path: Path):
        self.path = path
        self.values = dict(DEFAULTS)
        self.values["gemini_live_model"] = (
            os.environ.get("MYAGENT_GEMINI_LIVE_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
        )
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError):
            log.warning("could not load preferences; using safe defaults")
            return
        if not isinstance(saved, dict):
            log.warning("preferences must contain an object; using safe defaults")
            return
        self.values.update({k: v for k, v in saved.items() if _valid_value(k, v)})

    def set(self, key: str, value) -> bool:
        if key == "panic_active":
            return False
        if not _valid_value(key, value):
            return False
        next_values = {**self.values, key: value}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(json.dumps(next_values, indent=2), encoding="utf-8")
            temporary.replace(self.path)
        except OSError as exc:
            log.error("could not save preferences: %s", exc)
            return False
        self.values = next_values
        return True

    def set_panic_active(self, active: bool) -> bool:
        if type(active) is not bool:
            return False
        next_values = {**self.values, "panic_active": active}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(json.dumps(next_values, indent=2), encoding="utf-8")
            temporary.replace(self.path)
        except OSError as exc:
            log.error("could not persist panic state: %s", exc)
            if active:
                self.values = next_values
            return False
        self.values = next_values
        return True
