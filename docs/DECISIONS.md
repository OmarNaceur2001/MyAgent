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
