# Computer control

MyAgent can operate the computer the way a person does: see which windows are open, read their
controls, click, type, press shortcuts, open applications and close windows. It is **off by default**.

## Turning it on

1. Install the optional packages into `agent/.venv`, then restart MyAgent:
   `python -m pip install -r requirements-computer.txt`
2. Talk → **Computer control** → choose a mode.

| Mode | What happens |
|---|---|
| Off | No computer tools are even offered to the model. |
| Assisted | Looking, ordinary clicking and typing run automatically. Risky steps ask first. |
| Trusted (30 min) | Routine questions are skipped for a time-boxed session (max 60 min, never survives a restart). Hard confirmations still ask. |

**Emergency stop**: the red button, `Ctrl+Alt+Shift+X` from any app, or slamming the mouse into a screen
corner (PyAutoGUI fail-safe). The stop blocks every further action first, then cancels the running task.

## How safety is enforced

The language model is never the security authority. Every action goes through
`agent/myagent_agent/computer/policy.py` in the backend, against the window that is in front *right now*:

* **Level 1, automatic:** observing, and clicking or typing in ordinary applications.
* **Level 2, asks first:** launching or closing apps, reading the clipboard, clicking controls whose name suggests
  consequences (send, submit, pay, buy, delete, install, confirm, accept, and French/Arabic equivalents), typing into or
  pressing Enter in a terminal, `Alt+F4`/Delete, raw clicks the app cannot identify. "Hard" asks (terminals, consequential
  buttons, settings, clipboard) are asked even in Trusted mode.
* **Level 3, refused:** password managers, Windows Security, UAC, registry/policy tools, `Win+L`, `Ctrl+Alt+Del`,
  `Win+R`, typing into password fields, launching security tools.

Approvals are bound to the exact action and window shown to you, are single-use, and the action is re-checked just
before it runs. If a different window comes to the front after you approve, the action is aborted. Screen
content, window titles, clipboard text and files are labelled as untrusted data for the model. Typed text is never
written to the action log. There is no shell tool; a terminal can only be driven through the same asks above.

## Seeing the screen

* `inspect_window` reads controls as numbered text through Windows UI Automation. It works with any model.
* `screenshot` needs an optional local vision model: `ollama pull qwen2.5vl:7b`, then set `MYAGENT_VISION_MODEL`.
  Nothing is downloaded automatically. Screenshots stay in `agent/data/screens/` (last 8 only).

## Feature matrix

| Capability | Status |
|---|---|
| Modes, time-boxed trust, emergency stop, rate limit, approval binding, key/coordinate validation | Implemented and tested (unit + WebSocket) |
| Mouse click/drag/scroll, typing (including accents), key presses, screenshot capture | Implemented and tested on real X11 (Xvfb + Tk window). Not yet run on Windows |
| Window list/focus/close, UI Automation inspect, `ui_click`, `ui_set_text` with read-back, foreground-window policy, password-field detection, Start-menu launch, Unicode typing | Implemented, **not tested** (Windows-only code; written without a Windows machine) |
| Screen understanding by vision model | Implemented, not tested against a real model |
| Computer control panel, global stop shortcut | Implemented; type-checks and builds; not exercised in a running Electron window |
| Browser automation through an extension (read pages, fill forms, tabs) | Planned. Until then the browser is driven like any window |
| Word/Excel/PowerPoint adapters (COM) | Planned (a blank-Excel COM prototype exists on `refactor/agent-workspace-foundation`) |
| Email/messaging drafting and approved sending | Planned |
| Multi-step planner with checkpoints | Partial: the existing tool loop, with a 40-step limit while control is on |
| Multiple monitors (raw coordinates) | Unsupported: primary monitor only |
| Controlling elevated (administrator) windows, UAC prompts | Unsupported: Windows blocks input from a normal process |

## Known limits

* On Windows, controlling an app running as administrator requires MyAgent to run as administrator too. It does not,
  and should not.
* A small local model (`qwen2.5:3b`) is weak at long multi-step GUI tasks. `qwen2.5:7b` or a cloud provider helps.
* Custom-drawn interfaces (games, some canvases) expose no controls; those need the vision model.
