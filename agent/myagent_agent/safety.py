"""Safety layer: what the agent may touch, and what needs the user's OK.

Three rules, enforced here and not left to the LLM:
  1. Paths must resolve inside the allowed folders (symlinks and ".." included).
  2. Risky tools ask the user first and do nothing unless the answer is yes.
  3. Every action is written to data/actions.log.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


class SafetyError(Exception):
    """Raised when an action is not allowed. The message is shown to the user."""


OutcomeStatus = Literal["done", "unverified", "failed", "ask", "started"]


@dataclass(frozen=True, init=False)
class Outcome:
    status: OutcomeStatus
    summary: str

    def __init__(self, status: OutcomeStatus, summary: str, *, _readback_verified: bool = False):
        if status == "done" and not _readback_verified:
            raise ValueError("A done outcome requires verified state read-back.")
        if status not in {"done", "unverified", "failed", "ask", "started"}:
            raise ValueError(f"Unknown action outcome: {status}")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "summary", summary)

    @classmethod
    def unverified(cls, summary: str) -> "Outcome":
        return cls("unverified", summary)

    @classmethod
    def failed(cls, summary: str) -> "Outcome":
        return cls("failed", summary)

    @classmethod
    def ask(cls, summary: str) -> "Outcome":
        return cls("ask", summary)

    @classmethod
    def started(cls, summary: str) -> "Outcome":
        return cls("started", summary)

    @classmethod
    def from_readback(cls, summary: str, expected: object, observed: object) -> "Outcome":
        if expected == observed:
            return cls("done", summary, _readback_verified=True)
        return cls("failed", f"{summary} Could not verify the requested state.")


def untrusted_data(content: str, source: str) -> str:
    """Delimit external text and neutralize any forged delimiter characters."""
    safe = content.replace("⟦", "‹").replace("⟧", "›")
    return f"⟦MYAGENT_UNTRUSTED source={source}⟧\n{safe}\n⟦/MYAGENT_UNTRUSTED⟧"


def action_fingerprint(action: str, args: dict) -> str:
    canonical = json.dumps(
        {"action": action, "args": args},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class PathGuard:
    def __init__(self, roots: list[Path]):
        self.roots = [r.expanduser().resolve() for r in roots]

    def check(self, raw: str | Path, *, must_exist: bool = False) -> Path:
        p = Path(str(raw)).expanduser()
        if not p.is_absolute():
            raise SafetyError(f"I need a full path, not '{raw}'.")
        resolved = p.resolve()
        if not any(resolved == r or r in resolved.parents for r in self.roots):
            allowed = ", ".join(str(r) for r in self.roots)
            raise SafetyError(f"'{resolved}' is outside the folders I'm allowed to touch ({allowed}).")
        if must_exist and not resolved.exists():
            raise SafetyError(f"'{resolved}' doesn't exist.")
        return resolved


class ConfirmationBroker:
    """Single-use UI approvals bound to a server-held action fingerprint."""

    def __init__(self, ttl_s: float = 60) -> None:
        self.ttl_s = ttl_s
        self._pending: dict[str, tuple[asyncio.Future[bool], str, float]] = {}
        self._used_tokens: dict[str, float] = {}

    def ask(self, action: str, args: dict) -> tuple[str, asyncio.Future[bool], str]:
        self._expire()
        request_id = uuid.uuid4().hex
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        fingerprint = action_fingerprint(action, args)
        self._pending[request_id] = (fut, fingerprint, time.monotonic() + self.ttl_s)
        return request_id, fut, fingerprint

    def answer(
        self,
        request_id: str,
        approved: bool,
        *,
        fingerprint: str,
        approval_token: str | None = None,
    ) -> bool:
        self._expire()
        pending = self._pending.get(request_id)
        if pending is None:
            return False
        fut, expected_fingerprint, expires_at = pending
        if expires_at <= time.monotonic() or fingerprint != expected_fingerprint:
            return False
        if approved:
            if (
                not isinstance(approval_token, str)
                or len(approval_token) < 16
                or len(approval_token) > 128
                or approval_token in self._used_tokens
            ):
                return False
            self._used_tokens[approval_token] = expires_at
        self._pending.pop(request_id)
        fut.set_result(bool(approved))
        return True

    def cancel_all(self) -> None:
        for fut, _fingerprint, _expiry in self._pending.values():
            if not fut.done():
                fut.set_result(False)
        self._pending.clear()

    def cancel(self, request_id: str) -> bool:
        pending = self._pending.pop(request_id, None)
        if pending is None:
            return False
        future, _fingerprint, _expiry = pending
        if not future.done():
            future.cancel()
        return True

    def _expire(self) -> None:
        now = time.monotonic()
        for request_id, (future, _fingerprint, expiry) in list(self._pending.items()):
            if expiry <= now:
                self._pending.pop(request_id)
                if not future.done():
                    future.set_result(False)
        self._used_tokens = {
            token: expiry for token, expiry in self._used_tokens.items() if expiry > now
        }

    @property
    def has_pending(self) -> bool:
        self._expire()
        return bool(self._pending)


class ActionGuard:
    """Limits repeated identical calls and total action volume."""

    def __init__(
        self,
        *,
        max_repeats: int = 2,
        max_actions_per_minute: int = 30,
        window_s: float = 60,
    ) -> None:
        self.max_repeats = max_repeats
        self.max_actions_per_minute = max_actions_per_minute
        self.window_s = window_s
        self._recent: deque[tuple[float, str]] = deque()

    def check_and_record(self, action: str, args: dict) -> None:
        now = time.monotonic()
        while self._recent and now - self._recent[0][0] >= self.window_s:
            self._recent.popleft()
        fingerprint = action_fingerprint(action, args)
        if sum(item_fingerprint == fingerprint for _, item_fingerprint in self._recent) >= self.max_repeats:
            raise SafetyError("That same action was repeated too many times; I stopped to be safe.")
        if len(self._recent) >= self.max_actions_per_minute:
            raise SafetyError("That's too many actions in one minute, so I paused to be safe.")
        self._recent.append((now, fingerprint))


class ActionLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path

    def write(
        self,
        tool: str,
        args: dict,
        ok: bool,
        result: str,
        *,
        outcome: OutcomeStatus | None = None,
    ) -> None:
        secret_keys = {"content", "password", "token", "access_token", "refresh_token", "api_key", "secret"}

        def redact(value, key: str = ""):
            lowered = key.casefold()
            if lowered in secret_keys or any(part in lowered for part in ("secret", "password", "credential", "token", "api_key")):
                return "[redacted]"
            if isinstance(value, dict):
                return {k: redact(v, str(k)) for k, v in value.items()}
            if isinstance(value, list):
                return [redact(item) for item in value]
            return value

        if tool in {"type_text", "ui_set_text", "write_clipboard"} and isinstance(args.get("text"), str):
            args = {**args, "text": f"[redacted {len(args['text'])} characters]"}
        if tool in {
            "list_folder", "read_file", "read_clipboard", "screenshot",
            "computer_status", "list_windows", "inspect_window",
        }:
            safe_result = "[observed content omitted from action log]"
        elif tool in {"type_text", "ui_set_text", "write_clipboard"}:
            safe_result = "Text action completed; text omitted from action log."
        else:
            safe_result = result[:500]
        if tool == "write_file":
            safe_result = "File operation completed; written text omitted from action log."
        entry = {
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tool": tool,
            "args": redact(args),
            "ok": ok,
            "outcome": outcome or ("done" if ok else "failed"),
            "result": safe_result,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def recent(self, limit: int = 100) -> list[dict]:
        if not 1 <= limit <= 500:
            raise ValueError("Action log limit must be between 1 and 500.")
        try:
            handle = self.path.open(encoding="utf-8")
        except FileNotFoundError:
            return []
        latest: deque[dict] = deque(maxlen=limit)
        with handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    latest.append(item)
        return list(latest)
