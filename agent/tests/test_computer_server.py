"""WebSocket-level test: the UI can switch computer control on and off, and the emergency stop works."""
import pytest
from fastapi.testclient import TestClient

from myagent_agent import server

TOKEN = "t" * 40


def drain(ws, until):
    for _ in range(40):
        evt = ws.receive_json()
        if evt["type"] == until:
            return evt
    raise AssertionError(f"never saw {until}")


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("MYAGENT_LOCAL_TOKEN", TOKEN)
    monkeypatch.setattr(server.computer_policy, "path", tmp_path / "cc.json")
    server.computer_policy.mode = server.computer_policy.mode.OFF
    server.computer_policy.stopped = False
    with TestClient(server.app) as c:
        yield c
    server.computer_policy.mode = server.computer_policy.mode.OFF


def connect(client):
    return client.websocket_connect("/ws", subprotocols=["myagent.v1", f"myagent-auth.{TOKEN}"])


def test_computer_control_is_off_on_connect_and_can_be_switched(client):
    with connect(client) as ws:
        assert drain(ws, "computer.state")["payload"]["mode"] == "off"
        ws.send_json({"type": "cmd", "payload": {"name": "computer.set_mode", "args": {"mode": "assisted"}}})
        assert drain(ws, "computer.state")["payload"]["mode"] == "assisted"
        assert server.toolbox.computer_enabled() is True
        assert any(s["function"]["name"] == "type_text" for s in server.toolbox.schemas())
        ws.send_json({"type": "cmd", "payload": {"name": "computer.set_mode", "args": {"mode": "bogus"}}})
        assert "Unknown computer-control mode" in drain(ws, "error")["payload"]["message"]


def test_emergency_stop_over_the_socket_hides_tools_and_blocks_actions(client):
    with connect(client) as ws:
        drain(ws, "computer.state")
        ws.send_json({"type": "cmd", "payload": {"name": "computer.set_mode", "args": {"mode": "trusted", "minutes": 10}}})
        state = drain(ws, "computer.state")["payload"]
        assert state["mode"] == "trusted" and 0 < state["trusted_seconds_left"] <= 600
        ws.send_json({"type": "cmd", "payload": {"name": "computer.stop", "args": {}}})
        stopped = drain(ws, "computer.state")["payload"]
        assert stopped["stopped"] is True and stopped["mode"] == "assisted"
        assert server.toolbox.computer_enabled() is False
        assert not any(s["function"]["name"] == "type_text" for s in server.toolbox.schemas())


def test_unauthenticated_clients_cannot_control_the_computer(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws", subprotocols=["myagent.v1", "myagent-auth.wrong"]):
            pass
