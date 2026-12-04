"""Opt-in Gemini 3.8 Live engine; audio devices remain owned by Voice."""

from __future__ import annotations

import asyncio
import inspect
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from . import events
from .engine import EngineEvent
from .events import AgentState
from .gemini_live_support import (
    DEFAULT_MODEL,
    api_key_from_environment,
    error_message,
    make_live_config,
)
from .performance import PerformanceMonitor

Emit = Callable[[dict[str, Any]], Awaitable[None] | None]
AudioOutput = Callable[[bytes], Awaitable[None] | None]
Unavailable = Callable[[str], Awaitable[None] | None]
LifecycleCallback = Callable[[], Awaitable[None] | None]


class GeminiLiveEngine:
    """Gemini Live implementation of the conversation Engine protocol.

    Constructing the engine is inert. A Live session is opened only after
    ``start()`` on an instance explicitly constructed with ``selected=True``
    and only when a Gemini API key is available.
    """

    caps = {
        "audio_in": True,
        "audio_out": True,
        "barge_in": True,
        "native_tools": True,
        "non_blocking_tools": True,
    }

    def __init__(
        self,
        *,
        emit: Emit | None = None,
        on_audio: AudioOutput | None = None,
        selected: bool = False,
        model: str | None = None,
        client_factory: Callable[..., Any] | None = None,
        types_module: Any = None,
        on_unavailable: Unavailable | None = None,
        on_interruption: LifecycleCallback | None = None,
        on_input_complete: LifecycleCallback | None = None,
        on_turn_complete: LifecycleCallback | None = None,
        tool_declarations: list[dict[str, Any]] | None = None,
        system_instruction: str | None = None,
    ) -> None:
        self.emit = emit or (lambda _event: None)
        self.on_audio = on_audio or (lambda _pcm: None)
        self.selected = selected
        self.on_unavailable = on_unavailable
        self.on_interruption = on_interruption
        self.on_input_complete = on_input_complete
        self.on_turn_complete = on_turn_complete
        self.tool_declarations = list(tool_declarations or [])
        self.system_instruction = system_instruction
        self._tool_behaviors = {
            declaration["name"]: declaration.get("behavior", "BLOCKING")
            for declaration in self.tool_declarations
            if declaration.get("name")
        }
        self.model = model or os.environ.get("MYAGENT_GEMINI_LIVE_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
        self.available = False
        self.unavailable_reason: str | None = None

        self._client_factory = client_factory
        self._types = types_module
        self._client: Any = None
        self._session_context: Any = None
        self._session: Any = None
        self._receiver_task: asyncio.Task[None] | None = None
        self._events: asyncio.Queue[EngineEvent | None] = asyncio.Queue()
        self._resumption_handle: str | None = None
        self._output_transcript: list[str] = []
        self._last_status: str | None = None
        self._closed = False
        self._stopping = False
        self._unavailable_notified = False
        self._speech_ended_at: float | None = None
        self._speech_latency_monitor: PerformanceMonitor | None = None

    @property
    def resumption_handle(self) -> str | None:
        """Current resumable handle, held only in memory."""
        return self._resumption_handle

    async def start(self) -> None:
        if self._closed or self.available or not self.selected:
            return

        api_key = api_key_from_environment()
        if not api_key:
            self.unavailable_reason = "no_key"
            await self._report_message(
                "Error: GEMINI_API_KEY is missing from the environment and repository .env."
            )
            return

        await self._close_transport()
        self._stopping = False
        self._unavailable_notified = False
        self.unavailable_reason = None
        try:
            if self._types is None or self._client_factory is None:
                from google import genai
                from google.genai import types

                if self._types is None:
                    self._types = types
                if self._client_factory is None:
                    self._client_factory = genai.Client

            self._client = self._client_factory(
                api_key=api_key,
                http_options={"api_version": "v1beta"},
            )
            config = make_live_config(
                self._types,
                enable_session_resumption=True,
                session_resumption_handle=self._resumption_handle,
                system_instruction=self.system_instruction,
                tools=self._make_tools(),
            )
            self._session_context = self._client.aio.live.connect(
                model=self.model,
                config=config,
            )
            self._session = await self._session_context.__aenter__()
        except ImportError:
            await self._report_message("Error: google-genai is not installed in the agent environment.")
            await self._close_transport()
            return
        except Exception as exc:
            await self._report_failure(exc)
            await self._close_transport()
            return

        self.available = True
        self.unavailable_reason = None
        self._output_transcript.clear()
        await self._set_status("listening")
        self._receiver_task = asyncio.create_task(self._receive_loop())

    async def reconnect(self) -> None:
        """Reconnect using the latest in-memory resumption handle, if present."""
        if self._closed or not self.selected:
            return
        self._stopping = True
        await self._stop_receiver()
        await self._close_transport()
        self._stopping = False
        await self.start()

    async def close(self) -> None:
        """Close the Live session and stop the background receive task."""
        await self.stop()

    async def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stopping = True
        self.available = False
        self._cancel_speech_latency()
        await self._stop_receiver()
        await self._close_transport()
        await self._events.put(None)

    async def send_audio(self, pcm16k_mono: bytes) -> None:
        """Forward one 16 kHz, mono, signed 16-bit PCM chunk to Live."""
        if not pcm16k_mono:
            return
        if not isinstance(pcm16k_mono, bytes) or len(pcm16k_mono) % 2:
            raise ValueError("Gemini Live audio input must be even-length 16-bit PCM bytes.")
        if not self.available or self._session is None:
            raise RuntimeError("Gemini Live engine is unavailable.")

        await self._set_status("listening")
        try:
            await self._session.send_realtime_input(
                audio=self._types.Blob(
                    data=pcm16k_mono,
                    mime_type="audio/pcm;rate=16000",
                )
            )
        except Exception as exc:
            await self._report_failure(exc)

    async def end_audio(self) -> None:
        """Tell Live that the microphone input stream has paused."""
        if not self.available or self._session is None:
            return
        self._cancel_speech_latency()
        self._speech_ended_at = time.perf_counter()
        self._speech_latency_monitor = PerformanceMonitor()
        self._speech_latency_monitor.start()
        try:
            await self._session.send_realtime_input(audio_stream_end=True)
        except Exception as exc:
            self._cancel_speech_latency("failed")
            await self._report_failure(exc)

    async def send_text(self, text: str) -> None:
        if not self.available or self._session is None:
            raise RuntimeError("Gemini Live engine is unavailable.")
        if not text.strip():
            return

        self._cancel_speech_latency("cancelled")
        self._output_transcript.clear()
        await self._set_status("thinking")
        await self._emit(events.event("agent.transcript", text=text, final=True))
        self._publish(EngineEvent(kind="input_transcript", text=text))
        try:
            await self._session.send_realtime_input(text=text)
        except Exception as exc:
            await self._report_failure(exc)

    async def send_tool_result(
        self,
        *,
        call_id: str,
        name: str,
        result: str,
        ok: bool,
        will_continue: bool = False,
    ) -> None:
        if not self.available or self._session is None:
            raise RuntimeError("Gemini Live engine is unavailable.")
        is_ask = result.startswith("Outcome=ask.")
        response = {"output": result} if ok or is_ask else {"error": result}
        try:
            function_response = self._types.FunctionResponse(
                id=call_id,
                name=name,
                response=response,
                will_continue=will_continue,
            )
            await self._session.send_tool_response(
                function_responses=[function_response]
            )
        except Exception as exc:
            await self._report_failure(exc)

    async def interrupt(self) -> None:
        # Live cancels generated output when new realtime audio interrupts it.
        # There is no separate client cancel frame in this 3.8 session surface.
        return None

    async def receive(self) -> AsyncIterator[EngineEvent]:
        while True:
            item = await self._events.get()
            if item is None:
                return
            yield item

    async def _receive_loop(self) -> None:
        try:
            async for message in self._session.receive():
                await self._handle_message(message)
            if not self._stopping and self.available:
                await self._report_failure(ConnectionError("Live session closed."))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not self._stopping:
                await self._report_failure(exc)
        finally:
            if not self._stopping:
                self.available = False
                await self._close_transport()

    async def _handle_message(self, message: Any) -> None:
        self._update_resumption_handle(getattr(message, "session_resumption_update", None))
        tool_call = getattr(message, "tool_call", None)
        for function_call in getattr(tool_call, "function_calls", ()) or ():
            call_id = str(getattr(function_call, "id", "") or "")
            name = str(getattr(function_call, "name", "") or "")
            arguments = getattr(function_call, "args", {})
            valid_arguments = isinstance(arguments, dict)
            if not call_id or not name:
                await self._emit(events.error("Gemini Live returned an invalid tool call."))
                continue
            if not valid_arguments:
                arguments = {}
            behavior = self._tool_behaviors.get(name, "BLOCKING")
            await self._emit(events.live_tool_call(call_id, name, behavior))
            self._publish(
                EngineEvent(
                    kind="tool_call",
                    call_id=call_id,
                    name=name,
                    arguments=arguments,
                    behavior=behavior,
                    ok=valid_arguments,
                )
            )
        content = getattr(message, "server_content", None)
        if content is None:
            return

        interim = getattr(content, "interim_input_transcription", None)
        if interim is not None and getattr(interim, "text", ""):
            await self._emit_transcript(str(interim.text), final=False)

        input_transcription = getattr(content, "input_transcription", None)
        if input_transcription is not None and getattr(input_transcription, "text", ""):
            await self._emit_transcript(str(input_transcription.text), final=True)
            if self.on_input_complete:
                await self._call(self.on_input_complete)
            await self._set_status("thinking")

        model_turn = getattr(content, "model_turn", None)
        for part in getattr(model_turn, "parts", ()) or ():
            inline_data = getattr(part, "inline_data", None)
            data = getattr(inline_data, "data", None) if inline_data is not None else None
            mime_type = str(getattr(inline_data, "mime_type", "") or "").lower()
            if not isinstance(data, bytes) or not mime_type.startswith("audio/pcm"):
                continue
            if data:
                self._record_first_audio_latency()
                await self._set_status("speaking")
                await self._call(self.on_audio, data)
                self._publish(EngineEvent(kind="audio", pcm=data))

        output_transcription = getattr(content, "output_transcription", None)
        output_text = getattr(output_transcription, "text", "") if output_transcription else ""
        if output_text:
            await self._set_status("speaking")
            self._output_transcript.append(str(output_text))

        if getattr(content, "interrupted", False):
            self._output_transcript.clear()
            if self.on_interruption:
                await self._call(self.on_interruption)
            self._publish(EngineEvent(kind="interrupted"))
            await self._set_status("listening")

        if getattr(content, "turn_complete", False):
            transcript = "".join(self._output_transcript).strip()
            self._output_transcript.clear()
            if transcript:
                await self._emit(events.message(transcript))
                self._publish(EngineEvent(kind="output_transcript", text=transcript))
            self._publish(EngineEvent(kind="turn_complete"))
            if self.on_turn_complete:
                await self._call(self.on_turn_complete)
            await self._set_status("listening")

    async def _emit_transcript(self, text: str, *, final: bool) -> None:
        await self._emit(events.event("agent.transcript", text=text, final=final))
        self._publish(
            EngineEvent(
                kind="input_transcript" if final else "interim_input_transcript",
                text=text,
            )
        )
        if not final:
            await self._set_status("listening")

    def _record_first_audio_latency(self) -> None:
        if self._speech_ended_at is None or self._speech_latency_monitor is None:
            return
        duration_ms = (time.perf_counter() - self._speech_ended_at) * 1000
        monitor, self._speech_latency_monitor = self._speech_latency_monitor, None
        self._speech_ended_at = None
        monitor.record_metric("Gemini Live end-of-speech to first audio", duration_ms)
        monitor.finish()

    def _cancel_speech_latency(self, outcome: str = "cancelled") -> None:
        monitor, self._speech_latency_monitor = self._speech_latency_monitor, None
        self._speech_ended_at = None
        if monitor is not None:
            monitor.finish(outcome)

    def _update_resumption_handle(self, update: Any) -> None:
        if update is None:
            return
        resumable = getattr(update, "resumable", None)
        handle = getattr(update, "new_handle", None)
        if resumable is False:
            self._resumption_handle = None
        elif handle:
            self._resumption_handle = str(handle)

    async def _set_status(self, state: AgentState) -> None:
        if self._last_status == state:
            return
        self._last_status = state
        await self._emit(events.status(state))

    async def _report_failure(self, error: BaseException) -> None:
        was_available = self.available
        self.available = False
        self._cancel_speech_latency("failed")
        from .gemini_live_support import classify_live_error

        classification = classify_live_error(error)
        self.unavailable_reason = {
            "key_rejected": "rejected_key",
            "unknown_model": "unknown_model",
            "quota": "quota",
            "network": "network",
            "request": "unavailable",
        }[classification]
        await self._report_message(error_message(error))
        if was_available:
            await self._notify_unavailable()

    async def _report_message(self, message: str) -> None:
        self.available = False
        await self._emit(events.error(message))
        self._publish(EngineEvent(kind="error", text=message, ok=False))
        await self._set_status("error")

    async def _notify_unavailable(self) -> None:
        if self._unavailable_notified or self.on_unavailable is None:
            return
        self._unavailable_notified = True
        await self._call(self.on_unavailable, self.unavailable_reason or "unavailable")

    async def _emit(self, event: dict[str, Any]) -> None:
        await self._call(self.emit, event)

    @staticmethod
    async def _call(callback: Callable[..., Any], *args: Any) -> None:
        result = callback(*args)
        if inspect.isawaitable(result):
            await result

    def _publish(self, item: EngineEvent) -> None:
        self._events.put_nowait(item)

    def _make_tools(self) -> list[Any]:
        if not self.tool_declarations:
            return []
        declarations = []
        for declaration in self.tool_declarations:
            behavior_name = declaration.get("behavior", "BLOCKING")
            behavior = getattr(self._types.Behavior, behavior_name, None)
            if behavior is None:
                behavior = self._types.Behavior.BLOCKING
            declarations.append(
                self._types.FunctionDeclaration(
                    name=declaration["name"],
                    description=declaration["description"],
                    parameters_json_schema=declaration["parameters"],
                    behavior=behavior,
                )
            )
        return [self._types.Tool(function_declarations=declarations)]

    async def _stop_receiver(self) -> None:
        task = self._receiver_task
        self._receiver_task = None
        if task is None or task is asyncio.current_task() or task.done():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _close_transport(self) -> None:
        context = self._session_context
        client = self._client
        self._session_context = None
        self._session = None
        self._client = None
        self.available = False
        if context is not None:
            try:
                await context.__aexit__(None, None, None)
            except Exception as exc:
                await self._report_failure(exc)
        if client is not None:
            try:
                result = client.close()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                await self._report_failure(exc)
