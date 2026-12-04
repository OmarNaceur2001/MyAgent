# Gemini Live + Computer-Control Upgrade Status

Branch: `feat/mark-integratio`

Baseline after committed phase 3c: agent tests **222 passed, 1 skipped**;
`app` typecheck passed.

## Current phase

- [ ] Phase 3d — Engine UX (in progress)
- [ ] Stop at Gate 1 and present the headphones/manual test checklist

## Roadmap

### Phase 3d — Engine UX

- [ ] Add Settings → Voice controls for local/Gemini engine selection and model.
- [ ] Show key-present status only; never expose or persist the key in the UI.
- [ ] Show engine status/reason and persistent session-open/audio-sharing indicators.
- [ ] Surface engine fallback and error messages as UI toasts.
- [ ] Route Gemini playback through the same selected output device as local TTS.
- [ ] Confirm Omar reacts to listening, thinking, and speaking events.
- [ ] Record end-of-speech to first-audio latency in `PerformanceMonitor`.
- [ ] Run agent tests, app typecheck, and `git diff --check`.
- [ ] Update event/docs/decision records and commit phase 3d.
- [ ] **Gate 1:** stop and provide a headphones test checklist; wait for `continue`.

### Phase 4 — Safety foundation (no new powers)

- [ ] Add `Outcome` statuses and state read-back helpers.
- [ ] Add a persisted, all-off permission model and Settings → Permissions.
- [ ] Add UI-issued, single-use, expiring, action/argument-bound confirmations.
- [ ] Add PANIC UI/global-hotkey controls and `/panic`; stop actions and streams.
- [ ] Defang untrusted-content markers and update system-prompt handling.
- [ ] Add repeated-call, tool-chain, and per-minute action limits.
- [ ] Generate capability/limit prompt text from enabled permissions.
- [ ] Expose the action log in the UI and add a forbidden-call regression test.

### Phase 5 — Tool bridge

- [ ] Convert enabled MyAgent registry entries to Gemini function declarations.
- [ ] Dispatch through permissions and outcomes; support multiple tool calls.
- [ ] Return final results after UI confirmation; do not block Live calls on asks.
- [ ] Start with existing safe tools only and test cancellation/interruption.
- [ ] Run validation and commit phase 5.
- [ ] **Gate 2:** stop with tool, T2-confirmation, and PANIC test checklist.

### Phase 6 — Computer control (default OFF)

- [ ] Inventory existing computer, desktop-app, resource code and tests.
- [ ] Add enumerated app discovery/launch and verified process/window handling.
- [ ] Add window listing, focus, layout, and movement.
- [ ] Add reversible volume/brightness/mute/media controls with read-back.
- [ ] Add confirmed polite close with self/critical-process protection.
- [ ] Add confirmed, guarded keyboard/mouse input and visible control overlay.
- [ ] Add granted-folder file operations with undo journal; delete via Recycle Bin.
- [ ] Add clipboard and confirmed power actions; support reversible-action undo.
- [ ] Keep all capabilities disabled unless individually enabled.
- [ ] Run validation and commit phase 6.
- [ ] **Gate 3:** stop before enabling anything; provide per-tier test checklist.

### Phase 7 — Vision (default OFF)

- [ ] Add separate screen, camera, and window-text grants with first-use consent.
- [ ] Add downscaled screen, safe window-text, and single-frame camera tools.
- [ ] Label source and emit indicators for every frame sent to Live.
- [ ] Keep watch mode opt-in, rate/time limited, stoppable, and disabled locally.
- [ ] Refuse sensitive windows; keep optional heavy dependencies lazy.
- [ ] Run validation and commit phase 7.
- [ ] **Gate 4:** stop with the vision test checklist.

### Phase 8 — Autonomy

- [ ] Add bounded, checkpointed background tasks with resume/cancel/steer.
- [ ] Define Markdown agents with T0-only/T1 restrictions and data separation.
- [ ] Reuse web-security validation for research fetching and redirects.
- [ ] Add verified, staged deep research and reports.
- [ ] Add restricted routines, quiet hours, and recallable memory controls.
- [ ] Run validation and commit phase 8.
- [ ] **Gate 5:** stop with unattended-behavior test checklist.

### Phase 9 — Voice polish and resilience

- [ ] Evaluate barge-in with headphones versus echo cancellation; keep mic closed
  during playback unless a safe solution is justified and tested.
- [ ] Add global push-to-talk hotkey through Electron.
- [ ] Add context compression and in-memory-only session resumption handling.
- [ ] Limit Live model fallback rungs to two and only step on quota/lost access.
- [ ] Add fake-backed latency benchmarks for first audio and tool round trip.
- [ ] Run validation and commit phase 9.

### Phase 10 — Hardening and release

- [ ] Verify key privacy, local default, permission-gated streaming/tools, panic,
  forbidden calls, untrusted markers, and confirmation-token properties.
- [ ] Update README, security/dependency docs, NOTICE, porting log, and env example.
- [ ] Run full regression, typecheck, and build smoke test.
- [ ] Commit phase 10 and write the final done/not-done report and manual checklist.
- [ ] Include the Mark-LVII CC BY-NC license limitation in the final report.

## Decisions and known issues

- No implementation decisions for phase 3d have been made yet.
- Continue to use Gemini 3.8 Live semantics; keep the local pipeline as default.
- No migration guide was present at `docs/refs/migration.md`.
