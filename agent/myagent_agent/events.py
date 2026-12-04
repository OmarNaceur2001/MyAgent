"""Event builders: the only place that shapes messages sent to the UI.

Mirrors docs/events.md and app/src/lib/events.ts. If you add an event,
update all three.
"""

from __future__ import annotations

from typing import Any, Literal

AgentState = Literal["idle", "listening", "thinking", "working", "speaking", "waiting_confirmation", "error"]
Tone = Literal["neutral", "happy", "confused", "sad"]


def event(type_: str, **payload: Any) -> dict[str, Any]:
    return {"type": type_, "payload": payload}


def hello(version: str, features: dict[str, bool]) -> dict[str, Any]:
    return event("hello", version=version, features=features)


def status(state: AgentState, detail: str | None = None) -> dict[str, Any]:
    return event("agent.status", state=state, detail=detail)


def message(text: str, tone: Tone = "neutral") -> dict[str, Any]:
    return event("agent.message", text=text, tone=tone)


def error(text: str) -> dict[str, Any]:
    return event("error", message=text)


def engine_status(
    engine: Literal["local", "gemini_live"],
    state: Literal["local", "connecting", "connected", "fallback", "closed"],
    *,
    data_shared: bool,
    audio_streaming: bool = False,
    key_present: bool = False,
    model: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    return event(
        "engine.status",
        engine=engine,
        state=state,
        data_shared=data_shared,
        audio_streaming=audio_streaming,
        key_present=key_present,
        model=model,
        reason=reason,
    )


def live_tool_call(
    call_id: str,
    name: str,
    behavior: str,
) -> dict[str, Any]:
    return event("live.tool_call", call_id=call_id, name=name, behavior=behavior)


def live_tool_result(
    call_id: str,
    name: str,
    *,
    ok: bool,
    summary: str,
) -> dict[str, Any]:
    return event(
        "live.tool_result",
        call_id=call_id,
        name=name,
        ok=ok,
        summary=summary,
    )


def capability_permissions(values: dict[str, bool]) -> dict[str, Any]:
    return event("capability.permissions", permissions=values)


def action_log(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return event("action.log", entries=entries)


def confirmation(
    request_id: str,
    action: str,
    details: str,
    fingerprint: str,
) -> dict[str, Any]:
    return event(
        "agent.confirm",
        request_id=request_id,
        action=action,
        details=details,
        fingerprint=fingerprint,
    )
