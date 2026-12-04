from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import myagent_agent.gemini_live as live_module
from myagent_agent.gemini_live import GeminiLiveEngine


class FakeTypes:
    class Modality:
        AUDIO = "AUDIO"

    class Behavior:
        BLOCKING = "BLOCKING"
        NON_BLOCKING = "NON_BLOCKING"

    @staticmethod
    def AudioTranscriptionConfig():
        return "transcription"

    @staticmethod
    def SessionResumptionConfig(**kwargs):
        return kwargs

    @staticmethod
    def Blob(**kwargs):
        return SimpleNamespace(**kwargs)

    @staticmethod
    def LiveConnectConfig(**kwargs):
        return kwargs

    @staticmethod
    def FunctionDeclaration(**kwargs):
        return SimpleNamespace(**kwargs)

    @staticmethod
    def Tool(**kwargs):
        return SimpleNamespace(**kwargs)

    @staticmethod
    def FunctionResponse(**kwargs):
        return SimpleNamespace(**kwargs)


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.sent = []
        self.tool_responses = []
        self.block_after_responses = True

    async def send_realtime_input(self, **kwargs):
        self.sent.append(kwargs)

    async def send_tool_response(self, **kwargs):
        self.tool_responses.append(kwargs)

    async def receive(self):
        for response in self.responses:
            yield response
        if self.block_after_responses:
            await asyncio.Future()


class FakeSessionContext:
    def __init__(self, session):
        self.session = session
        self.closed = False

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_args):
        self.closed = True


class FakeClient:
    def __init__(self, session):
        self.context = FakeSessionContext(session)
        self.connection = SimpleNamespace(connect=self.connect)
        self.aio = SimpleNamespace(live=self.connection)
        self.closed = False
        self.connect_args = None

    def connect(self, **kwargs):
        self.connect_args = kwargs
        return self.context

    def close(self):
        self.closed = True


def make_response(
    *,
    input_text=None,
    interim_text=None,
    output_text=None,
    audio=None,
    complete=False,
    resumption=None,
    interrupted=False,
):
    parts = []
    if audio is not None:
        parts.append(SimpleNamespace(inline_data=SimpleNamespace(
            mime_type="audio/pcm;rate=24000",
            data=audio,
        )))
    content = SimpleNamespace(
        input_transcription=SimpleNamespace(text=input_text) if input_text else None,
        interim_input_transcription=SimpleNamespace(text=interim_text) if interim_text else None,
        output_transcription=SimpleNamespace(text=output_text) if output_text else None,
        model_turn=SimpleNamespace(parts=parts),
        turn_complete=complete,
        interrupted=interrupted,
    )
    return SimpleNamespace(server_content=content, session_resumption_update=resumption)


def test_unselected_engine_does_not_read_key_or_connect(monkeypatch):
    def unexpected_key_read():
        raise AssertionError("unselected engine must not read credentials")

    monkeypatch.setattr(live_module, "api_key_from_environment", unexpected_key_read)
    made = []
    engine = GeminiLiveEngine(
        selected=False,
        client_factory=lambda **_kwargs: made.append(True),
        types_module=FakeTypes,
    )
    asyncio.run(engine.start())
    assert made == []
    assert engine.available is False


def test_missing_key_reports_existing_error_event_without_connecting(monkeypatch):
    sent = []

    async def emit(event):
        sent.append(event)

    monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "")
    made = []
    engine = GeminiLiveEngine(
        selected=True,
        emit=emit,
        client_factory=lambda **_kwargs: made.append(True),
        types_module=FakeTypes,
    )
    asyncio.run(engine.start())

    assert made == []
    assert engine.available is False
    assert sent[0]["type"] == "error"
    assert "GEMINI_API_KEY is missing" in sent[0]["payload"]["message"]


def test_live_messages_forward_audio_and_map_existing_events(monkeypatch):
    async def go():
        sent_events = []
        audio_chunks = []
        audio_received = asyncio.Event()
        session = FakeSession([
            make_response(
                interim_text="interim",
                input_text="recognized request",
                output_text="Hello ",
                audio=b"\x01\x00",
                resumption=SimpleNamespace(resumable=True, new_handle="memory-handle"),
            ),
            make_response(output_text="there.", complete=True),
        ])
        client = FakeClient(session)
        clients = []

        def factory(**kwargs):
            assert kwargs["http_options"] == {"api_version": "v1beta"}
            assert kwargs["api_key"] == "test-key"
            clients.append(client)
            return client

        async def emit(event):
            sent_events.append(event)

        def on_audio(pcm):
            audio_chunks.append(pcm)
            audio_received.set()

        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "test-key")
        engine = GeminiLiveEngine(
            selected=True,
            emit=emit,
            on_audio=on_audio,
            client_factory=factory,
            types_module=FakeTypes,
        )
        await engine.start()
        await asyncio.wait_for(audio_received.wait(), timeout=1)
        await asyncio.sleep(0)

        assert engine.available is True
        assert engine.resumption_handle == "memory-handle"
        assert engine.model == "gemini-3.8-live"
        assert client.connect_args["model"] == "gemini-3.8-live"
        assert "tools" not in client.connect_args["config"]
        assert audio_chunks == [b"\x01\x00"]
        assert session.sent == []
        assert any(
            event["type"] == "agent.transcript"
            and event["payload"] == {"text": "interim", "final": False}
            for event in sent_events
        )
        assert any(
            event["type"] == "agent.transcript"
            and event["payload"] == {"text": "recognized request", "final": True}
            for event in sent_events
        )
        assert any(
            event["type"] == "agent.message"
            and event["payload"]["text"] == "Hello there."
            for event in sent_events
        )
        assert all(event["type"] in {
            "agent.status", "agent.transcript", "agent.message", "error",
        } for event in sent_events)
        await engine.stop()
        assert client.context.closed and client.closed

    asyncio.run(go())


def test_send_text_and_pcm_use_live_realtime_input(monkeypatch):
    async def go():
        sent_events = []
        session = FakeSession([])
        client = FakeClient(session)
        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "unit-test-key")
        engine = GeminiLiveEngine(
            selected=True,
            emit=sent_events.append,
            client_factory=lambda **_kwargs: client,
            types_module=FakeTypes,
        )
        await engine.start()
        await engine.send_text("hello")
        await engine.send_audio(b"\x00\x00" * 4)
        await engine.end_audio()

        assert session.sent[0] == {"text": "hello"}
        audio_blob = session.sent[1]["audio"]
        assert audio_blob.data == b"\x00\x00" * 4
        assert audio_blob.mime_type == "audio/pcm;rate=16000"
        assert session.sent[2] == {"audio_stream_end": True}
        assert any(
            event["type"] == "agent.transcript"
            and event["payload"] == {"text": "hello", "final": True}
            for event in sent_events
        )
        await engine.stop()

    asyncio.run(go())


def test_records_end_of_speech_to_first_audio_latency(monkeypatch, caplog):
    async def go():
        class GatedSession(FakeSession):
            def __init__(self):
                super().__init__([make_response(audio=b"\x01\x00")])
                self.release = asyncio.Event()

            async def receive(self):
                await self.release.wait()
                async for response in super().receive():
                    yield response

        audio_received = asyncio.Event()
        session = GatedSession()
        client = FakeClient(session)
        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "unit-test-key")
        engine = GeminiLiveEngine(
            selected=True,
            client_factory=lambda **_kwargs: client,
            types_module=FakeTypes,
            on_audio=lambda _pcm: audio_received.set(),
        )
        await engine.start()
        await engine.send_audio(b"\x00\x00" * 4)
        await engine.end_audio()
        session.release.set()
        await asyncio.wait_for(audio_received.wait(), timeout=1)
        await engine.stop()

    with caplog.at_level(logging.INFO, logger="myagent.performance"):
        asyncio.run(go())

    assert any(
        "Gemini Live end-of-speech to first audio:" in record.getMessage()
        and "execution_id=" in record.getMessage()
        for record in caplog.records
    )


def test_audio_lifecycle_callbacks_cover_input_completion_and_barge_in(monkeypatch):
    async def go():
        observed = []
        complete = asyncio.Event()
        session = FakeSession([
            make_response(
                input_text="spoken request",
                audio=b"\x01\x00",
                interrupted=True,
                complete=True,
            ),
        ])
        client = FakeClient(session)
        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "unit-test-key")

        async def input_complete():
            observed.append("input_complete")

        async def interruption():
            observed.append("interrupted")

        async def turn_complete():
            observed.append("turn_complete")
            complete.set()

        engine = GeminiLiveEngine(
            selected=True,
            client_factory=lambda **_kwargs: client,
            types_module=FakeTypes,
            on_audio=lambda _pcm: observed.append("audio"),
            on_input_complete=input_complete,
            on_interruption=interruption,
            on_turn_complete=turn_complete,
        )
        await engine.start()
        await asyncio.wait_for(complete.wait(), timeout=1)

        assert observed == ["input_complete", "audio", "interrupted", "turn_complete"]
        await engine.stop()

    asyncio.run(go())


def test_reconnect_uses_only_the_latest_in_memory_handle(monkeypatch):
    async def go():
        first = FakeSession([
            make_response(resumption=SimpleNamespace(resumable=True, new_handle="resume-me")),
        ])
        second = FakeSession([])
        clients = [FakeClient(first), FakeClient(second)]
        configs = []

        def factory(**_kwargs):
            return clients.pop(0)

        # Retain contexts for assertions after the clients are consumed.
        used_clients = []

        def tracked_factory(**kwargs):
            client = factory(**kwargs)
            used_clients.append(client)
            return client

        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "unit-test-key")
        engine = GeminiLiveEngine(
            selected=True,
            client_factory=tracked_factory,
            types_module=FakeTypes,
        )
        await engine.start()
        await asyncio.sleep(0)
        await engine.reconnect()
        configs.append(used_clients[0].connect_args["config"])
        configs.append(used_clients[1].connect_args["config"])

        assert configs[0]["session_resumption"] == {"handle": None}
        assert configs[1]["session_resumption"] == {"handle": "resume-me"}
        assert engine.resumption_handle == "resume-me"
        await engine.stop()

    asyncio.run(go())


def test_quota_failure_marks_engine_unavailable_and_never_echoes_key(monkeypatch):
    class ProviderError(Exception):
        code = 429
        message = "RESOURCE_EXHAUSTED; key=test-key"

    async def go():
        sent_events = []
        failure_reported = asyncio.Event()

        async def emit(event):
            sent_events.append(event)
            if event["type"] == "error":
                failure_reported.set()

        session = FakeSession([])

        async def failing_receive():
            raise ProviderError()
            yield  # Make this an async generator.

        session.receive = failing_receive
        client = FakeClient(session)
        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "test-key")
        engine = GeminiLiveEngine(
            selected=True,
            emit=emit,
            client_factory=lambda **_kwargs: client,
            types_module=FakeTypes,
        )
        await engine.start()
        await asyncio.wait_for(failure_reported.wait(), timeout=1)
        assert engine.available is False
        serialized = repr(sent_events)
        assert "test-key" not in serialized
        assert "quota" in serialized.lower()
        await engine.stop()

    asyncio.run(go())


def test_live_function_calls_and_results_round_trip_multiple_ids(monkeypatch):
    async def go():
        session = FakeSession(
            [
                SimpleNamespace(
                    tool_call=SimpleNamespace(
                        function_calls=[
                            SimpleNamespace(id="call-1", name="start_timer", args={"minutes": 1}),
                            SimpleNamespace(id="call-2", name="delete_file", args={"path": "C:/temp/test.txt"}),
                        ]
                    ),
                    server_content=None,
                )
            ]
        )
        client = FakeClient(session)
        events = []
        declarations = [
            {
                "name": "start_timer",
                "description": "Start a timer.",
                "parameters": {"type": "object", "properties": {"minutes": {"type": "number"}}},
                "behavior": "NON_BLOCKING",
            },
            {
                "name": "delete_file",
                "description": "Delete one approved file.",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
                "behavior": "NON_BLOCKING",
            },
        ]
        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "unit-test-key")
        engine = GeminiLiveEngine(
            selected=True,
            emit=events.append,
            client_factory=lambda **_kwargs: client,
            types_module=FakeTypes,
            tool_declarations=declarations,
            system_instruction="Tool safety instructions",
        )
        await engine.start()
        config = client.connect_args["config"]
        assert config["system_instruction"] == "Tool safety instructions"
        assert [item.name for item in config["tools"][0].function_declarations] == [
            "start_timer",
            "delete_file",
        ]
        assert config["tools"][0].function_declarations[1].behavior == "NON_BLOCKING"

        received = engine.receive()
        calls = [await asyncio.wait_for(anext(received), timeout=1) for _ in range(2)]
        assert [(call.call_id, call.name, call.arguments) for call in calls] == [
            ("call-1", "start_timer", {"minutes": 1}),
            ("call-2", "delete_file", {"path": "C:/temp/test.txt"}),
        ]
        tool_events = [event for event in events if event["type"] == "live.tool_call"]
        assert len(tool_events) == 2
        assert tool_events[0]["payload"] == {
            "call_id": "call-1",
            "name": "start_timer",
            "behavior": "NON_BLOCKING",
        }

        await engine.send_tool_result(
            call_id="call-1",
            name="start_timer",
            result="Outcome=started. Timer started.",
            ok=True,
        )
        await engine.send_tool_result(
            call_id="call-2",
            name="delete_file",
            result="Outcome=ask. Waiting for approval.",
            ok=True,
            will_continue=True,
        )
        await engine.send_tool_result(
            call_id="call-2",
            name="delete_file",
            result="Outcome=ask. The user declined.",
            ok=False,
        )
        responses = [
            response
            for batch in session.tool_responses
            for response in batch["function_responses"]
        ]
        assert [(item.id, item.name) for item in responses] == [
            ("call-1", "start_timer"),
            ("call-2", "delete_file"),
            ("call-2", "delete_file"),
        ]
        assert responses[0].response == {"output": "Outcome=started. Timer started."}
        assert responses[0].will_continue is False
        assert responses[1].response == {"output": "Outcome=ask. Waiting for approval."}
        assert responses[1].will_continue is True
        assert responses[2].response == {"output": "Outcome=ask. The user declined."}
        await received.aclose()
        await engine.stop()

    asyncio.run(go())


def test_rejected_key_marks_engine_unavailable_for_local_fallback(monkeypatch):
    class RejectedKey(Exception):
        code = 403
        message = "PERMISSION_DENIED"

    async def go():
        sent_events = []
        failure_reported = asyncio.Event()

        async def emit(event):
            sent_events.append(event)
            if event["type"] == "error":
                failure_reported.set()

        session = FakeSession([])

        async def failing_receive():
            raise RejectedKey()
            yield

        session.receive = failing_receive
        client = FakeClient(session)
        monkeypatch.setattr(live_module, "api_key_from_environment", lambda: "unit-test-key")
        engine = GeminiLiveEngine(
            selected=True,
            emit=emit,
            client_factory=lambda **_kwargs: client,
            types_module=FakeTypes,
        )
        await engine.start()
        await asyncio.wait_for(failure_reported.wait(), timeout=1)
        assert engine.available is False
        error_event = next(event for event in sent_events if event["type"] == "error")
        assert "rejected the API key" in error_event["payload"]["message"]
        await engine.stop()

    asyncio.run(go())
