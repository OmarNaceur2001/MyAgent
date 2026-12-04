from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from myagent_agent import server
from myagent_agent.prefs import Prefs


class FakeLocalEngine:
    def __init__(self):
        self.started = 0
        self.stopped = 0
        self.text = []

    async def start(self):
        self.started += 1

    async def stop(self):
        self.stopped += 1

    async def send_text(self, text):
        self.text.append(text)

    async def send_audio(self, _pcm):
        raise AssertionError("local selection test should not send audio")

    async def send_tool_result(self, **_kwargs):
        raise AssertionError("tool results are out of scope")

    async def interrupt(self):
        return None

    async def receive(self):
        if False:
            yield None


class FakeGeminiEngine:
    instances = []
    start_available = True
    start_reason = None

    def __init__(
        self, *, emit=None, selected=False, on_unavailable=None, on_audio=None,
        on_interruption=None, on_input_complete=None, on_turn_complete=None, model=None,
    ):
        self.emit = emit
        self.selected = selected
        self.on_unavailable = on_unavailable
        self.on_audio = on_audio
        self.on_interruption = on_interruption
        self.on_input_complete = on_input_complete
        self.on_turn_complete = on_turn_complete
        self.available = False
        self.unavailable_reason = None
        self.model = model or "fake-live-model"
        self.stopped = 0
        self.text = []
        type(self).instances.append(self)

    async def start(self):
        self.available = type(self).start_available
        self.unavailable_reason = type(self).start_reason

    async def stop(self):
        self.stopped += 1
        self.available = False

    async def send_text(self, text):
        self.text.append(text)

    async def send_audio(self, _pcm):
        raise AssertionError("audio is out of scope")

    async def send_tool_result(self, **_kwargs):
        raise AssertionError("tools are out of scope")

    async def interrupt(self):
        return None

    async def receive(self):
        if False:
            yield None


class FakeBrain:
    busy = False

    async def cancel(self):
        return False


class FakeVoice:
    wake_enabled = True
    speak_replies = True
    _watch = None
    ears = None
    conversation = False
    wake = None
    live_starts = 0
    live_stops = 0
    audio_state = None

    def set_wake(self, enabled):
        self.wake_enabled = enabled

    def stop_speaking(self):
        return None

    def end_conversation(self):
        return None

    async def start_listening(self):
        self.live_starts += 1
        return None

    async def stop_listening(self):
        self.live_stops += 1
        return None

    def bind_loop(self):
        return None

    def set_live_engine(self, _engine, on_audio_state=None):
        self.audio_state = on_audio_state

    async def interrupt_live_audio(self):
        return None

    async def stop_live_listening(self, **_kwargs):
        return None

    async def play_live_audio(self, _pcm):
        return None

    async def hush_live_audio(self):
        return None

    async def live_turn_complete(self):
        return None


def install_fakes(monkeypatch, tmp_path, *, api_key="unit-test-key", use_real_hub=False):
    monkeypatch.delenv("MYAGENT_GEMINI_LIVE_MODEL", raising=False)
    local = FakeLocalEngine()
    FakeGeminiEngine.instances = []
    FakeGeminiEngine.start_available = True
    FakeGeminiEngine.start_reason = None

    prefs = Prefs(tmp_path / "prefs.json")
    monkeypatch.setattr(server, "prefs", prefs)
    monkeypatch.setattr(server, "local_engine", local)
    monkeypatch.setattr(server, "engine", local)
    monkeypatch.setattr(server, "engine_name", "local")
    monkeypatch.setattr(server, "local_engine_started", False)
    monkeypatch.setattr(server, "engine_status", server.events.engine_status("local", "local", data_shared=False))
    monkeypatch.setattr(server, "voice", FakeVoice())
    monkeypatch.setattr(server, "brain", FakeBrain())
    monkeypatch.setattr(server, "GeminiLiveEngine", FakeGeminiEngine)
    monkeypatch.setattr(server, "api_key_from_environment", lambda: api_key)
    monkeypatch.setattr(server, "_pause_local_voice", _no_op)
    sent = []

    async def broadcast(event):
        sent.append(event)

    if not use_real_hub:
        monkeypatch.setattr(server.hub, "broadcast", broadcast)
    return local, prefs, sent


async def _no_op():
    return None


def test_default_engine_stays_local_and_does_not_connect_to_gemini(monkeypatch, tmp_path):
    local, prefs, sent = install_fakes(monkeypatch, tmp_path)
    asyncio.run(server.select_voice_engine(prefs.values["voice_engine"]))

    assert prefs.values["voice_engine"] == "local"
    assert server.engine is local
    assert local.started == 1
    assert FakeGeminiEngine.instances == []
    assert sent[-1]["type"] == "engine.status"
    assert sent[-1]["payload"]["state"] == "local"
    assert sent[-1]["payload"]["key_present"] is True


def test_selected_gemini_connects_and_reports_google_data_sharing(monkeypatch, tmp_path):
    local, _, sent = install_fakes(monkeypatch, tmp_path)

    asyncio.run(server.select_voice_engine("gemini_live"))

    live = FakeGeminiEngine.instances[0]
    assert live.selected is True
    assert server.engine is live
    assert server.engine_name == "gemini_live"
    assert local.started == 0
    assert sent[-1] == {
        "type": "engine.status",
        "payload": {
            "engine": "gemini_live",
            "state": "connected",
            "data_shared": True,
            "audio_streaming": False,
            "key_present": True,
            "model": "gemini-3.8-live",
            "reason": None,
        },
    }


@pytest.mark.parametrize(
    ("reason", "api_key", "expected"),
    [
        ("no_key", "", "no_key"),
        ("rejected_key", "unit-test-key", "rejected_key"),
        ("quota", "unit-test-key", "quota"),
        ("network", "unit-test-key", "network"),
        ("unknown_model", "unit-test-key", "unknown_model"),
    ],
)
def test_gemini_selection_falls_back_with_explicit_reason(monkeypatch, tmp_path, reason, api_key, expected):
    local, _, sent = install_fakes(monkeypatch, tmp_path, api_key=api_key)
    FakeGeminiEngine.start_available = False
    FakeGeminiEngine.start_reason = reason if api_key else None

    asyncio.run(server.select_voice_engine("gemini_live"))

    assert server.engine is local
    assert server.engine_name == "local"
    assert local.started == 1
    status = next(event for event in sent if event["type"] == "engine.status" and event["payload"]["state"] == "fallback")
    assert status["payload"]["reason"] == expected
    assert status["payload"]["key_present"] is bool(api_key)
    assert any(event["type"] == "error" for event in sent)
    assert all("unit-test-key" not in repr(event) for event in sent)
    if not api_key:
        assert FakeGeminiEngine.instances == []


def test_gemini_unavailable_callback_falls_back_after_quota_loss(monkeypatch, tmp_path):
    local, _, sent = install_fakes(monkeypatch, tmp_path)
    asyncio.run(server.select_voice_engine("gemini_live"))
    live = FakeGeminiEngine.instances[0]

    asyncio.run(live.on_unavailable("quota"))

    assert live.stopped == 1
    assert server.engine is local
    assert server.engine_name == "local"
    assert any(
        event["type"] == "engine.status"
        and event["payload"]["state"] == "fallback"
        and event["payload"]["reason"] == "quota"
        for event in sent
    )


def test_say_command_is_forwarded_to_selected_engine(monkeypatch, tmp_path):
    local, _, _ = install_fakes(monkeypatch, tmp_path)
    asyncio.run(server._handle("say", {"text": "hello local"}))
    assert local.text == ["hello local"]

    asyncio.run(server.select_voice_engine("gemini_live"))
    live = FakeGeminiEngine.instances[0]
    asyncio.run(server._handle("say", {"text": "hello Gemini"}))
    assert live.text == ["hello Gemini"]
    assert local.text == ["hello local"]


def test_gemini_voice_commands_start_and_stop_listening(monkeypatch, tmp_path):
    install_fakes(monkeypatch, tmp_path)
    asyncio.run(server.select_voice_engine("gemini_live"))
    voice = server.voice

    asyncio.run(server._handle("voice.start", {}))
    asyncio.run(server._handle("voice.stop", {}))

    assert voice.live_starts == 1
    assert voice.live_stops == 1


def test_gemini_audio_streaming_status_is_additive(monkeypatch, tmp_path):
    _, _, sent = install_fakes(monkeypatch, tmp_path)
    asyncio.run(server.select_voice_engine("gemini_live"))
    voice = server.voice

    asyncio.run(voice.audio_state(True))
    asyncio.run(voice.audio_state(False))

    statuses = [event for event in sent if event["type"] == "engine.status"]
    assert [event["payload"]["audio_streaming"] for event in statuses[-2:]] == [True, False]
    assert all(event["payload"]["data_shared"] is True for event in statuses[-2:])


def test_switching_back_closes_google_data_sharing(monkeypatch, tmp_path):
    local, _, sent = install_fakes(monkeypatch, tmp_path)
    asyncio.run(server.select_voice_engine("gemini_live"))
    live = FakeGeminiEngine.instances[0]
    asyncio.run(server.select_voice_engine("local"))

    assert live.stopped == 1
    assert server.engine is local
    assert any(
        event["type"] == "engine.status"
        and event["payload"]["engine"] == "gemini_live"
        and event["payload"]["state"] == "closed"
        and event["payload"]["data_shared"] is False
        for event in sent
    )


def test_voice_engine_preference_persists_only_allowed_values(monkeypatch, tmp_path):
    monkeypatch.delenv("MYAGENT_GEMINI_LIVE_MODEL", raising=False)
    prefs_file = tmp_path / "prefs.json"
    prefs = Prefs(prefs_file)
    assert prefs.values["voice_engine"] == "local"
    assert prefs.values["gemini_live_model"] == "gemini-3.8-live"
    assert prefs.set("voice_engine", "gemini_live")
    assert not prefs.set("voice_engine", "third_party")
    assert prefs.set("gemini_live_model", "gemini-3.8-live-preview")
    assert not prefs.set("gemini_live_model", "invalid model")
    assert Prefs(prefs_file).values["voice_engine"] == "gemini_live"
    assert Prefs(prefs_file).values["gemini_live_model"] == "gemini-3.8-live-preview"
    assert "GEMINI_API_KEY" not in prefs_file.read_text(encoding="utf-8")


def test_gemini_model_environment_value_is_the_unset_preference_default(monkeypatch, tmp_path):
    monkeypatch.setenv("MYAGENT_GEMINI_LIVE_MODEL", "gemini-3.8-live-preview")
    assert Prefs(tmp_path / "prefs.json").values["gemini_live_model"] == "gemini-3.8-live-preview"


def test_changing_live_model_reconnects_with_persisted_value(monkeypatch, tmp_path):
    local, prefs, _sent = install_fakes(monkeypatch, tmp_path)
    asyncio.run(server.select_voice_engine("gemini_live"))
    old_live = FakeGeminiEngine.instances[0]

    asyncio.run(server._handle("prefs.set", {
        "key": "gemini_live_model",
        "value": "gemini-3.8-live-preview",
    }))

    new_live = FakeGeminiEngine.instances[1]
    assert old_live.stopped == 1
    assert new_live.model == "gemini-3.8-live-preview"
    assert server.engine is new_live
    assert server.engine_name == "gemini_live"
    assert local.started == 0
    assert prefs.values["gemini_live_model"] == new_live.model


def test_websocket_never_sends_gemini_api_key(monkeypatch, tmp_path):
    local, prefs, _sent = install_fakes(
        monkeypatch,
        tmp_path,
        api_key="renderer-must-not-see-this",
        use_real_hub=True,
    )

    async def fake_features():
        return {"timer": True, "router": True, "voice": True, "tts": True, "llm": True}

    async def fake_llm_available():
        return True

    monkeypatch.setattr(server, "features", fake_features)
    monkeypatch.setattr(server.llm, "available", fake_llm_available)
    monkeypatch.setenv("MYAGENT_LOCAL_TOKEN", "t" * 40)
    with TestClient(server.app) as client:
        with client.websocket_connect(
            "/ws",
            subprotocols=["myagent.v1", f"myagent-auth.{'t' * 40}"],
        ) as ws:
            initial = [ws.receive_json() for _ in range(8)]
            assert any(event["type"] == "prefs" for event in initial)
            ws.send_json({
                "type": "cmd",
                "payload": {
                    "name": "prefs.set",
                    "args": {"key": "voice_engine", "value": "gemini_live"},
                },
            })
            observed = []
            for _ in range(6):
                event = ws.receive_json()
                observed.append(event)
                if event["type"] == "engine.status" and event["payload"]["state"] == "connected":
                    break

            assert server.engine_name == "gemini_live"
            assert prefs.values["voice_engine"] == "gemini_live"
            serialized = repr(initial + observed)
            assert "renderer-must-not-see-this" not in serialized
            assert "api_key" not in serialized.lower()
            status = next(
                event for event in observed
                if event["type"] == "engine.status" and event["payload"]["state"] == "connected"
            )
            assert status["payload"]["key_present"] is True
            assert isinstance(status["payload"]["key_present"], bool)
            assert local.started == 1
