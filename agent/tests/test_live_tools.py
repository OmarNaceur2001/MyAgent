from __future__ import annotations

import asyncio

from myagent_agent.brain import Brain
from myagent_agent.engine import EngineEvent
from myagent_agent.live_tools import LiveToolDispatcher, build_live_tool_declarations
from myagent_agent.permissions import CapabilityPermissions
from myagent_agent.resources import ResourcePermissions
from myagent_agent.safety import ActionLog, ConfirmationBroker, Outcome
from myagent_agent.tools import Toolbox


class FakeLLM:
    async def chat(self, _messages, _tools):
        raise AssertionError("Live tool dispatch must not call the local LLM")


class FakeEngine:
    def __init__(self):
        self.results = []
        self.events = asyncio.Queue()

    async def send_tool_result(self, **kwargs):
        self.results.append(kwargs)

    async def receive(self):
        while True:
            event = await self.events.get()
            if event is None:
                return
            yield event


def _brain(tmp_path, emit, permissions):
    executed = []
    toolbox = Toolbox(None)
    tool = toolbox.tools["write_file"]

    async def handler(arguments):
        executed.append(arguments)
        return Outcome.unverified("File write was attempted but not verified.")

    tool.handler = handler
    brain = Brain(
        FakeLLM(),
        toolbox,
        emit,
        ConfirmationBroker(),
        ActionLog(tmp_path / "actions.jsonl"),
        permissions=permissions,
    )
    return brain, executed, toolbox


def test_live_declarations_filter_permissions_and_local_file_reads(tmp_path):
    permissions = CapabilityPermissions(tmp_path / "permissions.json")
    resources = ResourcePermissions(tmp_path / "resources.json")
    approved_folder = tmp_path / "approved"
    approved_folder.mkdir()
    resources.grant(str(approved_folder), read=True, write=True)
    toolbox = Toolbox(None, resources=resources)
    assert build_live_tool_declarations(toolbox, permissions) == []

    permissions.set("web_access", True)
    permissions.set("local_files_read", True)
    permissions.set("local_files_write", True)
    resources = ResourcePermissions(tmp_path / "resources.json")
    resources.grant(str(approved_folder), read=True, write=True)
    toolbox = Toolbox(None, resources=resources)
    declarations = build_live_tool_declarations(toolbox, permissions)
    names = {item["name"] for item in declarations}
    assert {"web_search", "open_website", "write_file", "delete_file"} <= names
    assert "read_file" not in names
    assert "list_folder" not in names
    assert all(item["behavior"] == "NON_BLOCKING" for item in declarations)
    write_declaration = next(item for item in declarations if item["name"] == "write_file")
    assert write_declaration["parameters"] == toolbox.tools["write_file"].parameters


def test_live_confirmation_returns_ask_then_final_outcome_without_local_llm(
    tmp_path,
):
    async def go():
        emitted = []

        async def emit(event):
            emitted.append(event)

        permissions = CapabilityPermissions(tmp_path / "permissions.json")
        permissions.set("local_files_write", True)
        brain, executed, _toolbox = _brain(tmp_path, emit, permissions)
        engine = FakeEngine()
        dispatcher = LiveToolDispatcher(
            engine=engine,
            brain=brain,
            emit=emit,
            tool_names={"write_file"},
        )
        call = EngineEvent(
            kind="tool_call",
            call_id="write-1",
            name="write_file",
            arguments={"path": "C:/temp/harmless.txt", "content": "hello"},
            behavior="NON_BLOCKING",
        )

        await dispatcher._dispatch(call)
        assert len(engine.results) == 1
        assert engine.results[0]["call_id"] == "write-1"
        assert engine.results[0]["will_continue"] is True
        assert engine.results[0]["ok"] is True
        assert "Outcome=ask" in engine.results[0]["result"]
        assert executed == []

        confirmation = next(item for item in emitted if item["type"] == "agent.confirm")
        approved = brain.broker.answer(
            confirmation["payload"]["request_id"],
            True,
            fingerprint=confirmation["payload"]["fingerprint"],
            approval_token="unit-test-approval-token",
        )
        assert approved is True
        await asyncio.gather(*list(dispatcher._tasks))

        assert executed == [{"path": "C:/temp/harmless.txt", "content": "hello"}]
        assert len(engine.results) == 2
        assert engine.results[1]["call_id"] == "write-1"
        assert engine.results[1]["will_continue"] is False
        assert "Outcome=unverified" in engine.results[1]["result"]
        assert any(item["type"] == "agent.confirm_closed" for item in emitted)
        assert any(item["type"] == "live.tool_result" for item in emitted)
        await dispatcher.stop()

    asyncio.run(go())


def test_interruption_cancels_pending_confirmation_without_running_tool(tmp_path):
    async def go():
        emitted = []

        async def emit(event):
            emitted.append(event)

        permissions = CapabilityPermissions(tmp_path / "permissions.json")
        permissions.set("local_files_write", True)
        brain, executed, _toolbox = _brain(tmp_path, emit, permissions)
        engine = FakeEngine()
        dispatcher = LiveToolDispatcher(
            engine=engine,
            brain=brain,
            emit=emit,
            tool_names={"write_file"},
        )
        dispatcher.start()
        await engine.events.put(
            EngineEvent(
                kind="tool_call",
                call_id="write-2",
                name="write_file",
                arguments={"path": "C:/temp/cancelled.txt", "content": "unused"},
            )
        )
        for _ in range(100):
            if brain.broker.has_pending:
                break
            await asyncio.sleep(0.005)
        assert brain.broker.has_pending
        await engine.events.put(EngineEvent(kind="interrupted"))
        for _ in range(100):
            if not brain.broker.has_pending:
                break
            await asyncio.sleep(0.005)
        assert not brain.broker.has_pending
        assert executed == []
        assert len(engine.results) == 1
        assert engine.results[0]["will_continue"] is True
        for _ in range(100):
            if any(item["type"] == "agent.confirm_closed" for item in emitted):
                break
            await asyncio.sleep(0.005)
        assert sum(item["type"] == "agent.confirm_closed" for item in emitted) == 1
        await dispatcher.stop()

    asyncio.run(go())


def test_undeclared_live_call_is_rejected_without_tool_execution(tmp_path):
    async def go():
        emitted = []

        async def emit(event):
            emitted.append(event)

        permissions = CapabilityPermissions(tmp_path / "permissions.json")
        brain, executed, _toolbox = _brain(tmp_path, emit, permissions)
        engine = FakeEngine()
        dispatcher = LiveToolDispatcher(
            engine=engine,
            brain=brain,
            emit=emit,
            tool_names={"write_file"},
        )
        await dispatcher._dispatch(
            EngineEvent(
                kind="tool_call",
                call_id="unknown-1",
                name="read_file",
                arguments={"path": "C:/private/secret.txt"},
            )
        )
        assert executed == []
        assert engine.results == [
            {
                "call_id": "unknown-1",
                "name": "read_file",
                "result": "Outcome=failed. This tool is not enabled for Gemini Live.",
                "ok": False,
                "will_continue": False,
            }
        ]
        await dispatcher.stop()

    asyncio.run(go())


def test_invalid_arguments_are_rejected_before_confirmation(tmp_path):
    async def go():
        emitted = []

        async def emit(event):
            emitted.append(event)

        permissions = CapabilityPermissions(tmp_path / "permissions.json")
        permissions.set("local_files_write", True)
        brain, executed, _toolbox = _brain(tmp_path, emit, permissions)
        engine = FakeEngine()
        dispatcher = LiveToolDispatcher(
            engine=engine,
            brain=brain,
            emit=emit,
            tool_names={"write_file"},
        )
        await dispatcher._dispatch(
            EngineEvent(
                kind="tool_call",
                call_id="invalid-1",
                name="write_file",
                arguments={"path": "C:/temp/file.txt"},
            )
        )
        assert executed == []
        assert not any(item["type"] == "agent.confirm" for item in emitted)
        assert len(engine.results) == 1
        assert engine.results[0]["ok"] is False
        assert "Missing required arguments: content" in engine.results[0]["result"]
        await dispatcher.stop()

    asyncio.run(go())
