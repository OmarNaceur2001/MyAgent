from __future__ import annotations

import asyncio
import wave
from types import SimpleNamespace

from myagent_agent.gemini_live_support import (
    api_key_from_environment,
    error_message,
    make_live_config,
)
from scripts.gemini_live_smoke import (
    AUDIO_SAMPLE_RATE,
    receive_smoke_reply,
    save_audio,
)


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.sent = []

    async def send_realtime_input(self, **kwargs):
        self.sent.append(kwargs)

    async def receive(self):
        for response in self.responses:
            yield response


def test_smoke_session_collects_transcript_and_all_audio_parts(tmp_path):
    async def go():
        session = FakeSession([
            SimpleNamespace(server_content=SimpleNamespace(
                output_transcription=SimpleNamespace(text="Hello "),
                model_turn=SimpleNamespace(parts=[
                    SimpleNamespace(inline_data=SimpleNamespace(
                        mime_type="audio/pcm;rate=24000", data=b"\x01\x00",
                    )),
                ]),
                turn_complete=False,
            )),
            SimpleNamespace(server_content=SimpleNamespace(
                output_transcription=SimpleNamespace(text="there."),
                model_turn=SimpleNamespace(parts=[
                    SimpleNamespace(inline_data=SimpleNamespace(
                        mime_type="audio/pcm;rate=24000", data=b"\x02\x00",
                    )),
                ]),
                turn_complete=True,
            )),
        ])
        ticks = iter((12.0, 12.25))
        result = await receive_smoke_reply(
            session,
            prompt="Say hello.",
            now=lambda: next(ticks),
        )

        output = tmp_path / "reply.wav"
        save_audio(output, result.audio)
        assert session.sent == [{"text": "Say hello."}]
        assert result.transcript == "Hello there."
        assert result.audio == b"\x01\x00\x02\x00"
        assert result.first_audio_seconds == 0.25
        with wave.open(str(output), "rb") as wav_file:
            assert (wav_file.getnchannels(), wav_file.getsampwidth(), wav_file.getframerate()) == (
                1, 2, AUDIO_SAMPLE_RATE,
            )
            assert wav_file.readframes(wav_file.getnframes()) == result.audio

    asyncio.run(go())


def test_live_config_uses_audio_and_both_transcriptions_only():
    class FakeTypes:
        class Modality:
            AUDIO = "AUDIO"

        @staticmethod
        def AudioTranscriptionConfig():
            return "transcription"

        @staticmethod
        def LiveConnectConfig(**kwargs):
            return kwargs

    config = make_live_config(FakeTypes)
    assert config == {
        "response_modalities": ["AUDIO"],
        "input_audio_transcription": "transcription",
        "output_audio_transcription": "transcription",
    }


def test_live_config_adds_resumption_only_when_requested():
    class FakeTypes:
        class Modality:
            AUDIO = "AUDIO"

        @staticmethod
        def AudioTranscriptionConfig():
            return "transcription"

        @staticmethod
        def SessionResumptionConfig(**kwargs):
            return kwargs

        @staticmethod
        def LiveConnectConfig(**kwargs):
            return kwargs

    config = make_live_config(
        FakeTypes,
        enable_session_resumption=True,
        session_resumption_handle="in-memory-handle",
    )
    assert config["session_resumption"] == {"handle": "in-memory-handle"}


def test_environment_api_key_takes_precedence_without_logging(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=file-value\n", encoding="utf-8")
    assert api_key_from_environment({"GEMINI_API_KEY": "environment-value"}, env_file) == "environment-value"
    assert api_key_from_environment({}, env_file) == "file-value"


def test_errors_are_classified_without_echoing_provider_details():
    class ProviderError(Exception):
        def __init__(self, code, message):
            super().__init__(message)
            self.code = code
            self.message = message

    cases = (
        (ProviderError(400, "API_KEY_INVALID"), "Error: Gemini rejected the API key."),
        (ProviderError(404, "models/example is not found"), "Error: Gemini Live model was not found or is unavailable."),
        (ProviderError(429, "RESOURCE_EXHAUSTED"), "Error: Gemini API quota is exhausted or rate-limited."),
        (ConnectionError("private connection details"), "Error: network failure while connecting to Gemini."),
    )
    for error, expected in cases:
        message = error_message(error)
        assert message == expected
        assert "\n" not in message
