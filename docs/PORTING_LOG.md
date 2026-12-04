# Mark-LVII reference porting log

| Mark-LVII source | MyAgent destination | Use |
|---|---|---|
| `core/tasks/brain.py` (function-call/result correlation) | `agent/myagent_agent/gemini_live.py`, `agent/myagent_agent/live_tools.py` | idea: preserve each provider call ID through the engine-neutral event and its tool response; independently implemented with MyAgent's Engine, permission, and confirmation layers |
