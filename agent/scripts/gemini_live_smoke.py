"""Standalone smoke test for Gemini Live audio responses.

Run from the agent directory:
    python scripts/gemini_live_smoke.py
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import os
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "gemini-3.8-live"
OUTPUT_PATH = Path(__file__).resolve().parent / "out" / "gemini_live_smoke.wav"
PROMPT = "Say hello and share one fun fact about octopuses."
AUDIO_SAMPLE_RATE = 24_000


@dataclass(frozen=True)
class SmokeResult:
    transcript: str
    first_audio_seconds: float | None
    audio: bytes


def api_key_from_environment(
    environ: Mapping[str, str] | None = None,
    env_file: Path = PROJECT_ROOT / ".env",
) -> str:
    """Prefer process environment values to the repository .env file."""
    values = os.environ if environ is None else environ
    key = str(values.get("GEMINI_API_KEY") or "").strip()
    if key:
        return key
    return str(dotenv_values(env_file).get("GEMINI_API_KEY") or "").strip()


def make_live_config(types: Any) -> Any:
    """Create the 3.8 Live audio/transcription config without newer fields."""
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )


def _audio_bytes(data: Any) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, bytearray):
        return bytes(data)
    if isinstance(data, memoryview):
        return data.tobytes()
    if isinstance(data, str):
        return base64.b64decode(data)
    return b""


async def receive_smoke_reply(
    session: Any,
    *,
    prompt: str = PROMPT,
    now: Callable[[], float] = time.perf_counter,
) -> SmokeResult:
    """Send a single text input and collect its transcript and audio response."""
    started = now()
    await session.send_realtime_input(text=prompt)

    transcripts: list[str] = []
    audio_chunks: list[bytes] = []
    first_audio_seconds: float | None = None

    async for response in session.receive():
        content = getattr(response, "server_content", None)
        if content is None:
            continue

        transcription = getattr(content, "output_transcription", None)
        transcript_piece = getattr(transcription, "text", "") if transcription else ""
        if transcript_piece:
            transcripts.append(str(transcript_piece))

        model_turn = getattr(content, "model_turn", None)
        for part in getattr(model_turn, "parts", ()) or ():
            inline_data = getattr(part, "inline_data", None)
            if inline_data is None:
                continue
            mime_type = str(getattr(inline_data, "mime_type", "") or "")
            if not mime_type.lower().startswith("audio/pcm"):
                continue
            chunk = _audio_bytes(getattr(inline_data, "data", None))
            if chunk:
                if first_audio_seconds is None:
                    first_audio_seconds = max(0.0, now() - started)
                audio_chunks.append(chunk)

        if getattr(content, "turn_complete", False):
            break

    return SmokeResult(
        transcript="".join(transcripts).strip(),
        first_audio_seconds=first_audio_seconds,
        audio=b"".join(audio_chunks),
    )


def save_audio(path: Path, audio: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(AUDIO_SAMPLE_RATE)
        wav_file.writeframes(audio)


def _status_code(error: BaseException) -> int | None:
    for attribute in ("code", "status_code", "status"):
        value = getattr(error, attribute, None)
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            continue
        if parsed in (400, 401, 403, 404, 408, 429) or 500 <= parsed <= 599:
            return parsed
    return None


def error_message(error: BaseException) -> str:
    """Return a fixed, one-line diagnostic without exposing exception contents."""
    code = _status_code(error)
    details = " ".join(
        str(getattr(error, attr, "") or "")
        for attr in ("status", "message", "reason")
    ).casefold()

    if code in (401, 403) or any(
        phrase in details for phrase in ("api_key_invalid", "invalid api key", "api key not valid")
    ):
        return "Error: Gemini rejected the API key."
    if code == 404 or any(
        phrase in details for phrase in ("model not found", "is not found", "unknown model", "not_found")
    ):
        return "Error: Gemini Live model was not found or is unavailable."
    if code == 429 or any(
        phrase in details for phrase in ("resource_exhausted", "quota", "rate limit")
    ):
        return "Error: Gemini API quota is exhausted or rate-limited."

    try:
        import httpx

        if isinstance(error, (httpx.NetworkError, httpx.TimeoutException)):
            return "Error: network failure while connecting to Gemini."
    except ImportError:
        pass

    error_type = type(error).__name__.casefold()
    if any(token in error_type for token in ("connect", "timeout", "network", "transport")):
        return "Error: network failure while connecting to Gemini."
    if any(
        phrase in details
        for phrase in ("connection", "connecterror", "timed out", "timeout", "network", "dns")
    ):
        return "Error: network failure while connecting to Gemini."
    if isinstance(error, (ConnectionError, TimeoutError, OSError)):
        return "Error: network failure while connecting to Gemini."
    return "Error: Gemini Live smoke test failed."


def _model_name(model: Any) -> str:
    return str(getattr(model, "name", "") or "")


async def _run(args: argparse.Namespace, api_key: str) -> int:
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options={"api_version": "v1beta"},
    )
    try:
        if args.list_models:
            models: Iterable[Any] = client.models.list()
            for model in models:
                name = _model_name(model)
                if "live" in name.casefold():
                    print(name)
            return 0

        model_name = os.environ.get("MYAGENT_GEMINI_LIVE_MODEL", DEFAULT_MODEL).strip()
        async with client.aio.live.connect(
            model=model_name,
            config=make_live_config(types),
        ) as session:
            result = await receive_smoke_reply(session)

        print(f"Output transcription: {result.transcript or '(not received)'}")
        if result.first_audio_seconds is None:
            print("Time to first audio chunk: not received")
        else:
            print(f"Time to first audio chunk: {result.first_audio_seconds:.3f} seconds")
        if not result.audio:
            print("Error: Gemini returned no audio response.", file=sys.stderr)
            return 1

        save_audio(OUTPUT_PATH, result.audio)
        print(f"Audio saved: {OUTPUT_PATH}")
        return 0
    finally:
        client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="print available model names containing 'live'",
    )
    args = parser.parse_args(argv)

    key = api_key_from_environment()
    if not key:
        print("Error: GEMINI_API_KEY is missing from the environment and repository .env.", file=sys.stderr)
        return 1

    try:
        return asyncio.run(_run(args, key))
    except Exception as exc:
        print(error_message(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
