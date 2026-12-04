"""User preferences that survive restarts (agent/data/prefs.json)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger("myagent.prefs")

DEFAULTS = {"wake_word": True, "speak_replies": True, "voice_engine": "local"}
VOICE_ENGINES = {"local", "gemini_live"}


def _valid_value(key: str, value) -> bool:
    if key == "voice_engine":
        return isinstance(value, str) and value in VOICE_ENGINES
    return key in DEFAULTS and isinstance(value, type(DEFAULTS[key]))


class Prefs:
    def __init__(self, path: Path):
        self.path = path
        self.values = dict(DEFAULTS)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.values.update({k: v for k, v in saved.items() if _valid_value(k, v)})
        except (OSError, json.JSONDecodeError):
            pass

    def set(self, key: str, value) -> bool:
        if not _valid_value(key, value):
            return False
        self.values[key] = value
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.values, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("could not save prefs: %s", exc)
        return True
