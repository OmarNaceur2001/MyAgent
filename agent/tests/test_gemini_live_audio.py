from __future__ import annotations

import asyncio
import sys
import types

import numpy as np

from myagent_agent.voice import Ears, Level, LiveSpeaker, Voice


class FakeStreamingEars:
    def __init__(self):
        self.recording = False
        self.level = Level()
        self.callback = None
        self.starts = 0
        self.stops = 0

    def start(self, on_pcm=None):
        self.callback = on_pcm
        self.recording = True
        self.level = Level()
        self.starts += 1

    def stop(self):
        self.recording = False
        self.stops += 1
        return None


class FakeLiveEngine:
    def __init__(self):
        self.available = True
        self.sent_audio = []
        self.audio_ended = 0

    async def send_audio(self, pcm):
        self.sent_audio.append(pcm)

    async def end_audio(self):
        self.audio_ended += 1

    async def send_text(self, _text):
        return None


def make_voice(monkeypatch):
    monkeypatch.setattr(Ears, "device_available", staticmethod(lambda: False))
    sent = []

    async def emit(event):
        sent.append(event)

    async def on_text(_text):
        raise AssertionError("Gemini voice input must not use the local transcription path")

    voice = Voice(emit, on_text)
    voice.ears = FakeStreamingEars()
    voice.live_audio_allowed = True
    return voice, sent


def test_ears_streaming_converts_to_16khz_mono_pcm_without_recording(monkeypatch):
    class FakeStream:
        def __init__(self, **kwargs):
            self.callback = kwargs["callback"]

        def start(self):
            return None

        def stop(self):
            return None

        def close(self):
            return None

    fake_sd = types.SimpleNamespace(
        default=types.SimpleNamespace(device=(0, -1)),
        query_devices=lambda: [{"name": "fake mic", "max_input_channels": 1, "default_samplerate": 16000}],
        check_input_settings=lambda **_kwargs: None,
        InputStream=lambda **kwargs: FakeStream(**kwargs),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    ears = Ears()
    chunks = []

    ears.start(chunks.append)
    ears._stream.callback(np.array([[-1.0], [0.0], [1.0]], dtype=np.float32), 3, None, None)

    assert chunks == [b"\x01\x80\x00\x00\xff\x7f"]
    assert ears.stop() is None


def test_live_voice_sends_pcm_only_while_explicitly_listening(monkeypatch):
    async def go():
        voice, _sent = make_voice(monkeypatch)
        engine = FakeLiveEngine()
        audio_states = []

        async def on_audio_state(active):
            audio_states.append(active)

        voice.set_live_engine(engine, on_audio_state)
        assert await voice.start_listening() is None
        voice.ears.callback(b"\x01\x00" * 4)
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert engine.sent_audio == [b"\x01\x00" * 4]
        assert voice._live_streaming is True
        await voice.stop_listening()

        assert voice.ears.stops == 1
        assert engine.audio_ended == 1
        assert voice._live_streaming is False
        assert audio_states == [True, False]

    asyncio.run(go())


def test_live_voice_does_not_stream_when_muted_or_engine_is_unavailable(monkeypatch):
    async def go():
        voice, _sent = make_voice(monkeypatch)
        engine = FakeLiveEngine()
        voice.set_live_engine(engine)

        voice.speak_replies = False
        assert "muted" in await voice.start_listening()
        assert voice.ears.starts == 0

        voice.speak_replies = True
        engine.available = False
        assert "not connected" in await voice.start_listening()
        assert voice.ears.starts == 0
        assert engine.sent_audio == []

    asyncio.run(go())


def test_local_voice_mode_does_not_forward_pcm_to_live_engine(monkeypatch):
    async def go():
        voice, _sent = make_voice(monkeypatch)
        engine = FakeLiveEngine()

        assert await voice.start_listening() is None
        assert voice._live_streaming is False
        await voice.stop_listening()

        assert engine.sent_audio == []
        assert engine.audio_ended == 0

    asyncio.run(go())


def test_unavailable_live_engine_discards_pending_audio_and_stops_capture(monkeypatch):
    async def go():
        voice, _sent = make_voice(monkeypatch)
        engine = FakeLiveEngine()
        voice.set_live_engine(engine)
        assert await voice.start_listening() is None
        voice.ears.callback(b"\x01\x00" * 4)
        engine.available = False

        await voice.stop_live_listening()

        assert voice.ears.recording is False
        assert voice._live_streaming is False
        assert engine.sent_audio == []
        assert engine.audio_ended == 0

    asyncio.run(go())


def test_send_failure_can_stop_capture_from_inside_audio_worker(monkeypatch):
    async def go():
        voice, _sent = make_voice(monkeypatch)
        stopped = asyncio.Event()

        class FailingEngine(FakeLiveEngine):
            async def send_audio(self, _pcm):
                self.available = False
                await voice.stop_live_listening()
                stopped.set()

        engine = FailingEngine()
        voice.set_live_engine(engine)
        assert await voice.start_listening() is None
        voice.ears.callback(b"\x01\x00" * 4)

        await asyncio.wait_for(stopped.wait(), timeout=1)
        await asyncio.sleep(0)
        assert voice.ears.recording is False
        assert voice._live_streaming is False
        assert engine.audio_ended == 0

    asyncio.run(go())


def test_live_speaker_uses_24khz_output_and_flushes_on_interruption(monkeypatch):
    streams = []

    class FakeOutputStream:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.aborted = False
            self.closed = False
            streams.append(self)

        def start(self):
            return None

        def abort(self):
            self.aborted = True

        def close(self):
            self.closed = True

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        types.SimpleNamespace(
            OutputStream=FakeOutputStream,
            default=types.SimpleNamespace(device=(-1, -1)),
            query_devices=lambda: [],
        ),
    )
    speaker = LiveSpeaker()
    speaker.enqueue(b"\x01\x00\x02\x00\x03\x00\x04\x00")
    stream = streams[0]
    assert stream.kwargs["samplerate"] == 24_000
    assert stream.kwargs["channels"] == 1

    output = np.zeros((2, 1), dtype=np.int16)
    stream.kwargs["callback"](output, 2, None, None)
    assert output[:, 0].tolist() == [1, 2]
    assert speaker.is_playing

    speaker.clear()
    assert not speaker.is_playing
    assert stream.aborted and stream.closed


def test_live_interruption_callback_clears_queued_output(monkeypatch):
    async def go():
        streams = []

        class FakeOutputStream:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.aborted = False
                self.closed = False
                streams.append(self)

            def start(self):
                return None

            def abort(self):
                self.aborted = True

            def close(self):
                self.closed = True

        monkeypatch.setitem(
            sys.modules,
            "sounddevice",
            types.SimpleNamespace(OutputStream=FakeOutputStream),
        )
        voice, _sent = make_voice(monkeypatch)
        engine = FakeLiveEngine()
        voice.set_live_engine(engine)
        await voice.play_live_audio(b"\x01\x00" * 16)
        await voice.interrupt_live_audio()

        assert not voice.live_speaker.is_playing
        assert streams[0].aborted and streams[0].closed

    asyncio.run(go())
