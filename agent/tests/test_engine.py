"""Tests for the engine interface around the existing local pipeline."""

import asyncio

from myagent_agent.engine import EngineEvent, PipelineEngine


class FakeVoice:
    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.speaking_stopped = 0
        self.conversations_ended = 0

    def start_background(self) -> None:
        self.started += 1

    def shutdown(self) -> None:
        self.stopped += 1

    def stop_speaking(self) -> None:
        self.speaking_stopped += 1

    def end_conversation(self) -> None:
        self.conversations_ended += 1


def test_pipeline_engine_delegates_lifecycle_and_text():
    async def go():
        voice = FakeVoice()
        text = []

        async def on_text(value):
            text.append(value)

        engine = PipelineEngine(llm=object(), voice=voice, on_text=on_text)
        await engine.start()
        await engine.send_text("open Chrome")
        await engine.stop()

        assert voice.started == 1
        assert voice.stopped == 1
        assert text == ["open Chrome"]

    asyncio.run(go())


def test_pipeline_engine_interrupt_matches_existing_voice_behavior():
    async def go():
        voice = FakeVoice()

        async def on_text(_value):
            return None

        engine = PipelineEngine(llm=object(), voice=voice, on_text=on_text)
        await engine.interrupt()

        assert voice.speaking_stopped == 1
        assert voice.conversations_ended == 1

    asyncio.run(go())


def test_pipeline_engine_keeps_tool_results_in_brain_and_raw_audio_local():
    async def go():
        voice = FakeVoice()

        async def on_text(_value):
            return None

        engine = PipelineEngine(llm=object(), voice=voice, brain=object(), on_text=on_text)
        await engine.send_audio(b"\x00\x00" * 160)
        await engine.send_tool_result(
            call_id="call-1",
            name="web_search",
            result="searched",
            ok=True,
        )

    asyncio.run(go())


def test_pipeline_engine_receive_publishes_neutral_events():
    async def go():
        voice = FakeVoice()

        async def on_text(_value):
            return None

        engine = PipelineEngine(llm=object(), voice=voice, on_text=on_text)

        async def receive_one():
            async for event in engine.receive():
                return event

        receiver = asyncio.create_task(receive_one())
        engine.publish(EngineEvent(kind="turn_complete"))
        event = await asyncio.wait_for(receiver, 1)

        await engine.close()
        assert event.kind == "turn_complete"

    asyncio.run(go())


def test_pipeline_engine_caps_describe_existing_behavior():
    engine = PipelineEngine(llm=object(), voice=FakeVoice(), on_text=None)

    assert engine.caps["barge_in"] is False
    assert engine.caps["audio_in"] is True
    assert engine.caps["audio_out"] is True
    assert engine.caps["non_blocking_tools"] is False
