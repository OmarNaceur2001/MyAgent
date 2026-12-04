"""Permission-filtered Gemini Live declarations and tool dispatch."""

from __future__ import annotations

import asyncio
import logging
import math
import uuid
from dataclasses import dataclass
from typing import Any

from . import events
from .brain import Brain
from .engine import Engine
from .performance import PerformanceMonitor
from .safety import SafetyError
from .tools import Toolbox

log = logging.getLogger("myagent.live_tools")

_LIVE_SAFE_TOOLS = frozenset(
    {
        "play_youtube",
        "web_search",
        "open_website",
        "start_game",
        "start_timer",
        "start_pomodoro",
        "open_app",
        "write_file",
        "delete_file",
    }
)
_NON_BLOCKING_TOOLS = _LIVE_SAFE_TOOLS


def build_live_tool_declarations(toolbox: Toolbox, permissions: Any) -> list[dict[str, Any]]:
    """Return only enabled core tools supported by this Live bridge."""
    declarations = []
    for schema in toolbox.schemas(permissions):
        function = schema.get("function", {})
        name = function.get("name")
        if name not in _LIVE_SAFE_TOOLS:
            continue
        tool = toolbox.tools.get(name)
        if tool is None:
            continue
        if name in {"write_file", "delete_file"}:
            resources = getattr(toolbox, "resources", None)
            grants = resources.list() if resources is not None else []
            if not any(grant.get("write") is True for grant in grants):
                continue
        behavior = (
            "NON_BLOCKING"
            if name in _NON_BLOCKING_TOOLS or tool.risk == "confirm"
            else "BLOCKING"
        )
        declarations.append(
            {
                "name": name,
                "description": tool.description,
                "parameters": tool.parameters,
                "behavior": behavior,
            }
        )
    return declarations


def _validate_arguments(tool, arguments: dict[str, Any]) -> str | None:
    schema = tool.parameters
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    missing = [key for key in required if key not in arguments]
    if missing:
        return "Missing required arguments: " + ", ".join(missing)
    for key, value in arguments.items():
        argument_schema = properties.get(key)
        if argument_schema is None:
            return f"Unknown argument: {key}"
        expected = argument_schema.get("type")
        valid = {
            "string": lambda item: isinstance(item, str),
            "boolean": lambda item: type(item) is bool,
            "integer": lambda item: type(item) is int,
            "number": lambda item: (
                type(item) is int
                or (type(item) is float and math.isfinite(item))
            ),
            "object": lambda item: isinstance(item, dict),
            "array": lambda item: isinstance(item, list),
            "null": lambda item: item is None,
        }.get(expected, lambda _item: True)
        if not valid(value):
            return f"Argument {key} must be {expected}."
        choices = argument_schema.get("enum")
        if choices is not None and value not in choices:
            return f"Argument {key} is not an allowed option."
    return None


def _outcome_result(result: str, ok: bool) -> str:
    if ok or result.startswith("Outcome="):
        return result
    detail = result.removeprefix("Error: ").strip()
    return f"Outcome=failed. {detail}"


@dataclass
class _DeferredConfirmation:
    request_id: str
    future: asyncio.Future[bool]
    fingerprint: str
    call_id: str
    name: str
    arguments: dict[str, Any]
    task_id: str
    step_id: str
    performance: PerformanceMonitor


class LiveToolDispatcher:
    """Runs Live calls through Brain's permission, guard, and outcome checks."""

    def __init__(
        self,
        *,
        engine: Engine,
        brain: Brain,
        emit,
        tool_names: set[str],
    ) -> None:
        self.engine = engine
        self.brain = brain
        self.emit = emit
        self.tool_names = set(tool_names)
        self._consumer: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._dispatch_lock = asyncio.Lock()
        self._pending_confirmation: _DeferredConfirmation | None = None
        self._calls_in_turn = 0

    def start(self) -> None:
        if self._consumer is None:
            self._consumer = asyncio.create_task(self._receive())

    async def stop(self) -> None:
        consumer, self._consumer = self._consumer, None
        if consumer is not None and consumer is not asyncio.current_task():
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
        await self.cancel_pending()

    async def cancel_pending(self) -> None:
        pending, self._pending_confirmation = self._pending_confirmation, None
        if pending is not None:
            self.brain.broker.cancel(pending.request_id)
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if pending is not None:
            await self.emit(
                events.event("agent.confirm_closed", request_id=pending.request_id)
            )

    async def _receive(self) -> None:
        async for item in self.engine.receive():
            if item.kind == "tool_call":
                self._calls_in_turn += 1
                over_limit = self._calls_in_turn > self.brain.max_tool_calls_per_turn
                self._spawn(self._dispatch(item, over_limit=over_limit))
            elif item.kind == "turn_complete":
                self._calls_in_turn = 0
            elif item.kind == "interrupted":
                await self.cancel_pending()

    def _spawn(self, coroutine) -> asyncio.Task[None]:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _dispatch(self, call, *, over_limit: bool | None = None) -> None:
        call_id = call.call_id
        name = call.name
        arguments = call.arguments
        if not call_id:
            await self.emit(events.error("Gemini Live returned a tool call without an ID."))
            return
        if name not in self.tool_names:
            await self._reject(
                call_id,
                name,
                "Outcome=failed. This tool is not enabled for Gemini Live.",
            )
            return
        if not isinstance(arguments, dict):
            await self._reject(
                call_id,
                name,
                "Outcome=failed. Tool arguments must be an object.",
            )
            return
        if not call.ok:
            await self._reject(
                call_id,
                name,
                "Outcome=failed. Tool arguments must be an object.",
            )
            return

        if over_limit is None:
            self._calls_in_turn += 1
            over_limit = self._calls_in_turn > self.brain.max_tool_calls_per_turn
        if over_limit:
            await self._reject(
                call_id,
                name,
                "Outcome=failed. The per-turn tool-call limit was reached.",
            )
            return

        tool = self.brain.tools.tools.get(name)
        if tool is None:
            await self._reject(
                call_id,
                name,
                "Outcome=failed. The requested tool is unavailable.",
            )
            return
        invalid_arguments = _validate_arguments(tool, arguments)
        if invalid_arguments:
            await self._reject(
                call_id,
                name,
                f"Outcome=failed. {invalid_arguments}",
            )
            return
        if tool.risk == "confirm" and self._pending_confirmation is not None:
            await self._reject(
                call_id,
                name,
                "Outcome=failed. Another confirmation is pending; wait for its result.",
            )
            return

        async with self._dispatch_lock:
            if tool.risk == "confirm" and self._pending_confirmation is not None:
                await self._reject(
                    call_id,
                    name,
                    "Outcome=failed. Another confirmation is pending; wait for its result.",
                )
                return
            task_id = f"live-{uuid.uuid4().hex}"
            step_id = "1"
            performance = PerformanceMonitor(task_id)
            performance.start()
            deferred: _DeferredConfirmation | None = None
            result_known = False

            async def defer(request_id, future, fingerprint) -> None:
                nonlocal deferred
                deferred = _DeferredConfirmation(
                    request_id=request_id,
                    future=future,
                    fingerprint=fingerprint,
                    call_id=call_id,
                    name=name,
                    arguments=arguments,
                    task_id=task_id,
                    step_id=step_id,
                    performance=performance,
                )
                self._pending_confirmation = deferred

            try:
                await self.emit(
                    events.event(
                        "agent.plan",
                        task_id=task_id,
                        goal=f"Gemini requested {name}",
                        steps=[],
                    )
                )
                result, ok = await self.brain._execute(
                    task_id,
                    step_id,
                    name,
                    arguments,
                    performance,
                    defer_confirmation=defer,
                )
                result = _outcome_result(result, ok)
                result_known = True
                await self._send_result(
                    call_id,
                    name,
                    result,
                    ok or deferred is not None,
                    will_continue=deferred is not None,
                )
                await self.emit(
                    events.live_tool_result(
                        call_id,
                        name,
                        ok=ok,
                        summary=result,
                    )
                )
                if deferred is not None:
                    self._spawn(self._finish_confirmation(deferred))
                else:
                    performance.finish("completed" if ok else "failed")
                    await self.emit(
                        events.event(
                            "agent.done",
                            task_id=task_id,
                            ok=ok,
                            summary=result,
                        )
                    )
            except asyncio.CancelledError:
                performance.finish("cancelled")
                if deferred is not None:
                    self.brain.log.write(
                        name,
                        arguments,
                        False,
                        "Approval request cancelled by interruption.",
                        outcome="ask",
                    )
                    await self.emit(events.action_log(self.brain.log.recent()))
                elif not result_known:
                    self.brain.log.write(
                        name,
                        arguments,
                        False,
                        "Cancelled by interruption; completion was not verified.",
                        outcome="failed",
                    )
                    await self.emit(events.action_log(self.brain.log.recent()))
                raise
            except (SafetyError, OSError, TypeError, ValueError) as exc:
                performance.finish("failed")
                result = f"Outcome=failed. {exc}"
                await self._send_result(call_id, name, result, False)
                await self.emit(events.live_tool_result(call_id, name, ok=False, summary=result))
            except Exception as exc:
                performance.finish("failed")
                log.exception("Live tool dispatch failed (%s)", type(exc).__name__)
                result = f"Outcome=failed. The {name} action failed."
                self.brain.log.write(
                    name,
                    arguments,
                    False,
                    f"Tool failed ({type(exc).__name__}).",
                    outcome="failed",
                )
                await self.emit(events.action_log(self.brain.log.recent()))
                await self._send_result(call_id, name, result, False)
                await self.emit(events.live_tool_result(call_id, name, ok=False, summary=result))

    async def _finish_confirmation(self, pending: _DeferredConfirmation) -> None:
        outcome = "failed"
        approved = False
        result_known = False
        try:
            try:
                approved = await asyncio.wait_for(
                    asyncio.shield(pending.future),
                    timeout=self.brain.confirm_timeout_s,
                )
            except asyncio.TimeoutError:
                self.brain.broker.answer(
                    pending.request_id,
                    False,
                    fingerprint=pending.fingerprint,
                )
                approved = False

            if approved:
                result, ok = await self.brain._execute(
                    pending.task_id,
                    pending.step_id,
                    pending.name,
                    pending.arguments,
                    pending.performance,
                    confirmed=True,
                    skip_guard=True,
                    skip_precheck=True,
                )
                result = _outcome_result(result, ok)
                result_known = True
                outcome = "completed" if ok else "failed"
            else:
                result = (
                    "Outcome=ask. The user declined or approval expired; "
                    "the action was not performed."
                )
                ok = False
                outcome = "ask"
                self.brain.log.write(
                    pending.name,
                    pending.arguments,
                    False,
                    "declined by user or approval expired",
                    outcome="ask",
                )
                await self.emit(events.action_log(self.brain.log.recent()))

            await self.emit(
                events.event(
                    "agent.done",
                    task_id=pending.task_id,
                    ok=ok,
                    summary=result,
                )
            )
            await self._send_result(
                pending.call_id,
                pending.name,
                result,
                ok,
                will_continue=False,
            )
            await self.emit(
                events.live_tool_result(
                    pending.call_id,
                    pending.name,
                    ok=ok,
                    summary=result,
                )
            )
        except asyncio.CancelledError:
            outcome = "failed" if approved else "ask"
            if not result_known:
                self.brain.log.write(
                    pending.name,
                    pending.arguments,
                    False,
                    "Confirmation or action cancelled before a verified result.",
                    outcome=outcome,
                )
                await self.emit(events.action_log(self.brain.log.recent()))
            raise
        except Exception as exc:
            log.exception("Deferred Live confirmation failed (%s)", type(exc).__name__)
            result = "Outcome=failed. The confirmed action could not be completed."
            self.brain.log.write(
                pending.name,
                pending.arguments,
                False,
                f"Confirmed action failed ({type(exc).__name__}).",
                outcome="failed",
            )
            await self.emit(events.action_log(self.brain.log.recent()))
            await self._send_result(
                pending.call_id,
                pending.name,
                result,
                False,
                will_continue=False,
            )
            await self.emit(
                events.live_tool_result(
                    pending.call_id,
                    pending.name,
                    ok=False,
                    summary=result,
                )
            )
        finally:
            if self._pending_confirmation is pending:
                self._pending_confirmation = None
                await self.emit(
                    events.event("agent.confirm_closed", request_id=pending.request_id)
                )
            pending.performance.finish(outcome)

    async def _send_result(
        self,
        call_id: str,
        name: str,
        result: str,
        ok: bool,
        *,
        will_continue: bool = False,
    ) -> None:
        try:
            await self.engine.send_tool_result(
                call_id=call_id,
                name=name,
                result=result,
                ok=ok,
                will_continue=will_continue,
            )
        except RuntimeError:
            await self.emit(
                events.error("Gemini Live closed before the tool result could be sent.")
            )

    async def _reject(self, call_id: str, name: str, result: str) -> None:
        await self._send_result(call_id, name, result, False)
        await self.emit(
            events.live_tool_result(
                call_id,
                name,
                ok=False,
                summary=result,
            )
        )
