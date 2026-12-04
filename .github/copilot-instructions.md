# MyAgent rules
- Stack: Electron/React UI in app/, Python FastAPI agent in agent/. Windows only.
- Reference only: ../Mark-LVII-extracted/Mark-LVII-main (CC BY-NC 4.0).
  Port ideas and adapt code to MyAgent's architecture; never copy PyQt/GUI code.
- Gemini Live: follow docs/refs/gemini-live-api-dev.md. Default model
  gemini-3.8-live (configurable). No thinking_level, no affective dialog.
- API keys stay in the Python agent (.env), never sent to the renderer or logs.
- Every tool: typed params, returns done/unverified/failed/ask/started, has tests.
- Irreversible actions need a UI-issued confirmation token, never a model parameter.
- No shell execution, no model-generated code execution, ever.
- Work on one step at a time; update docs/ for any new event or tool.