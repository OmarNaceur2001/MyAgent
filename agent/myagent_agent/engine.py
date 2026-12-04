"""Conversation engine interface.

The local Whisper/Ollama/Piper pipeline and optional Live engines share this
small interface.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import AsyncIterator, Awaitable, Callable, Protocol


@dataclass
class EngineEvent:
    """Neutral event produced by a conversation engine."""

    kind: str
    text: str = ""
    pcm: bytes = field(default_factory=bytes)
    call_id: str = ""
    name: str = ""
    arguments: dict = field(default_factory=dict)
    behavior: str = ""
    ok: bool = True


class Engine(Protocol):
    caps: dict

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def send_audio(self, pcm16k_mono: bytes) -> None: ...

    async def send_text(self, text: str) -> None: ...

    async def send_tool_result(
        self,
        *,
        call_id: str,
        name: str,
        result: str,
        ok: bool,
        will_continue: bool = False,
    ) -> None: ...

    async def interrupt(self) -> None: ...

    def receive(self) -> AsyncIterator[EngineEvent]: ...


class PipelineEngine:
    """Wrap the existing Whisper/Ollama/Piper pipeline."""

    caps = {
        "audio_in": True,
        "audio_out": True,
        "barge_in": False,
        "native_tools": True,
        "non_blocking_tools": False,
    }

    def __init__(
        self,
        *,
        llm,
        voice,
        on_text: Callable[[str], Awaitable[None]],
        brain=None,
    ) -> None:
        self.llm = llm
        self.voice = voice
        self.brain = brain
        self._on_text = on_text
        self._queue: asyncio.Queue[EngineEvent | None] = asyncio.Queue()
        self._closed = False

    async def start(self) -> None:
        if hasattr(self.voice, "start_background"):
            self.voice.start_background()

    async def stop(self) -> None:
        if hasattr(self.voice, "shutdown"):
            self.voice.shutdown()
        await self.close()

    async def send_audio(self, pcm16k_mono: bytes) -> None:
        # Pipeline mode owns microphone capture in Voice. Raw input forwarding is
        # reserved for a future streaming engine; it is not used in this phase.
        return None

    async def send_text(self, text: str) -> None:
        await self._on_text(text)

    async def send_tool_result(
        self,
        *,
        call_id: str,
        name: str,
        result: str,
        ok: bool,
        will_continue: bool = False,
    ) -> None:
        # Ollama tool-call results remain owned by Brain in pipeline mode.
        return None

    async def interrupt(self) -> None:
        if hasattr(self.voice, "stop_speaking"):
            self.voice.stop_speaking()
        if hasattr(self.voice, "end_conversation"):
            self.voice.end_conversation()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._queue.put(None)

    def publish(self, event: EngineEvent) -> None:
        """Queue an engine-neutral event for tests and future adapters."""
        if not self._closed:
            self._queue.put_nowait(event)

    async def receive(self) -> AsyncIterator[EngineEvent]:
        while True:
            event = await self._queue.get()
            if event is None:
                return
            yield event
