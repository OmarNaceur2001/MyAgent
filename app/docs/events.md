# MyAgent event contract

The UI and the agent talk over one WebSocket: `ws://127.0.0.1:8765/ws`.
Every message is JSON: `{ "type": string, "payload": object }`.

The handshake requires the `myagent.v1` and `myagent-auth.<token>` subprotocols. Electron generates a random token and exposes it only to its validated main and companion windows through the preload bridge. Browser-only development must explicitly set matching `MYAGENT_LOCAL_TOKEN` and `VITE_MYAGENT_LOCAL_TOKEN` values. Never hard-code, log, commit, or share the token.

**The rule:** the UI displays state and sends commands. It does not directly read or
write user files. The only filesystem bridge in Electron is a native folder picker;
all file operations are performed by the Python agent and checked against explicit
folder grants. Browser, timer, and other tool actions also live in the agent.

TypeScript types: `app/src/lib/events.ts` · Python: `agent/myagent_agent/events.py`.
Keep the three in sync when adding an event.

---

## Agent → UI (events)

| type | payload | when |
|---|---|---|
| `hello` | `{ version, features: { timer, router, voice, tts, llm, vision, computer, computer_control } }` | on connect; `features` says honestly what works right now (e.g. `llm` is false if Ollama isn't running) |
| `agent.status` | `{ state, detail? }` | state = `idle` `listening` `thinking` `working` `speaking` `waiting_confirmation` `error` |
| `agent.transcript` | `{ text, final }` | what the user said or typed |
| `agent.message` | `{ text, tone? }` | something MyAgent says; tone = `neutral` `happy` `confused` `sad` |
| `agent.plan` | `{ task_id, goal, steps: [] }` | the LLM started a task; steps arrive one by one |
| `agent.step` | `{ task_id, step_id, title, status, note? }` | status = `running` `done` `unverified` `failed` `skipped` `ask` `started`; unknown `step_id` = new step |
| `agent.confirm` | `{ request_id, action, details, fingerprint }` | MyAgent needs permission before a risky action; fingerprint binds approval to server-held action arguments |
| `agent.confirm_closed` | `{ request_id }` | the question was answered or timed out (60 s → "no") |
| `computer.state` | `{ mode, stopped, trusted_seconds_left, backend, windows, vision }` | on connect and whenever computer-control mode changes; mode = `off` `assisted` `trusted` |
| `agent.done` | `{ task_id, ok, summary }` | task finished |
| `timer.state` | `{ timer: Timer \| null }` | any timer change (start, pause, resume, stop, phase change) |
| `timer.done` | `{ kind, label, next_kind? }` | a timer/phase finished |
| `stats` | `{ focus_minutes_today, sessions_today, coins }` | on connect and after a focus session |
| `agent.wake` | `{}` | MyAgent heard “Hey MyAgent” |
| `prefs` | `{ wake_word, speak_replies, voice_engine, gemini_live_model, panic_hotkey, panic_active }` | on connect and after a change; `voice_engine` is `local` (default) or `gemini_live`; `gemini_live_model` defaults to `MYAGENT_GEMINI_LIVE_MODEL` or `gemini-3.8-live`; PANIC state and accelerator are persisted, with no secret values |
| `resource.permissions` | `{ grants: [{ path, read, write }] }` | on connect and after folder-permission changes |
| `capability.permissions` | `{ permissions: { capability: boolean } }` | all assistant capability grants default to false and are persisted in `agent/data/capability_permissions.json`; Gemini Live text and microphone streaming each require a separate grant |
| `action.log` | `{ entries: [{ t, tool, args, ok, outcome, result }] }` | recent redacted actions; file, clipboard, screen/window contents, API keys, and typed text are omitted |
| `game.open` | `{ game }` | open a game on MyAgent's stage: `tictactoe` `rps` `memory` |
| `music.playing` | `{ title, query }` | a song was opened on YouTube (MyAgent dances for a bit) |
| `error` | `{ message }` | a command failed |
| `engine.status` | `{ engine, state, data_shared, audio_streaming, key_present, model?, reason? }` | local/Gemini engine selection, fallback, or closure. `connecting` is emitted before Gemini session setup and the UI indicates setup data may be sent; `data_shared: true` means a Gemini Live session is open and conversation text is sent to Google; `audio_streaming: true` means microphone audio is actively being sent; `key_present` is only a boolean. Fallback reasons include `no_key`, `permission_not_granted`, `rejected_key`, `unknown_model`, `quota`, and `network`. |
| `live.tool_call` | `{ call_id, name, behavior }` | Gemini issued a function call that is currently declared and enabled for the Live session; raw arguments are not broadcast |
| `live.tool_result` | `{ call_id, name, ok, summary }` | MyAgent completed or deferred a declared Live tool call and sent its outcome to Gemini; summary follows the existing Outcome rules |

`Timer`:
```json
{
  "id": "a1b2", "kind": "focus | short_break | long_break | timer",
  "label": "Focus", "duration_s": 1500, "remaining_s": 1320,
  "status": "running | paused", "ends_at": 1730340000000,
  "cycle": 2, "cycles_before_long": 4
}
```
The agent does **not** send a tick every second. The UI counts down locally from
`ends_at` (wall clock, ms) while running, and shows `remaining_s` while paused.

## UI → Agent (commands)

`{ "type": "cmd", "payload": { "name": string, "args": object } }`

| name | args |
|---|---|
| `say` | `{ text }`: a typed or transcribed request; goes through the router |
| `timer.start` | `{ minutes, label? }` |
| `pomodoro.start` | `{ focus_min?, short_min?, long_min? }` (defaults 25 / 5 / 15) |
| `timer.pause` · `timer.resume` · `timer.stop` · `timer.skip` | `{}` |
| `voice.start` · `voice.stop` | `{}`: start listening; recording stops by itself when you stop talking (`voice.stop` = stop now) |
| `voice.hush` | `{}`: stop speaking |
| `prefs.set` | `{ key, value }`: voice settings, `voice_engine`, `gemini_live_model`, or a supported `panic_hotkey`; saved in `agent/data/prefs.json`. PANIC state is agent-managed. The API key is never part of preferences. |
| `capability.permissions.list` | `{}`: request the current capability grants |
| `capability.permissions.set` | `{ capability, enabled }`: grant/revoke one known capability; grants default off and do not replace folder grants, computer mode, or confirmations |
| `action.log.list` | `{}`: request recent redacted action records |
| `panic` | `{}`: latch PANIC, cancel work, stop microphone/speaker streams, emergency-stop computer control, and close Gemini Live |
| `panic.reset` | `{}`: explicitly clear the latched PANIC state; does not start Gemini Live |
| `resources.list` | `{}`: request the current folder grants |
| `resources.grant` | `{ path, read, write }`: add a folder selected with the native Electron folder picker |
| `resources.update` | `{ path, read?, write? }`: change one or both permissions |
| `resources.revoke` | `{ path }`: revoke a folder grant immediately |
| `computer.set_mode` | `{ mode, minutes? }`: `off` `assisted` `trusted` (trusted is time-boxed, default 30, max 60 min) |
| `computer.stop` | `{}`: emergency stop: block all computer actions, cancel the running task; any `computer.set_mode` resumes |
| `computer.status` | `{}`: request the current `computer.state` |
| `game.result` | `{ game, outcome }`: outcome from the user's side, `win` `lose` `draw`; wins/draws earn coins |
| `confirm.reply` | `{ request_id, approved }` |
| `agent.cancel` | `{}`: stop the current task (also: saying "stop") |

`POST /panic` is the equivalent authenticated emergency endpoint. It requires the
per-launch `MYAGENT_LOCAL_TOKEN` in `X-MyAgent-Local-Token`; without the token it
returns 401. The Electron PANIC hotkey is selected from the supported shortcuts
in Settings → Permissions.

Action outcomes are `done` (state read back and verified), `unverified`,
`failed`, `ask`, and `started`. Tool results include the outcome explicitly; the
assistant must not describe an unverified, failed, ask, or started action as
completed. Unverified means the agent attempted the operation but could not
confirm its resulting state. Text read from files, clipboard, windows, or screenshots is wrapped
in `MYAGENT_UNTRUSTED` delimiters; forged delimiters inside the content are
defanged before it reaches the model.

## Character beats (UI only)

Besides moods, MyAgent plays one-shot "beats" (wave, hop, nod, shake, spin, yawn,
stretch, giggle, startle, hum). They come from events (e.g. `timer.done` → spin,
`agent.confirm` → shake), clicks (poke) and idle life (`app/src/lib/life.ts`).
They never reach the agent.

## How the UI picks MyAgent's mood

See `app/src/lib/store.ts → moodFor()`. Moods come only from these events:
agent status first (listening / thinking / working / speaking / confirmation),
then short reactions (`timer.done` → celebrating, `agent.done` → happy or sad,
confused message → confused), then focus timer → focus, then idle → sleepy after
a few quiet minutes.


## Local folder permissions

Folder access is opt-in and scoped. In **Talk → Local folder access**, choose a folder
using the native operating-system picker. New grants default to read-only. Read and
write access can be changed independently, and every grant can be revoked.

The agent can:
- List one explicitly requested folder (one level only; no recursive drive scan).
- Read UTF-8 text files up to 64 KB in a read-enabled folder.
- Create or replace UTF-8 text files up to 1 MB in a write-enabled folder, after confirmation.
- Delete a regular file in a write-enabled folder, after confirmation.

Whole-drive roots, common credential directories, common secret filenames, binary files,
folders, and symbolic links that resolve outside an approved folder are refused. The agent
has no shell, arbitrary app-launch, operating-system settings, or credential-store tools. A separate `open_app` action can only launch an allowlisted app ID: Excel, Word, PowerPoint, Notepad, Calculator, or File Explorer. The local
permissions file is stored at `agent/data/resource_permissions.json`.

The Electron renderer never receives a general filesystem API. It can only ask Electron's
main process to open the native folder picker; the selected path is then registered with
the Python agent, which enforces the scope on every operation.


## Desktop application launches

The agent exposes one `open_app` tool with a fixed allowlist: `excel`, `word`,
`powerpoint`, `notepad`, `calculator`, and `file_explorer`. The user must
explicitly ask to open or launch one of these apps. Windows uses registered app
paths or the OS application association; macOS uses `open -a`; Linux uses
installed applications (LibreOffice for Office document apps). The tool accepts
no executable paths, command arguments, scripts, or shell commands.

The fast intent router handles phrases such as "open Excel app" before asking the
language model to respond. Known website aliases are also matched with conservative
typo correction against a fixed public-site list (for example, "facbook" → Facebook);
arbitrary URLs still pass through the existing URL safety check.
