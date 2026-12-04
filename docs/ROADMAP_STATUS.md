# Gemini Live + Computer-Control Upgrade Status

Branch: `feat/mark-integratio`

Phase 3d validation: agent tests **226 passed, 1 skipped**; `app` typecheck
passed; `git diff --check` passed.

Phase 4 validation: agent tests **245 passed, 1 skipped**; `app` typecheck,
`git diff --check`, and Electron JavaScript syntax checks passed.

Phase 5 validation: agent tests **252 passed, 1 skipped**; `app` typecheck and
`git diff --check` passed. Installed Google SDK config/function-response
construction was checked locally without a key or network.

## Current phase

- [x] Phase 3d — Engine UX
- [x] Gate 1 passed by user instruction: `run`
- [x] Phase 4 — Safety foundation
- [x] Phase 5 — Tool bridge
- [ ] Gate 2 — awaiting manual voice/tool/confirmation/PANIC checks

## Roadmap

### Phase 3d — Engine UX

- [x] Add Settings → Voice controls for local/Gemini engine selection and model.
- [x] Show key-present status only; never expose or persist the key in the UI.
- [x] Show engine status/reason and persistent session-open/audio-sharing indicators.
- [x] Surface engine fallback and error messages as UI toasts.
- [x] Route Gemini playback through the same current PortAudio default output as local TTS.
- [x] Confirm Omar reacts to listening, thinking, and speaking events via existing `agent.status`.
- [x] Record end-of-speech to first-audio latency in `PerformanceMonitor`.
- [x] Run agent tests, app typecheck, and `git diff --check`.
- [x] Update event/docs/decision records and commit phase 3d.
- [x] **Gate 1:** stop and provide a headphones test checklist; wait for `continue`.

### Phase 4 — Safety foundation (no new powers)

- [x] Add `Outcome` statuses and state read-back helpers; action tools default to `unverified`.
- [x] Add persisted, all-off permissions for assistant actions and separate Gemini text/audio sharing, plus Settings → Permissions.
- [x] Add UI-issued, single-use, expiring, action/argument-bound confirmations.
- [x] Add PANIC UI/global-hotkey controls and authenticated `/panic`; stop actions and streams.
- [x] Defang untrusted-content markers and update system-prompt handling.
- [x] Add repeated-call, per-turn tool-chain cap, and per-minute action limit.
- [x] Generate capability/limit prompt text from enabled permissions.
- [x] Expose the action log in the UI and add a forbidden-call regression test.
- [x] Run tests, typecheck, diff check; update docs and commit phase 4.

### Phase 5 — Tool bridge

- [x] Convert enabled MyAgent registry entries to Gemini function declarations.
- [x] Dispatch through permissions and outcomes; support multiple tool calls.
- [x] Return final results after UI confirmation; do not block Live calls on asks.
- [x] Start with existing safe tools only and test cancellation/interruption.
- [x] Run validation and commit phase 5.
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

- The Live model preference is persisted; `MYAGENT_GEMINI_LIVE_MODEL` supplies
  the initial default. Changing it while Live is selected reconnects the session.
- The renderer receives only a key-present boolean. Current local and Gemini
  playback both use the PortAudio default output; headphones are recommended.
- Echo cancellation/guarding remains deferred. Phase 4 is complete; phase 5
  is complete. Gemini Live declarations omit local file read/list and all
  computer-control tools; writes/deletes require both capability and folder
  grants plus a UI confirmation. A pending T2 call uses a NON_BLOCKING
  continuation and is canceled on interruption, engine change, agent cancel,
  or PANIC.
- No real Gemini key, network, microphone, speaker, or manual Gate 2 action was
  used in validation. Gate 2 is the next stop; wait for the user to run the
  manual checklist before beginning Phase 6.
- Continue to use Gemini 3.8 Live semantics; keep the local pipeline as default.
- No migration guide was present at `docs/refs/migration.md`.
