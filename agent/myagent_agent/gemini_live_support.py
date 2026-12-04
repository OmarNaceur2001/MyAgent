"""Shared configuration and safe error handling for Gemini Live."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "gemini-3.8-live"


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


def make_live_config(
    types: Any,
    *,
    enable_session_resumption: bool = False,
    session_resumption_handle: str | None = None,
    system_instruction: str | None = None,
    tools: list[Any] | None = None,
) -> Any:
    """Build the audio/transcription config shared by Live callers."""
    values = {
        "response_modalities": [types.Modality.AUDIO],
        "input_audio_transcription": types.AudioTranscriptionConfig(),
        "output_audio_transcription": types.AudioTranscriptionConfig(),
    }
    if system_instruction:
        values["system_instruction"] = system_instruction
    if tools:
        values["tools"] = tools
    if enable_session_resumption:
        values["session_resumption"] = types.SessionResumptionConfig(
            handle=session_resumption_handle,
        )
    return types.LiveConnectConfig(**values)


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


def classify_live_error(error: BaseException) -> str:
    """Classify without returning or logging provider-supplied exception text."""
    code = _status_code(error)
    details = " ".join(
        str(getattr(error, attr, "") or "")
        for attr in ("status", "message", "reason")
    ).casefold()

    if code in (401, 403) or any(
        phrase in details for phrase in ("api_key_invalid", "invalid api key", "api key not valid")
    ):
        return "key_rejected"
    if code == 404 or any(
        phrase in details for phrase in ("model not found", "is not found", "unknown model", "not_found")
    ):
        return "unknown_model"
    if code == 429 or any(
        phrase in details for phrase in ("resource_exhausted", "quota", "rate limit")
    ):
        return "quota"

    error_type = type(error).__name__.casefold()
    if any(token in error_type for token in ("connect", "timeout", "network", "transport")):
        return "network"
    if any(
        phrase in details
        for phrase in ("connection", "connecterror", "timed out", "timeout", "network", "dns")
    ):
        return "network"
    if isinstance(error, (ConnectionError, TimeoutError, OSError)):
        return "network"
    return "request"


def error_message(error: BaseException) -> str:
    """Map SDK failures to fixed, one-line messages that contain no secrets."""
    messages = {
        "key_rejected": "Error: Gemini rejected the API key.",
        "unknown_model": "Error: Gemini Live model was not found or is unavailable.",
        "quota": "Error: Gemini API quota is exhausted or rate-limited.",
        "network": "Error: network failure while connecting to Gemini.",
        "request": "Error: Gemini Live request failed.",
    }
    return messages[classify_live_error(error)]
