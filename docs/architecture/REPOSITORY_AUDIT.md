# Repository audit — 2026-11-29

## Scope

This audit covers the complete tracked tree on `design/omar-character-refresh` (the branch used as the starting point for this refactor). The repository is compact: the root contains the project entry documentation and CI; `agent/` contains the Python runtime, its tests, and requirements; `app/` contains Electron, the React/TypeScript UI, character assets, and build scripts; `docs/` contains the event contract.

## Current structure and ownership

| Area | Responsibility | Decision |
|---|---|---|
| `.github/workflows/ci.yml` | Linux + Windows tests/build | Keep; extend with feature-specific checks |
| `agent/myagent_agent/` | Agent runtime, routing, tools, safety, voice, resources | Keep modular package; add context and platform integrations as separate modules |
| `agent/tests/` | Python regression tests | Keep; add tests beside each new capability |
| `agent/requirements*.txt` | Runtime and optional voice dependencies | Keep; make new computer-control dependencies explicit and optional where possible |
| `app/electron/` | Desktop windows, lifecycle, validated IPC | Keep privileged operations here, never in the renderer |
| `app/src/lib/` | Frontend agent link, state, events, desktop bridge | Keep; preserve a typed event contract |
| `app/src/screens/` and `components/` | User interface | Keep; add a concise activity/context surface instead of another chat-heavy screen |
| `app/src/character/`, `app/public/characters/` | Character skins and artwork | Keep; alternate skins are intentional assets, not disposable duplicates |
| `docs/events.md` | Python/UI event contract | Keep and update whenever an event changes |

## Findings

1. The current toolbox can open an allowlisted desktop application, websites, YouTube, timers, and explicitly granted local files. It does not yet provide general browser-tab control, active-window context, screen understanding, or general-purpose UI automation.
2. The backend currently reports `vision: false`. The UI already reserves a “Seeing your screen” capability row, but no screen-context implementation exists.
3. `open_app` is a direct, allowlisted capability. Excel launch should be made a deterministic “new blank workbook” action with a Windows test, rather than inferred to be fully supported from the current mock test alone.
4. `agent/myagent_agent/command_engine.py` is not imported or referenced by the runtime or tests. Repository search found only the file itself. It is dead code, creates a JSON-configured command runner, and conflicts with the intended rule that the agent must not execute arbitrary shell/CLI commands. Remove it.
5. The renderer/Electron boundary is intentionally restrictive. Preserve context isolation, disabled Node integration, validated IPC sender/frame checks, and the per-launch authenticated local WebSocket.
6. The existing resource-permission model is a useful baseline for local files. Do not replace it with unrestricted filesystem access.
7. Keep `critter` and `myagent` character skins: the code explicitly retains them as alternate skins. Do not delete assets merely because the Omar skin is active.
8. Local-only artifacts such as `agent/data/`, `.venv/`, `node_modules/`, build output, logs, and voice downloads are ignored/generated and must not be committed. A locally untracked `app/voices/` folder is not part of this GitHub branch and must not be removed by repository cleanup.

## Cleanup decisions

- Remove the unreferenced `command_engine.py` command runner.
- Keep the existing high-level `agent/`, `app/`, and `docs/` boundaries; no broad file moves are justified by the current size or ownership.
- Add architecture documentation before introducing new modules.
- Do not delete existing games, alternate character skins, tests, or user data.
- Make future file moves only when they create a clear module boundary and can be validated with the full test suite.

## Validation baseline

On the user's Windows machine (Python 3.13.17 / Node project under `app/`):
- Python: 129 tests passed.
- Frontend: `tsc -b && vite build` passed.
- npm audit: 4 advisories reported (3 high, 1 moderate); a separate dependency migration is required. Do not use `npm audit fix --force` without reviewing major-version compatibility.

These results validate the current baseline only. They do not prove the full Electron desktop runtime or new screen/browser automation works end-to-end.
