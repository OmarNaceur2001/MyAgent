# Live Engine Integration Plan

## Scope and constraints

This plan adds Gemini Live as an optional conversation engine while preserving the
current local Whisper -> Ollama -> Piper pipeline as the default. It is based on:

- `docs/main/skills/gemini-live-api-dev.md`
- the Mark-LVII reference in `../Mark-LVII-extracted/Mark-LVII-main`
- this repository's `agent/myagent_agent/voice.py`, `tools.py`, `brain.py`,
  `server.py`, `events.py`, `config.py`, and `providers.py`

This plan uses **Gemini 3.8 Live semantics only**:

- the configured model is `gemini-3.8-live` (legacy 3.8 Live protocol names and
  behavior are retained);
- no `thinking_level`, `thinking_config`, or `thinking_budget`;
- no affective-dialog configuration;
- input and output audio transcription are enabled;
- Gemini owns real-time streaming audio, barge-in, server VAD, model audio
  output, and Live tool calls;
- Gemini 4-only fields such as `interaction_status` are not required in this
  plan.

No implementation is part of this document.

## 1. Engine interface

### Existing pipeline

The existing pipeline has no shared Engine abstraction: `server.py` owns
`Voice`, `Brain`, and `OllamaLLM`, and `Voice` separately owns faster-Whisper
and Piper.

The implementation phase should add a small engine layer without moving the
existing safety or confirmation logic out of `Toolbox`, `Brain`, or
`ConfirmationBroker`.

```python
class Engine(Protocol):
    caps: dict

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def send_audio(self, pcm16k_mono: bytes) -> None: ...
    async def send_text(self, text: str) -> None: ...
    async def send_tool_result(
        self,
        *,
        call_id: str,
        name: str,
        result: str,
        ok: bool,
    ) -> None: ...
    async def interrupt(self) -> None: ...
    def receive(self) -> AsyncIterator[EngineEvent]: ...
```

The protocol should return engine-neutral events:

- `EngineEvent.audio(pcm24k_mono)`
- `EngineEvent.input_transcript(text, final)`
- `EngineEvent.output_transcript(text, final)`
- `EngineEvent.interrupted()`
- `EngineEvent.tool_call(call_id, name, arguments, behavior)`
- `EngineEvent.turn_complete()`
- `EngineEvent.error(message)`

This matches the Mark-LVII reference pattern, where the app receives a stable
event stream instead of SDK objects. Keep the existing UI-facing JSON event
builder separate from `EngineEvent`; the adapter translates one into the other.

### PipelineEngine

Wrap the current implementation rather than rewriting it:

- `start()` initializes the existing `Voice`/wake listener and does not eagerly
  replace Whisper or Piper;
- `send_audio()` feeds the existing push-to-talk/follow-up recording path;
- `send_text()` calls `handle_say()` or its equivalent and does not call Ollama
  a second time;
- `receive()` normalizes existing voice and brain callbacks into
  `EngineEvent`;
- `send_tool_result()` is not needed by the pipeline's tool loop, but the method
  must exist for protocol parity;
- `interrupt()` stops Piper playback and, for pipeline mode, clears only audio
  because it cannot barge into server-side generation.

`caps` for pipeline mode should report:

```python
{
    "audio_in": True,
    "audio_out": True,
    "barge_in": False,
    "native_tools": True,
    "non_blocking_tools": False,
    "input_transcription": True,
    "output_transcription": True,
}
```

Native tools remain Ollama/OpenAI-compatible tool-call data. There is no Gemini
behavior field in pipeline mode.

### GeminiLiveEngine

Add `agent/myagent_agent/gemini_live.py` with one lifecycle-managed SDK session.
It should:

1. create a `google.genai` client with `http_options={"api_version":"v1beta"}`;
2. connect to `settings.gemini_live_model` with `response_modalities=["AUDIO"]`;
3. enable:

   ```python
   input_audio_transcription=types.AudioTranscriptionConfig()
   output_audio_transcription=types.AudioTranscriptionConfig()
   ```

4. use the current 16 kHz mono PCM microphone format;
5. send audio with `send_realtime_input(audio=types.Blob(...))`;
6. send text with `send_realtime_input(text=...)`;
7. receive audio, input/output transcription, interruption, turn completion,
   and function-call parts;
8. process every model-turn part in an event before mutating playback state;
9. clear/stop playback on `interrupted=True`;
10. expose a close and reconnection lifecycle.

Do not set `thinking_level`, `thinking_config`, `thinking_budget`, or affective
dialog fields. Do not enable the Gemini Live translate model or use
`gemini-3.5-transcribe-live` as the conversation engine.

### Phase 3a event mapping and deferred events

The current MyAgent event contract can carry the phase 3a updates without new
event types:

- input transcription (interim and final) uses `agent.transcript` with its
  existing `final` boolean;
- output transcription uses `agent.message` once the Live turn completes;
- listening, thinking, speaking, and failure state use `agent.status`;
- classified failures use the existing `error` event;
- PCM output is delivered to the engine's audio callback, not over WebSocket.

The additive `engine.status` event is defined in phase 3b to expose selection,
fallback, closure, and whether a Gemini session is sharing conversation text.
`live.interrupted` remains deferred; callers can use
`EngineEvent(kind="interrupted")` until a dedicated UI event is implemented.

The session system instruction should be assembled once from the same
`SYSTEM_PROMPT` and resource/computer-control context used by `Brain`, so
pipeline and Gemini modes receive the same operating rules. Gemini function
declarations should come from `Toolbox.schemas()` and dynamic computer-control
gating, not a separate hard-coded tool list.

## 2. Registry-to-Gemini tool mapping

`Toolbox.tools` is the source of truth. `Toolbox.schemas()` currently filters
computer tools and returns OpenAI-compatible wrappers:

```json
{
  "type": "function",
  "function": {
    "name": "...",
    "description": "...",
    "parameters": {"type": "object", "...": "..."}
  }
}
```

The adapter should transform each enabled `Tool` to one Gemini declaration:

```python
types.FunctionDeclaration(
    name=tool.name,
    description=tool.description,
    parameters_json_schema=tool.parameters,
    behavior=behavior,
)
```

Keep JSON Schema object shape, required fields, enums, and descriptions. Do not
rename or duplicate tool names. Rebuild declarations when permissions or
resource grants are updated; reconnect with the rebuilt system instruction and
declaration set.

### Behavior policy

For 3.8 Live, `behavior="BLOCKING"` means the function call should hold the
model turn until MyAgent sends a function response. `behavior="NON_BLOCKING"`
allows MyAgent to execute asynchronously and lets the model continue/finish
other live content while it waits.

Use `BLOCKING` for correctness-sensitive operations:

| Tool class | Behavior | Reason |
|---|---|---|
| Unknown future tools | `BLOCKING` | safer default until behavior is deliberately reviewed |
| `focus_window` (if added) | `BLOCKING` | later computer actions depend on which window is active |

Use `NON_BLOCKING` only for short, read-only, or low-risk operations that do not
make later calls depend on their result:

| Tool class | Behavior | Reason |
|---|---|---|
| `web_search`, `open_website`, `play_youtube`, `open_app`, `start_game`, `start_timer`, `start_pomodoro` | `NON_BLOCKING` | quick actions, but return an explicit outcome |
| `write_file`, `delete_file` | `NON_BLOCKING` | required for the Live confirmation continuation: return `ask` immediately, then send the final result after the UI decision |
| Other confirmation/dynamic-precheck calls (when added) | `NON_BLOCKING` | return `ask` immediately; keep the confirmation wait outside the Live function-call handler |
| Computer mutations requiring a user confirmation (when added) | `NON_BLOCKING` | confirmation must not block a Live function call |

The initial Live bridge intentionally excludes all computer-control tools and
local `list_folder`/`read_file` tools. The latter could send file names or file
contents to Google without a dedicated data-sharing grant. File writes/deletes
are declared only when `local_files_write` is enabled and there is a write
folder grant; their separate confirmation remains mandatory. An unknown future
tool defaults to `BLOCKING`.

### Confirmation continuation

Gemini 3.8 Live supports `NON_BLOCKING` function calls that continue while a
tool is waiting. For a T2 call, MyAgent sends an immediate `Outcome=ask`
function response with `will_continue=true`, which lets the Live receive loop
remain active. Only after the UI's single-use confirmation is accepted does
MyAgent run the action and send the final matching function response with
`will_continue=false`. A decline, timeout, interruption, engine change, or
PANIC never executes the action; pending work is cancelled and its request is
closed. The UI supports one confirmation card, so any concurrent second T2 call
fails safely rather than replacing the visible confirmation. The system prompt
explicitly tells Gemini not to claim an action is done while the response is
`ask`.

### Function-call dispatch

For a Live `tool_call`:

1. normalize SDK function calls to `EngineEvent.tool_call`;
2. validate the name against the currently enabled `Toolbox.tools`;
3. run the existing `Tool._precheck`/confirmation path through `Brain._execute`.
   Do not bypass `SafetyError`, capability/resource permissions, action limits,
   or `ConfirmationBroker`;
4. emit existing `agent.step` and `agent.status` events;
5. execute the existing `Tool.handler`;
6. convert the string result and success state to Gemini
   `function_response` entries with matching call ID and name;
7. call `send_tool_result()` and continue waiting on `receive()`;
8. emit `live.tool_result` and existing `agent.done`/`agent.message` events
   only after the result is known.

For multiple calls in one Live turn, answer each call with its own
`call_id` and keep the receive loop active while tasks run. Deferred T2 calls
receive the immediate `ask` response described above, then a final response
after approval. Calls are cancelled on Live interruption, engine closure,
agent cancel, or PANIC.

Do not start `Brain.run()` for Live function calls. Doing so would create a
second Ollama round trip and a second tool scheduler. Gemini owns the turn;
`Brain` remains the pipeline engine's scheduler.

## 3. WebSocket/UI events

Keep existing events such as `agent.status`, `agent.transcript`,
`agent.message`, `agent.step`, `agent.confirm`, `agent.done`, and
`computer.state` unchanged. Update the three source-of-truth locations:
`app/docs/events.md`, `app/src/lib/events.ts`, and
`agent/myagent_agent/events.py`.

Phases 3a–3d already use `engine.status`, `agent.transcript`,
`agent.message`, and `agent.status`; do not add duplicate transcript, state, or
interruption events for the tool bridge. Phase 5 adds:

| type | payload | when |
|---|---|---|
| `live.tool_call` | `{ call_id, name, behavior }` | Gemini issued a function call; raw arguments are not broadcast |
| `live.tool_result` | `{ call_id, name, ok, summary }` | initial or final local tool outcome was sent back to Gemini |

`live.input_transcript`, `live.output_transcript`, `live.interrupted`,
`live.turn_complete`, and `live.reconnected` remain deferred until a UI feature
needs them.

TypeScript and Python payload types must match exactly. These events are
additive; unknown event types remain ignored by current clients. Do not send
raw PCM or Gemini SDK objects over WebSocket.

Existing `agent.status="speaking"` should come from the first Live output audio
chunk or output-transcript update; `idle` should follow `turn_complete` or
interruption. Existing `agent.status="listening"` should remain based on local
push-to-talk/wake state, while server-VAD live sessions may add
`live.input_transcript` without changing the UI state until a final transcript.

The UI may expose engine selection and show a degraded feature state through
the existing `hello.features` object. Add `engine` and `gemini_live` fields
there only after updating both `Features` definitions and the handshake tests.

### Phase 3c audio-device and privacy notes

- Reuse MyAgent's selected/default microphone path and its single 16 kHz capture
  stream. Send captured PCM to Gemini only while `gemini_live` is selected, the
  session is connected, and push-to-talk or a recognized wake word has actively
  started listening. Respect the existing `speak_replies` mute setting: when it
  is off, do not stream microphone audio or play Gemini audio. Stop capture on
  end-of-speech, stop/hush, mute, engine change, or session failure; never
  stream microphone audio in local mode.
- Route returned 24 kHz mono PCM through the existing default speaker device
  path, with an independent playback queue that can be flushed on interruption.
- Do not mute the user's speakers as an echo-control measure. Headphones are
  recommended while using live voice. Echo cancellation/guarding is deferred
  follow-up work; do not keep the microphone open during Gemini playback in
  this phase.
- Keep the additive `engine.status` event; `audio_streaming: true` means audio
  is currently being sent to Google, while `data_shared` continues to indicate
  that a Gemini session is open for text conversation.

### Phase 3d settings and status

- Keep engine selection as `local` by default. Persist the selected engine and
  optional `gemini_live_model` in `agent/data/prefs.json`; initialize the model
  from `MYAGENT_GEMINI_LIVE_MODEL` or `gemini-3.8-live`. Editing the model while
  Live is selected closes and reconnects the session.
- Add Settings → Voice controls for engine and model. The renderer receives only
  a `key_present` boolean; it never receives or persists the API key.
- Retain `engine.status` in the UI for engine, text-session, audio-streaming,
  model, and fallback reason indicators. Surface `error` events as dismissible,
  automatically-cleared UI alerts.
- Both local Piper and Gemini Live playback use the current PortAudio default
  output device. No separate speaker-device setting exists; do not create a
  competing device selection in this phase.
- Record end-of-speech to first audio-chunk latency in `PerformanceMonitor`
  using monotonic timestamps and without logging conversation content.

## 4. Configuration and environment

Add settings in `agent/myagent_agent/config.py`:

| variable | default | purpose |
|---|---|---|
| `MYAGENT_VOICE_ENGINE` | `pipeline` | selects `pipeline` or `gemini_live` |
| `MYAGENT_GEMINI_LIVE_MODEL` | `gemini-3.8-live` | configurable Gemini Live model; 3.8 semantics remain in code |
| `MYAGENT_GEMINI_API_KEY` | empty | preferred app-specific API key |
| `GEMINI_API_KEY` | empty | SDK fallback key |
| `MYAGENT_GEMINI_LIVE_VOICE` | provider/model default | optional prebuilt voice name |
| `MYAGENT_GEMINI_LIVE_RESUME` | `true` | enable 3.8-supported session resumption when available |

Keep legacy environment aliases where needed. Do not add a default switch to
Gemini: `pipeline` remains the default until Live is deliberately selected.
The `.env.example` file should document every variable and mark API keys as
secret. No API key is sent to the Electron renderer or WebSocket client.

Recommended startup factory:

```python
if settings.voice_engine == "gemini_live":
    engine = GeminiLiveEngine(settings)
else:
    engine = PipelineEngine(...)
```

Both engines receive the same `Toolbox`, emit callback, and voice preference
objects. The server exposes which engine is active in `hello.features` and
`engine.state`, and changes require a reconnection/restart rather than silently
mixing two audio/LLM paths.

## 5. Step-by-step implementation plan

1. Add engine-neutral dataclasses/protocol and event helpers in a small module,
   using the Mark-LVII naming but keeping MyAgent's `AsyncIterator` and callback
   conventions.
2. Wrap `Voice`, `OllamaLLM`, and Piper in `PipelineEngine`. Add focused tests
   with fake ears, mouth, and LLM. Verify existing voice, wake, and Brain
   behavior remains unchanged.
3. Add `GeminiLiveEngine` behind a lazy google-genai import. Initialize
   `v1beta`, set `gemini-3.8-live`, request both transcription configs, and
   configure only response audio. Never include 4 Live-only fields.
4. Implement send/receive adapters: 16 kHz mono float-to-PCM conversion, 24 kHz
   server audio queue, output transcript, input transcript, interruption,
   turn-complete, and resumption updates.
5. Implement the permission-filtered `Toolbox.schemas()` to Gemini declaration
   converter, preserving JSON Schema and using the behavior policy.
6. Dispatch Live calls through `Brain._execute`, including action limits,
   resource checks, confirmation, and `ActionLog`; do not start a second local
   LLM turn.
7. Keep the receive loop active for multiple calls. Use the `NON_BLOCKING`
   confirmation continuation above; cancel pending actions on interruption,
   engine close, agent cancel, or PANIC.
8. Add the engine and Live WebSocket events to Python and TypeScript event
   contracts and update the UI store only enough to show state/transcripts.
9. Add config settings, `.env.example` entries, startup validation, and
   availability checks. Gemini mode must fail clearly when the key or package
   is missing instead of falling back silently.
10. Add reconnection and session-resumption handling. Rebuild tool declarations
    after permission changes or computer-mode changes, and reject stale
    function-call IDs after reconnect.
11. Run targeted tests, then the existing voice/brain/server test suite.

## Tests

### Unit tests

- Pipeline Engine: fake Whisper/Ollama/Piper emits the same text/audio/transcript
  events and can interrupt/close cleanly.
- Gemini client setup: verifies `v1beta`, model default
  `gemini-3.8-live`, response modality, input transcription config, output
  transcription config, and absence of `thinking_level`/affective fields.
- Config: `pipeline` remains the default; model/env overrides work; Gemini key
  is not exposed in `hello` or logged.
- Audio conversion: float32 16 kHz to signed 16-bit little-endian mono and
  receive 24 kHz PCM chunks unchanged.
- Receive adapter: one SDK event containing audio, input transcript, output
  transcript, and turn complete is processed completely rather than stopping
  after the first part.
- Interruption: output queue, Piper-equivalent playback task, and
  `live.interrupted` are cleared.
- Tool conversion: OpenAI wrapper becomes one Gemini declaration with exact
  name, description, JSON Schema, and behavior.
- Behavior policy: confirmation-capable T2 tools use `NON_BLOCKING` continuation;
  quick supported actions are `NON_BLOCKING`; unknown tools default `BLOCKING`.
- Declaration policy: disabled tools, computer-control tools, and local file
  read/list tools are absent from Gemini declarations.
- Tool dispatch: call ID/name/args round-trip, unknown calls fail safely,
  confirmation returns `ask` immediately and sends the final outcome later.
- Multiple tool calls: every call receives a result before Gemini continuation;
  stale calls after cancel/reconnect are rejected.
- Permission changes: declarations and system prompt reflect new folder grants.
- WebSocket contract: new event builders exist in Python and match TypeScript
  unions; raw SDK/audio objects are never serialized.

### Integration tests

- Start `pipeline` and complete a typed request using fake Ollama; verify existing
  `agent.status`, `agent.message`, `agent.step`, and `agent.done` events.
- Start `gemini_live` with a fake Live SDK session and stream text/audio; verify
  input/output transcriptions and audio events.
- Trigger Gemini `tool_call`, execute a safe fake tool, and verify
  `send_tool_result()` receives the matching ID and result.
- Trigger Gemini `tool_call` for `write_file`, verify `agent.confirm`, approval
  via `confirm.reply`, and `live.tool_result`.
- Trigger an interruption while Gemini audio is queued; verify playback clearing
  and no stale tool/audio event after the interruption.
- Reconnect with and without a resumable handle; verify stale session state is
  not reused and tools remain synchronized.
- Emergency stop and agent cancel; verify pending tasks are cancelled and
  function responses are not sent after cancellation.

### Acceptance criteria

- Pipeline mode passes the existing voice/Brain/server suite unchanged apart
  from added factory wiring.
- Gemini mode can stream 16 kHz microphone audio and deliver 24 kHz PCM playback.
- Input and output transcription are present and enabled in Live setup.
- Gemini tool declarations are derived exclusively from `Toolbox`, and unknown
  tool names are refused.
- Confirmation, resource, computer-policy, and emergency-stop rules are as strict
  in Live mode as in pipeline mode.
- `BLOCKING` and `NON_BLOCKING` declarations match the policy table.
- No 4 Live `thinking_level`, affective-dialog, or background reasoning field is
  configured.
