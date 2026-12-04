"""MyAgent agent server.

One WebSocket (/ws) carries events to the UI and commands from it.
Run with:  python run.py
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import random
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect

from . import __version__, events
from .brain import Brain
from .computer import ControlPolicy
from .computer.backend import default_backend
from .computer.service import ComputerService
from .computer.vision import VisionModel
from .config import settings
from .providers import create_llm
from .memory import ShortMemory
from .performance import PerformanceMiddleware, PerformanceMonitor
from .prefs import Prefs
from .permissions import CapabilityPermissions
from .resources import ResourcePermissions
from .router import Intent, route
from .safety import ActionGuard, ActionLog, ConfirmationBroker, SafetyError
from .store import Store
from .timer import PomodoroConfig, TimerService
from .tools import Toolbox
from .voice import Voice
from .web_security import AGENT_SUBPROTOCOL, is_valid_agent_session
from .engine import PipelineEngine
from .gemini_live import GeminiLiveEngine
from .gemini_live_support import api_key_from_environment
from .live_tools import LiveToolDispatcher, build_live_tool_declarations

log = logging.getLogger("myagent")


DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class Hub:
    """Keeps every connected window (main app + floating companion) in sync."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def broadcast(self, evt: dict) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(evt)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


hub = Hub()
db_file = DATA_DIR / "myagent.db"
if not db_file.exists() and (DATA_DIR / "mimo.db").exists():
    import shutil
    try:
        shutil.copy2(DATA_DIR / "mimo.db", db_file)
    except Exception:
        pass
store = Store(db_file if (db_file.exists() or not (DATA_DIR / "mimo.db").exists()) else (DATA_DIR / "mimo.db"))
timers = TimerService(hub.broadcast, store)
llm = create_llm(settings)
broker = ConfirmationBroker()
action_guard = ActionGuard()
resource_permissions = ResourcePermissions(DATA_DIR / "resource_permissions.json")
capability_permissions = CapabilityPermissions(DATA_DIR / "capability_permissions.json")
action_log = ActionLog(DATA_DIR / "actions.log")
computer_policy = ControlPolicy(DATA_DIR / "computer_control.json")  # OFF until the user turns it on
computer = ComputerService(
    computer_policy, default_backend(), VisionModel(settings.ollama_url, settings.vision_model),
    screens_dir=DATA_DIR / "screens", emit=lambda e: emit(e),
)
toolbox = Toolbox(timers, emit=lambda e: emit(e), resources=resource_permissions, computer=computer)


async def emit(evt: dict) -> None:
    """Broadcast an event, and let MyAgent say its replies out loud."""
    if evt["type"] == "agent.status" and evt["payload"]["state"] == "idle" and voice.is_speaking:
        return  # the voice sends "idle" itself when it finishes talking
    await hub.broadcast(evt)
    if evt["type"] == "agent.message":
        voice.say(evt["payload"]["text"])


memory = ShortMemory(DATA_DIR / "session.json")  # wiped at every start
brain = Brain(llm, toolbox, emit, broker, action_log,
              settings.max_steps, settings.confirm_timeout_s, settings.user_name, memory=memory,
              permissions=capability_permissions, action_guard=action_guard)
voice = Voice(emit=hub.broadcast, on_text=lambda text: handle_say(text, spoken=True),
              is_busy=lambda: brain.busy, user_name=settings.user_name)
engine = PipelineEngine(llm=llm, voice=voice, brain=brain,
                        on_text=lambda text: handle_say(text, spoken=True))
local_engine = engine
engine_name = "local"
live_tool_dispatcher: LiveToolDispatcher | None = None
local_engine_started = False
engine_status = events.engine_status("local", "local", data_shared=False)
prefs = Prefs(DATA_DIR / "prefs.json")
voice.wake_enabled = prefs.values["wake_word"]
voice.speak_replies = prefs.values["speak_replies"]


def prefs_event() -> dict:
    return events.event("prefs", **prefs.values)


def capability_permissions_event() -> dict:
    return events.capability_permissions(capability_permissions.public_state())


def action_log_event() -> dict:
    return events.action_log(action_log.recent())


async def emit_live(evt: dict) -> None:
    """Deliver Gemini events to clients without routing output to local Piper."""
    await hub.broadcast(evt)


async def stop_live_tool_dispatcher() -> None:
    global live_tool_dispatcher
    current, live_tool_dispatcher = live_tool_dispatcher, None
    if current is not None:
        await current.stop()


async def publish_engine_status(
    selected_engine: str,
    state: str,
    *,
    data_shared: bool,
    audio_streaming: bool = False,
    key_present: bool | None = None,
    model: str | None = None,
    reason: str | None = None,
) -> None:
    global engine_status
    if key_present is None:
        key_present = bool(engine_status.get("payload", {}).get("key_present", False))
    engine_status = events.engine_status(
        selected_engine, state, data_shared=data_shared,
        audio_streaming=audio_streaming, key_present=key_present,
        model=model, reason=reason,
    )
    await hub.broadcast(engine_status)


async def _pause_local_voice() -> None:
    voice.set_wake(False)
    if hasattr(voice, "wait_for_wake_shutdown"):
        await voice.wait_for_wake_shutdown()
    if voice._watch and not voice._watch.done():
        voice._watch.cancel()
        await asyncio.gather(voice._watch, return_exceptions=True)
    if hasattr(voice, "stop_live_listening"):
        await voice.stop_live_listening(end_conversation=True)
    if voice.ears and voice.ears.recording:
        await asyncio.to_thread(voice.ears.stop)
    if hasattr(voice, "interrupt_live_audio"):
        await voice.interrupt_live_audio()
    voice.conversation = False
    voice.stop_speaking()


def _fallback_message(reason: str) -> str:
    return {
        "no_key": "Gemini Live is unavailable: GEMINI_API_KEY is missing; staying on the local engine.",
        "permission_not_granted": "Gemini Live text sharing is disabled in Settings → Permissions; staying on the local engine.",
        "rejected_key": "Gemini Live rejected the API key; staying on the local engine.",
        "quota": "Gemini Live quota is exhausted; staying on the local engine.",
        "network": "Gemini Live could not connect to the network; staying on the local engine.",
        "unknown_model": "The configured Gemini Live model is unavailable; staying on the local engine.",
        "panic": "PANIC is active; clear it before starting a voice engine.",
        "unavailable": "Gemini Live is unavailable; staying on the local engine.",
    }.get(reason, "Gemini Live is unavailable; staying on the local engine.")


async def _activate_local(*, fallback_reason: str | None = None) -> None:
    global engine, engine_name, local_engine_started
    engine = local_engine
    engine_name = "local"
    voice.live_audio_allowed = False
    if hasattr(voice, "set_live_engine"):
        voice.set_live_engine(None)
    if hasattr(voice, "interrupt_live_audio"):
        await voice.interrupt_live_audio()
    voice.wake_enabled = bool(prefs.values["wake_word"])
    voice.speak_replies = bool(prefs.values["speak_replies"])
    if not local_engine_started:
        await local_engine.start()
        local_engine_started = True
    else:
        voice.set_wake(voice.wake_enabled)
    state = "fallback" if fallback_reason else "local"
    await publish_engine_status(
        "local", state, data_shared=False,
        key_present=bool(api_key_from_environment()), reason=fallback_reason,
    )
    if fallback_reason:
        await hub.broadcast(events.status("idle"))
        await hub.broadcast(events.error(_fallback_message(fallback_reason)))


async def select_voice_engine(selection: str, *, force: bool = False) -> None:
    """Select the configured engine, explicitly reporting every fallback."""
    global engine, engine_name, live_tool_dispatcher
    if hasattr(voice, "bind_loop"):
        voice.bind_loop()
    if selection not in {"local", "gemini_live"}:
        await hub.broadcast(events.error("Unknown voice engine. Choose local or gemini_live."))
        return

    if prefs.values["panic_active"]:
        engine = local_engine
        engine_name = "local"
        voice.live_audio_allowed = False
        voice.set_live_engine(None)
        voice.set_wake(False)
        await publish_engine_status(
            "local", "fallback", data_shared=False, reason="panic",
        )
        return

    if selection == "local":
        if engine_name == "gemini_live":
            current = engine
            await stop_live_tool_dispatcher()
            await _pause_local_voice()
            await current.stop()
            await publish_engine_status(
                "gemini_live", "closed", data_shared=False,
                model=getattr(current, "model", None),
            )
        await _activate_local()
        return

    if engine_name == "gemini_live" and getattr(engine, "available", False) and not force:
        return

    if engine_name == "gemini_live":
        current = engine
        await stop_live_tool_dispatcher()
        await _pause_local_voice()
        await current.stop()
        await publish_engine_status(
            "gemini_live", "closed", data_shared=False,
            model=getattr(current, "model", None),
        )
        if hasattr(voice, "set_live_engine"):
            voice.set_live_engine(None)
        engine = local_engine
        engine_name = "local"

    key_present = bool(api_key_from_environment())
    if not key_present:
        await _activate_local(fallback_reason="no_key")
        return
    if not capability_permissions.allows("gemini_text"):
        await _activate_local(fallback_reason="permission_not_granted")
        return

    if brain.busy:
        await brain.cancel()
    await _pause_local_voice()
    await publish_engine_status(
        "gemini_live", "connecting", data_shared=False, key_present=key_present,
    )

    holder: dict[str, Any] = {}

    async def unavailable(reason: str) -> None:
        failed_engine = holder.get("engine")
        if engine is failed_engine:
            current = engine
            await stop_live_tool_dispatcher()
            await _pause_local_voice()
            await current.stop()
            await publish_engine_status(
                "gemini_live", "closed", data_shared=False,
                model=getattr(current, "model", None),
            )
            await _activate_local(fallback_reason=reason)

    async def audio_state(streaming: bool) -> None:
        if engine is candidate and engine_name == "gemini_live" and candidate.available:
            await publish_engine_status(
                "gemini_live", "connected", data_shared=True,
                audio_streaming=streaming, model=candidate.model,
            )

    declarations = build_live_tool_declarations(toolbox, capability_permissions)
    live_system_instruction = (
        brain.system_prompt(include_computer=False, include_resource_paths=False)
        + "\n\nGemini Live may use only the function declarations enabled for this session. "
        "Local file listing/reading and all computer-control tools are not available in Gemini Live; "
        "never request them or claim to have used them. An Outcome=ask response with "
        "will_continue=true is still pending; do not claim completion until the final outcome arrives."
    )
    candidate = GeminiLiveEngine(
        emit=emit_live,
        selected=True,
        model=prefs.values["gemini_live_model"],
        tool_declarations=declarations,
        system_instruction=live_system_instruction,
        on_unavailable=unavailable,
        on_audio=voice.play_live_audio,
        on_interruption=voice.interrupt_live_audio,
        on_input_complete=voice.stop_live_listening,
        on_turn_complete=voice.live_turn_complete,
    )
    holder["engine"] = candidate
    await candidate.start()
    if candidate.available:
        engine = candidate
        engine_name = "gemini_live"
        voice.live_audio_allowed = capability_permissions.allows("gemini_audio")
        voice.set_live_engine(candidate, audio_state)
        voice.wake_enabled = bool(prefs.values["wake_word"])
        voice.speak_replies = bool(prefs.values["speak_replies"])
        voice.set_wake(voice.wake_enabled)
        if declarations:
            live_tool_dispatcher = LiveToolDispatcher(
                engine=candidate,
                brain=brain,
                emit=emit,
                tool_names={declaration["name"] for declaration in declarations},
            )
            live_tool_dispatcher.start()
        else:
            live_tool_dispatcher = None
        await publish_engine_status(
            "gemini_live", "connected", data_shared=True, model=candidate.model,
        )
        return

    reason = candidate.unavailable_reason or "unavailable"
    await candidate.stop()
    await _activate_local(fallback_reason=reason)


async def trigger_panic() -> None:
    """Latch the emergency stop, halt actions/audio, and close Live immediately."""
    global engine, engine_name, local_engine_started
    persisted = prefs.set_panic_active(True)
    await stop_live_tool_dispatcher()
    broker.cancel_all()
    await computer.emergency_stop()
    await brain.cancel()
    voice.set_wake(False)

    if engine_name == "gemini_live":
        current = engine
        engine = local_engine
        engine_name = "local"
        voice.live_audio_allowed = False
        voice.set_live_engine(None)
        await current.stop()
        await publish_engine_status(
            "gemini_live", "closed", data_shared=False, audio_streaming=False,
            key_present=bool(api_key_from_environment()),
            model=getattr(current, "model", None), reason="panic",
        )
    await voice.panic_stop()
    engine = local_engine
    engine_name = "local"
    local_engine_started = False
    voice.set_live_engine(None)
    await publish_engine_status(
        "local", "fallback", data_shared=False,
        key_present=bool(api_key_from_environment()), reason="panic",
    )
    await hub.broadcast(computer_state_event())
    await hub.broadcast(prefs_event())
    await hub.broadcast(events.message("PANIC stop active. Audio, Live session, and running actions were stopped."))
    if not persisted:
        await hub.broadcast(events.error("PANIC is active for this run but could not be saved; restart safety is not guaranteed."))


def computer_state_event() -> dict:
    return events.event("computer.state", **computer_policy.state(), backend=computer.backend.name,
                        windows=computer.backend.can_inspect_windows,
                        vision=bool(computer.vision and computer.vision.enabled))


def resource_permissions_event() -> dict:
    return events.event("resource.permissions", grants=resource_permissions.list())


async def features() -> dict[str, bool]:
    """What actually works right now. The UI labels the rest "coming soon"."""
    import importlib.util

    return {"timer": True, "router": True, **voice.features(), "llm": await llm.available(),
            "vision": computer.vision.enabled if computer.vision else False,
            "computer": True,
            "computer_control": importlib.util.find_spec("pyautogui") is not None}


@asynccontextmanager
async def lifespan(_: FastAPI):
    log.info("MyAgent agent %s ready on ws://127.0.0.1:8765/ws", __version__)
    log.info("LLM: %s (%s) · tools: %s", getattr(llm, "model", settings.model),
             "ready" if await llm.available() else "NOT available or not configured",
             ", ".join(toolbox.tools))
    await select_voice_engine(prefs.values["voice_engine"])
    if voice.wake and voice.wake_enabled:
        log.info('Say "Hey MyAgent" any time (wake word on)')
    yield
    if engine_name == "gemini_live":
        current = engine
        await stop_live_tool_dispatcher()
        await _pause_local_voice()
        await current.stop()
        await publish_engine_status(
            "gemini_live", "closed", data_shared=False,
            model=getattr(current, "model", None),
        )
    elif local_engine_started:
        await engine.stop()
    await timers.stop()


app = FastAPI(title="MyAgent agent", version=__version__, lifespan=lifespan)
app.add_middleware(PerformanceMiddleware)


@app.get("/health")
async def health() -> dict:
    return {"ok": True, "version": __version__, "features": await features()}


@app.post("/panic")
async def panic_endpoint(request: Request) -> dict[str, bool]:
    expected = os.environ.get("MYAGENT_LOCAL_TOKEN", "")
    supplied = request.headers.get("x-myagent-local-token", "")
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")
    await trigger_panic()
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    token = os.environ.get("MYAGENT_LOCAL_TOKEN", "")
    offered = list(ws.scope.get("subprotocols") or [])
    if not is_valid_agent_session(offered, token):
        log.warning("rejected an unauthenticated WebSocket client")
        await ws.close(code=1008, reason="Unauthorized MyAgent session")
        return
    await ws.accept(subprotocol=AGENT_SUBPROTOCOL)
    hub.clients.add(ws)
    await ws.send_json(events.hello(__version__, await features()))
    await ws.send_json(timers.state_event())
    await ws.send_json(events.event("stats", **store.stats()))
    await ws.send_json(prefs_event())
    await ws.send_json(resource_permissions_event())
    await ws.send_json(capability_permissions_event())
    await ws.send_json(action_log_event())
    await ws.send_json(computer_state_event())
    await ws.send_json(engine_status)
    await ws.send_json(events.status("working" if brain.busy else "idle"))
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
                if msg.get("type") == "cmd":
                    p = msg.get("payload") or {}
                    await handle(p.get("name", ""), p.get("args") or {})
            except Exception as exc:  # one bad command must never kill the connection
                log.exception("command failed")
                await ws.send_json(events.error(str(exc)))
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)


# ---------------------------------------------------------------- commands

async def handle(name: str, args: dict) -> None:
    if name == "say":
        await _handle(name, args)
        return

    performance = PerformanceMonitor()
    performance.start()
    outcome = "completed"
    try:
        with performance.measure(f"Command: {name}"):
            await _handle(name, args)
    except BaseException as exc:
        outcome = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
        raise
    finally:
        performance.finish(outcome)


async def _handle(name: str, args: dict) -> None:
    if name == "say":
        voice.end_conversation()  # typing ends hands-free conversation mode
        if engine_name == "gemini_live":
            await voice.stop_live_listening(end_conversation=True)
        await engine.send_text(str(args.get("text", "")))
    elif name in ("timer.start", "pomodoro.start", "timer.pause", "timer.resume", "timer.stop", "timer.skip"):
        await run_intent(Intent(name, args), speak=False)
    elif name == "voice.start":
        if engine_name == "gemini_live" and not capability_permissions.allows("gemini_audio"):
            await hub.broadcast(events.error(
                "Microphone audio sharing with Gemini is disabled in Settings → Permissions."
            ))
            return
        problem = await voice.start_listening()
        if problem:
            await hub.broadcast(events.message(problem, tone="confused"))
    elif name == "voice.stop":
        await voice.stop_listening()
    elif name == "resources.list":
        await hub.broadcast(resource_permissions_event())
    elif name == "capability.permissions.list":
        await hub.broadcast(capability_permissions_event())
    elif name == "capability.permissions.set":
        capability, enabled = str(args.get("capability", "")), args.get("enabled")
        if not capability_permissions.set(capability, enabled):
            await hub.broadcast(events.error("Unknown capability permission or invalid value."))
            return
        await hub.broadcast(capability_permissions_event())
        if capability == "gemini_audio":
            voice.live_audio_allowed = enabled
            if not enabled and engine_name == "gemini_live":
                await voice.stop_live_listening(end_conversation=True)
        if capability == "gemini_text" and (
            prefs.values["voice_engine"] == "gemini_live" or engine_name == "gemini_live"
        ):
            await select_voice_engine("gemini_live", force=True)
        elif engine_name == "gemini_live" and capability != "gemini_audio":
            await select_voice_engine("gemini_live", force=True)
    elif name == "action.log.list":
        await hub.broadcast(action_log_event())
    elif name == "resources.grant":
        grant = resource_permissions.grant(
            str(args.get("path", "")),
            read=args.get("read", True),
            write=args.get("write", False),
        )
        await hub.broadcast(resource_permissions_event())
        await hub.broadcast(events.message(
            "Folder access updated. New folders start with read-only permission.",
            tone="happy",
        ))
        if engine_name == "gemini_live":
            await select_voice_engine("gemini_live", force=True)
    elif name == "resources.update":
        path = str(args.get("path", ""))
        resource_permissions.update(path, read=args.get("read"), write=args.get("write"))
        await hub.broadcast(resource_permissions_event())
        if engine_name == "gemini_live":
            await select_voice_engine("gemini_live", force=True)
    elif name == "resources.revoke":
        resource_permissions.revoke(str(args.get("path", "")))
        await hub.broadcast(resource_permissions_event())
        if engine_name == "gemini_live":
            await select_voice_engine("gemini_live", force=True)
    elif name == "computer.set_mode":
        mode = str(args.get("mode", "off"))
        if mode not in {"off", "assisted", "trusted"}:
            await hub.broadcast(events.error(f"Unknown computer-control mode: {mode}"))
            return
        await computer.set_mode(mode, float(args.get("minutes") or 30))
        if mode == "off":
            await brain.cancel()
    elif name == "computer.stop":
        # Emergency stop: block every further action first, then cancel whatever is running.
        await computer.emergency_stop()
        await engine.interrupt()
        await brain.cancel()
        await hub.broadcast(events.message("Emergency stop. I've stopped controlling the computer.", tone="neutral"))
    elif name == "panic":
        await trigger_panic()
    elif name == "panic.reset":
        if not prefs.set_panic_active(False):
            await hub.broadcast(events.error("Could not save PANIC reset; it remains active."))
            return
        await hub.broadcast(prefs_event())
        voice.wake_enabled = bool(prefs.values["wake_word"])
        if engine_name == "local":
            await select_voice_engine("local")
        else:
            voice.set_wake(voice.wake_enabled)
        await hub.broadcast(events.message("PANIC cleared. No Live session was started; select an engine when ready."))
    elif name == "computer.status":
        await hub.broadcast(computer_state_event())
    elif name == "prefs.set":
        key, value = str(args.get("key", "")), args.get("value")
        if not prefs.set(key, value):
            await hub.broadcast(events.error(f"Unknown or invalid setting: {key}"))
            return
        if key == "voice_engine":
            await select_voice_engine(value)
        elif key == "gemini_live_model" and engine_name == "gemini_live":
            await select_voice_engine("gemini_live", force=True)
        elif key == "wake_word":
            voice.set_wake(value)
        elif key == "speak_replies":
            voice.speak_replies = value
            if not value:
                voice.stop_speaking()
                if engine_name == "gemini_live":
                    await voice.stop_live_listening(end_conversation=True)
                    await voice.interrupt_live_audio()
                    voice.set_wake(bool(prefs.values["wake_word"]))
        await hub.broadcast(prefs_event())
    elif name == "voice.hush":
        await engine.interrupt()
        if engine_name == "gemini_live":
            if live_tool_dispatcher is not None:
                await live_tool_dispatcher.cancel_pending()
            await voice.hush_live_audio()
            await voice.stop_live_listening(end_conversation=True)
            voice.set_wake(bool(prefs.values["wake_word"]))
    elif name == "agent.cancel":
        await engine.interrupt()
        if engine_name == "gemini_live":
            if live_tool_dispatcher is not None:
                await live_tool_dispatcher.cancel_pending()
            await voice.hush_live_audio()
            await voice.stop_live_listening(end_conversation=True)
            voice.set_wake(bool(prefs.values["wake_word"]))
        if not await brain.cancel():
            await hub.broadcast(events.status("idle"))
    elif name == "game.result":
        # A game finished in the UI: reward the player (wins and draws only).
        outcome, game = str(args.get("outcome")), GAME_NAMES.get(str(args.get("game")), "a game")
        memory.note({"win": f"{settings.user_name} beat MyAgent at {game}", "lose": f"MyAgent beat {settings.user_name} at {game}",
                     "draw": f"{game} ended in a draw"}.get(outcome, f"finished {game}"))
        coins = {"win": GAME_COINS_WIN, "draw": GAME_COINS_DRAW}.get(outcome, 0)
        if coins:
            store.add_coins(coins)
            await hub.broadcast(events.event("stats", **store.stats()))
    elif name == "confirm.reply":
        if not broker.answer(
            str(args.get("request_id", "")),
            args.get("approved") is True,
            fingerprint=str(args.get("fingerprint", "")),
            approval_token=args.get("approval_token"),
        ):
            await hub.broadcast(events.error("That question already expired."))
    else:
        await hub.broadcast(events.error(f"Unknown command: {name}"))


STOP_WORDS = {"stop", "cancel", "never mind", "nevermind", "stop it"}
GAME_COINS_WIN = 5
GAME_COINS_DRAW = 2


async def handle_say(text: str, spoken: bool = False) -> None:
    text = text.strip()
    if not text:
        return
    performance = PerformanceMonitor()
    performance.start()
    delegated = False
    outcome = "completed"
    try:
        if text.lower().strip(" .!") in STOP_WORDS and brain.busy:
            with performance.measure("Workflow cancellation"):
                await brain.cancel()
            return
        await hub.broadcast(events.event("agent.transcript", text=text, final=True))
        with performance.measure("Intent routing"):
            intent = route(text)
        if intent:
            with performance.measure(f"Quick command: {intent.name}"):
                reply = await run_intent(intent, speak=True, assistant_request=True)
            if intent.name != "memory.clear":
                memory.add(text, " ".join(x for x in (_did(intent), reply) if x))
            return
        # Not a fast-path command: hand it to the LLM brain.
        if brain.busy:
            await emit(events.message("I'm still on the last thing! Say “stop” to cancel it.", tone="confused"))
            return
        brain.start(text, performance)
        delegated = True
    except BaseException as exc:
        outcome = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
        raise
    finally:
        if not delegated:
            performance.finish(outcome)


GAME_NAMES = {"tictactoe": "tic-tac-toe", "rps": "rock-paper-scissors", "memory": "memory match"}


def _did(intent: Intent) -> str:
    """What a quick command did, in brackets, so the LLM knows later."""
    a = intent.args
    return {"music.play": f"[played “{a.get('query')}” on YouTube]",
            "website.open": f"[opened {a.get('url')}]",
            "app.open": f"[opened {a.get('app')} application]",
            "game.open": f"[opened {GAME_NAMES.get(a.get('game'), 'a game')}]",
            "pomodoro.start": "[started a Pomodoro]",
            "timer.start": f"[started a {a.get('minutes')}-minute timer]"}.get(intent.name, "")


async def run_intent(intent: Intent, speak: bool, *, assistant_request: bool = False) -> str | None:
    a = intent.args
    reply: str | None = None
    tone = "happy"

    if assistant_request:
        capability = {
            "website.open": "web_access",
            "app.open": "desktop_apps",
            "music.play": "media",
            "game.open": "games",
            "timer.start": "timers",
            "pomodoro.start": "timers",
            "timer.pause": "timers",
            "timer.resume": "timers",
            "timer.stop": "timers",
            "timer.skip": "timers",
            "timer.query": "timers",
        }.get(intent.name)
        if capability:
            try:
                capability_permissions.require(capability)
                action_guard.check_and_record(intent.name, a)
            except SafetyError as exc:
                action_log.write(intent.name, a, False, str(exc), outcome="failed")
                await hub.broadcast(action_log_event())
                await hub.broadcast(events.message(f"I didn't do that: {exc}", tone="confused"))
                return str(exc)

    if intent.name == "memory.clear":
        memory.clear()
        reply, tone = random.choice(["Clean slate! What's up?", "Okay, forgotten. Fresh start."]), "neutral"
    elif intent.name == "greet":
        # first hello of the session vs. "hey myagent" in the middle of a conversation
        reply = random.choice([f"Hey {settings.user_name}!", f"Hi {settings.user_name}!",
                               f"{settings.user_name}! I was just thinking about you."] if not memory.messages
                              else ["I'm here.", "Yes?", "Mm-hm?", "Listening!"])
    elif intent.name == "website.open":
        try:
            reply = await toolbox.open_website({"url": a["url"]})
        except (SafetyError, OSError) as exc:
            reply, tone = f"I couldn't open that website: {exc}", "confused"
    elif intent.name == "app.open":
        try:
            reply = await toolbox.open_app({"app": a["app"]})
        except (SafetyError, OSError) as exc:
            label = str(a.get("app", "application")).replace("_", " ")
            reply, tone = f"I couldn't open {label}: {exc}", "confused"
    elif intent.name == "music.play":
        result = await toolbox.play_youtube({"query": a["query"]})
        reply = random.choice(["Ooh, good choice!", "Coming right up!", "Let's dance!"]) if result.startswith("Playing") \
            else "I opened the YouTube results for you."
    elif intent.name == "game.open":
        await toolbox.start_game({"game": a["game"]})
        reply = {"tictactoe": "Tic-tac-toe! You're X. Good luck, you'll need it.",
                 "rps": "Rock, paper, scissors! Best of three?",
                 "memory": "Memory match! Find all the pairs."}[a["game"]]
    elif intent.name == "pomodoro.start":
        cfg = PomodoroConfig(
            focus_min=float(a.get("focus_min") or 25),
            short_min=float(a.get("short_min") or 5),
            long_min=float(a.get("long_min") or 15),
        )
        await timers.start_pomodoro(cfg)
        reply = random.choice([
            f"{cfg.focus_min:g} minutes of focus? Let's do this!",
            f"Glasses on. {cfg.focus_min:g} minutes, starting now.",
        ])
    elif intent.name == "timer.start":
        minutes = float(a.get("minutes") or 0)
        if minutes <= 0:
            reply, tone = "How long should the timer be?", "confused"
        else:
            await timers.start_timer(minutes, a.get("label"))
            reply = f"Timer set for {_human(minutes * 60)}."
    elif intent.name == "timer.pause":
        ok = await timers.pause()
        reply, tone = ("Paused. I'll wait right here.", "neutral") if ok else ("There's no running timer.", "confused")
    elif intent.name == "timer.resume":
        ok = await timers.resume()
        reply, tone = ("And we're back!", "happy") if ok else ("There's nothing paused.", "confused")
    elif intent.name == "timer.stop":
        ok = await timers.stop()
        reply, tone = ("Timer stopped.", "neutral") if ok else ("There's no timer to stop.", "confused")
    elif intent.name == "timer.skip":
        ok = await timers.skip()
        reply, tone = ("Skipped to the next part.", "neutral") if ok else ("There's nothing to skip.", "confused")
    elif intent.name == "timer.query":
        left = timers.remaining()
        reply, tone = (f"{_human(left)} left.", "neutral") if left is not None else ("No timer is running.", "neutral")

    if assistant_request and capability:
        failed = bool(reply and reply.startswith("I couldn't"))
        action_log.write(
            intent.name,
            a,
            False,
            reply or "No result was returned.",
            outcome="failed" if failed else "unverified",
        )
        await hub.broadcast(action_log_event())

    if speak and reply:
        await emit(events.message(reply, tone=tone))
    return reply


def _human(seconds: float) -> str:
    s = int(round(seconds))
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h > 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m > 1 else ''}")
    if s and not h:
        parts.append(f"{s} second{'s' if s > 1 else ''}")
    return " ".join(parts) or "0 seconds"
