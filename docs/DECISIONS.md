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
