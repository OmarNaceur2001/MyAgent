# Decisions

## Phase 3d — Gemini Live UX

- Local remains the default engine. The configured Live model is persisted with
  preferences; `MYAGENT_GEMINI_LIVE_MODEL` supplies its initial default, and
  changing the model while Live is active reconnects that session.
- The renderer receives only a `key_present` boolean. The API key remains in
  Python's existing environment/`.env` lookup path and is not included in
  events, logs, or preferences.
- `engine.status.data_shared` means the Live session is open and text chat is
  sent to Google. `audio_streaming` indicates that microphone PCM is actively
  being sent. The UI keeps these indicators visible in Voice settings.
- Error events are shown in a dismissible toast that clears automatically;
  persistent engine and sharing state remains in Voice settings.
- Piper and Gemini playback both use the current PortAudio default output
  device. There is no separate output-device preference to preserve.
- Headphones are recommended for Live voice. Echo cancellation/guarding remains
  deferred work; the current behavior does not mute the user's speakers.
- End-of-speech to first-audio latency is measured with a monotonic clock and
  recorded through `PerformanceMonitor`. The metric contains no transcript,
  audio, or key data.
- Omar's listening, thinking, and speaking reactions continue to use existing
  `agent.status` events; no new character event is introduced.

## Phase 4 — Safety foundation

- Assistant-issued capabilities are persisted in
  `agent/data/capability_permissions.json` and default to off. These grants are
  separate from resource-folder grants and the computer-control policy; all
  applicable gates must allow an action.
- Sending conversation text to Gemini Live and streaming microphone audio to it
  have separate, default-off permissions. Revoking text permission closes a
  Live session; revoking audio permission stops the microphone stream while
  leaving an already-authorized text session available.
- Actions are `unverified` unless a caller compares a requested state with an
  observed read-back. The assistant receives explicit wording rules for every
  outcome and must not claim completion for `unverified`, `failed`, `ask`, or
  `started`.
- Confirmation fingerprints bind the UI response to the server-held action and
  arguments. The UI creates a fresh, one-use approval token only when the user
  clicks the confirmation button; tokens expire with their request.
- The action log omits file, clipboard, screen/window, and typed text content;
  it retains only redacted arguments and outcome metadata for review.
- PANIC latches the agent into local/idle state until explicitly reset. The
  Electron hotkey is changed transactionally so a rejected replacement does
  not remove the previously registered shortcut.
- Preference changes are written atomically before they take effect. If a
  PANIC reset cannot be persisted, the in-memory latch remains active.

## Phase 5 — Gemini Live tool bridge

- Gemini declarations are built only from currently permitted core registry
  tools. Computer-control, folder-listing, and file-reading tools stay out of
  the initial Live surface; local file content must not be sent to Google
  without a separate data-sharing grant. File writes/deletes require both the
  existing `local_files_write` permission and a writable folder grant.
- Quick supported tools use `NON_BLOCKING`. Write/delete calls also use
  `NON_BLOCKING` because Gemini 3.8 Live function responses support continuation:
  MyAgent immediately sends an `Outcome=ask` response with `will_continue=true`,
  then sends the final outcome after the UI confirmation resolves. This keeps
  the Live receive loop responsive and never waits on the user inside the
  function-call handler.
- Only one T2 confirmation is exposed at once because the current UI owns one
  confirmation card. Additional concurrent T2 calls return a failed outcome
  without running until the outstanding decision is resolved.
- Live tool execution reuses `Brain._execute` for permissions, rate guards,
  confirmation, outcomes, and action logging. It does not start the local LLM
  loop. Pending calls are cancelled on interruption, engine changes, agent
  cancel, and PANIC.
- The Gemini system instruction is generated from Brain's safety/capability
  prompt without disclosing local folder paths or computer-control context
  that the Live engine cannot use.
