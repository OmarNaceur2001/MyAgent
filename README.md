# MyAgent

![MyAgent](assets/home.png)

MyAgent is a desktop AI companion with an animated character, voice interaction, a local AI agent, and a small set of computer-use tools.

The project has three main parts:

```text
MyAgent/
├── app/     Electron + React + TypeScript desktop interface
├── agent/   Python + FastAPI agent, tools, memory, and voice
└── docs/    Events and interface contracts
```

The agent, language model (through Ollama), speech recognition, and speech output can run locally. Opening websites and playing YouTube use an internet connection and your default browser.

## Requirements

- Windows 10 or 11
- Node.js 22 or newer
- Python 3.11 or newer
- [Ollama](https://ollama.com/) for AI chat and model-powered requests
- A working microphone and speakers/headphones for voice features

## First-time setup

Run the commands below in PowerShell from the repository root.

### 1. Create the Python environment

```powershell
cd agent
py -3.11 -m venv .venv

# If PowerShell blocks activation scripts, allow them for this terminal only:
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned

.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
deactivate
cd ..
```

The virtual environment must stay at `agent/.venv`. The Electron app looks for Python there and starts the agent automatically when you launch the desktop app.

### 2. Install and prepare Ollama

Install Ollama, then download the default model:

```powershell
ollama pull qwen2.5:3b
```

Make sure Ollama is running before using AI chat. On a computer with enough memory, you can use the larger model:

```powershell
ollama pull qwen2.5:7b
```

To use that model, set the environment variable in the same PowerShell terminal before starting MyAgent:

```powershell
$env:MYAGENT_MODEL = "qwen2.5:7b"
```

The default model keep-alive is two minutes, which lets Ollama unload it after a period of inactivity.

### 3. Set up voice (optional; required for microphone and spoken replies)

The desktop app can run without voice support, but `npm ci` does not install the Python audio packages. To use the microphone or hear spoken replies, run this step before starting MyAgent. The voice packages must be installed in `agent/.venv`:

```powershell
cd agent
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-voice.txt
python -m piper.download_voices en_US-ryan-high --download-dir voices
deactivate
cd ..
```

MyAgent uses:

- **Speech recognition:** faster-whisper with the `base.en` model by default. Whisper downloads its model on first use.
- **Speech output:** Piper with the male US English voice `en_US-ryan-high`.

Allow microphone access in Windows under **Settings → Privacy & security → Microphone**. Turn on both **Microphone access** and **Let desktop apps access your microphone**. In **Settings → System → Sound → Input**, choose and test the microphone you want MyAgent to use.

To check that Python can see an input device, run this from the repository root:

```powershell
cd agent
.\.venv\Scripts\python.exe -c "import sounddevice as sd; print(sd.query_devices()); print('Default devices:', sd.default.device)"
cd ..
```

If voice packages are installed while MyAgent is already open, quit and restart it so the agent detects them. If the microphone button is still unavailable, confirm the selected Windows input device works and that microphone access is allowed for desktop apps. Spoken replies also require the Piper voice download above and must be enabled under **Talk → Voice and sound**.

### 3b. Computer control (optional)

To let MyAgent operate your computer, install the extra packages in the same virtual environment, then restart it and choose a mode in **Talk → Computer control**:

```powershell
cd agent
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-computer.txt
deactivate
cd ..
```

### 4. Install and run the desktop app

```powershell
cd app
npm ci
npm run dev
```

The development command starts the Vite server and Electron. You should see the main MyAgent window and the small floating companion.

**Electron recovery:** if the Electron package is installed but its native executable is missing, `npm run dev` now starts the authenticated browser-only development mode instead. It starts the Python agent and Vite with one temporary local token. The terminal prints the local URL; keep it open while using MyAgent. Browser mode does not include the floating desktop companion or Electron's native folder picker. Stop it with `Ctrl+C`.

For later launches, once setup is complete, you can normally run:

```powershell
cd app
npm run dev
```

## Using MyAgent

### Voice and chat

- Say **“Hey MyAgent”** to activate the wake word, or say **“Hey MyAgent, play lofi”** to include a request.
- Click the microphone button to use push-to-talk.
- Press **Ctrl+Shift+Space** from another app to start listening.
- MyAgent detects when you finish speaking, responds, and can listen for a follow-up.
- Use **Esc**, the stop button, or the word **“stop”** to cancel or stop an interaction.
- Open **Talk → Voice and sound** to configure the wake word, spoken replies, and sound effects.

The default Whisper model is English-only (`base.en`). For best results, speak clearly and check that Windows is using the intended microphone.

### Website and media commands

Try direct commands such as:

- “Open Google.”
- “Open Facebook.” MyAgent can correct common typos such as “open facbook.”
- “Go to YouTube.”
- “Visit github.com.”
- “Open Excel app.”
- “I want you to open Word.”
- “Launch Calculator.”

MyAgent routes supported app-launch requests directly instead of handing them to general chat. Website requests open in your default browser.

### Other features

- **Play:** start tic-tac-toe, rock-paper-scissors, or the memory game. You can also open the **Play** tab.
- **Focus:** use the Pomodoro timer and breaks.
- **Local folder access:** Talk → Local folder access → Choose a folder. New grants are read-only; enable Write only for folders where you want MyAgent to create or change files.
- **Floating companion:** drag MyAgent to move him, double-click him to open the main window, or right-click for the companion menu.
- **Window behavior:** closing the main window hides it; the floating companion stays available. Use the right-click menu to quit MyAgent completely.

## Feature status

| Feature | Status |
|---|---|
| Omar character skin, moods, animations, and interactions | Available |
| Home, Talk, Play, and Focus screens | Available |
| Floating desktop companion | Available |
| Pomodoro timer and breaks | Available |
| Fast command routing for supported requests | Available |
| Ollama chat and tool-calling agent | Available when Ollama is running |
| Web search, website opening, and YouTube playback | Available |
| Launching allowlisted desktop apps (Excel, Word, PowerPoint, Notepad, Calculator, File Explorer) | Available when installed |
| Tic-tac-toe, rock-paper-scissors, and memory game | Available |
| Wake word, push-to-talk, speech recognition, and spoken replies | Available after optional voice setup |
| Computer control: see windows, click, type, open and close apps (off by default; see [docs/COMPUTER_CONTROL.md](docs/COMPUTER_CONTROL.md)) | Available after optional setup; Windows control paths untested |
| Reminders and to-do list | Planned |

The app also shows the agent's reported capabilities under **Talk → What MyAgent can do**.

## Useful commands

Run these commands from the relevant folder:

| Folder | Command | Purpose |
|---|---|---|
| `app/` | `npm run dev` | Run the desktop app in development |
| `app/` | `npm run web` | Run the UI in a browser without the floating window |
| `app/` | `npm run typecheck` | Run the TypeScript check |
| `app/` | `npm run build` | Type-check and create the production frontend build |
| `app/` | `npm start` | Launch the Electron app using the production build |
| `agent/` | `python run.py` | Start the Python agent manually (requires `MYAGENT_LOCAL_TOKEN`) |
| `agent/` | `python -m pytest` | Run the Python tests |

Browser-only development is supported with an explicit shared token. In the first PowerShell terminal, generate one and start the agent:

```powershell
$random = [Security.Cryptography.RandomNumberGenerator]::Create()
$bytes = New-Object -TypeName 'System.Byte[]' -ArgumentList 32
$random.GetBytes($bytes)
$token = [BitConverter]::ToString($bytes).Replace("-", "").ToLowerInvariant()
$random.Dispose()
Write-Host "Copy this token for the browser terminal: $token"
$env:MYAGENT_LOCAL_TOKEN = $token
cd agent
.\.venv\Scripts\Activate.ps1
python run.py
```

In a second PowerShell terminal, paste the same token for Vite:

```powershell
$env:VITE_MYAGENT_LOCAL_TOKEN = "<paste the token here>"
cd app
npm run web
```

Use this only for local development. Never commit or share the token. The normal Electron app generates and passes its own token automatically.

While the development app is running, open [http://localhost:5173/?view=gallery](http://localhost:5173/?view=gallery) to view the character mood gallery.

## Configuration

These environment variables can be set before launching MyAgent:

| Variable | Default | Description |
|---|---|---|
| `MYAGENT_MODEL` | `qwen2.5:3b` | Ollama model used by the agent |
| `MYAGENT_USER_NAME` | `Omar` | Name MyAgent uses when addressing you |
| `MYAGENT_KEEP_ALIVE` | `2m` | How long Ollama keeps the model loaded while idle |
| `MYAGENT_WHISPER_MODEL` | `base.en` | Speech-recognition model; `small.en` is more accurate but slower |
| `MYAGENT_PIPER_VOICE` | `en_US-ryan-high` | Piper text-to-speech voice |
| `MYAGENT_WAKE_MODEL` | `tiny.en` | Lightweight Whisper model used for wake-word detection |
| `MYAGENT_MIC_THRESHOLD` | `0.012` | Microphone loudness threshold; raise it to reduce noise triggers or lower it if speech is missed |
| `MYAGENT_DEV` | `0` | Set to `1` to load the Vite development server in Electron |
| `MYAGENT_PYTHON` | Auto-detected | Optional path to the Python interpreter used by Electron |
| `MYAGENT_LOCAL_TOKEN` | Generated by Electron | Private local WebSocket session token; do not share or commit it |
| `MYAGENT_VISION_MODEL` | — | Optional Ollama vision model (for example `qwen2.5vl:7b`) so MyAgent can read screenshots |
| `MYAGENT_LLM_PROVIDER` | `ollama` | Active provider: `ollama`, `openrouter`, or `groq` |
| `OPENROUTER_API_KEY` | — | Optional OpenRouter key; keep it in the root `.env` file |
| `OPENROUTER_MODEL` | `nvidia/nemotron-3.5-lightning:free` | OpenRouter model ID |
| `GROQ_API_KEY` | — | Optional Groq API key |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Current Groq model default; Llama 3.3 70B Versatile was retired |

Legacy `MIMO_*` environment variable names are still accepted as fallbacks. A `MYAGENT_*` value takes precedence when both are set.

Agent action history is written to `agent/data/actions.log`. Local application data, such as preferences and the SQLite database, is stored under `agent/data/`.

## LLM providers and benchmarking

Ollama remains the default local provider. To use a cloud provider, copy the root
.env.example to .env, set the relevant API key, then set MYAGENT_LLM_PROVIDER to
openrouter or groq. Restart MyAgent after changing provider settings. Cloud keys stay
inside the Python agent and are never sent to the React renderer or included in prompts
or application logs.

OpenRouter's free Nemotron endpoint must be used only with synthetic or public data.
Do not send private source code, confidential tickets, credentials, voice recordings,
or personal data to that free endpoint. Provider availability and rate limits can change.

Run the benchmark from the repository root:

    python agent/scripts/benchmark_llms.py --runs 10 --warmup 1

It compares configured Ollama, Groq, and OpenRouter models on seven synthetic tasks:
ticket understanding, implementation planning, Python, HTML/CSS/JavaScript, debugging,
JSON structure, and a harmless function-call selection. It records each attempt, API
failures, latency P50/P95, streaming TTFT when available, provider-reported token counts,
tokens per second, output checks, and tool-call validity. JSON and CSV reports are saved
under agent/data/benchmarks/ (ignored by Git).

Warm-ups are excluded. Generated code is statically checked but never executed.
Benchmark tool calls are validated but never invoke real MyAgent tools. The benchmark
does not switch the production model automatically. Review the measured quality and
reliability before changing MYAGENT_LLM_PROVIDER.

## Safety and tool boundaries

MyAgent's agent uses a limited set of tools: web search, opening public websites, YouTube playback, games, timers, and scoped local-file operations.

Local-file access is disabled until you choose a folder under **Talk → Local folder access**. Each folder has independent Read and Write permissions; new grants are read-only. MyAgent can list one folder at a time and read UTF-8 text files. Create, replace, and delete operations are available only inside write-enabled folders and always require a separate confirmation. Whole drives, operating-system/application-data folders, common credential directories, secret files, network shares, and paths outside granted folders are refused. The agent does not scan folders recursively.

With **Computer control off (the default)**, MyAgent does not provide shell execution, arbitrary app launching, operating-system settings control, or credential-store access, and desktop launching is restricted to the explicit allowlist: Excel, Word, PowerPoint, Notepad, Calculator, and File Explorer. If you turn on **Computer control**, the model can also operate other applications through mouse, keyboard and window tools, always behind the backend policy, approval prompts and emergency stop described in [docs/COMPUTER_CONTROL.md](docs/COMPUTER_CONTROL.md). There is still no shell tool, and password managers and security tools stay off limits. Website destinations are restricted by the agent's URL safety checks; local addresses and `file://` URLs are not permitted.

The React interface displays state and sends commands to the local agent. Electron provides a native folder picker and a private session token only to its validated app windows; it does not expose filesystem APIs. The Python agent validates and performs every supported file operation. The WebSocket rejects clients without the matching session token before sending application data.

## Performance monitoring

The Python agent writes `[PERFORMANCE]` timing records to its normal application log. Each user workflow has an execution ID and a total duration in milliseconds and seconds. Timed stages include intent routing, quick commands, each Ollama request, confirmation waits, individual agent tools, and action-log persistence. Failed and cancelled stages and workflows are recorded without suppressing their errors.

HTTP requests are logged with method, route, status, request ID, and full response duration. Normal HTTP responses include an `X-Process-Time` header in milliseconds measured until response headers are sent; request logs include the full duration through the last response body chunk, including streaming responses. Request logs omit query strings and unmatched raw paths. Prompts, credentials, and user-provided request text are not included in performance logs.

## Project structure and character design

The character system is in `app/src/character/`. The active character is the Omar skin:

- `skins/omar/`: the active character, using the supplied 3D poses.
- `skins/critter/`: the original critter design, retained as an alternative.
- `skins/myagent/`: the earlier pocket-computer design, retained as an alternative.

Character skins use the shared character types and mood definitions. To change the active skin, update the export in `app/src/character/index.ts`.

The room and its day, focus-night, and break scenes are defined in `app/src/components/Room.tsx`.

## Design and development principles

1. **Limited authority:** MyAgent can only perform actions exposed through the agent's approved tools and explicit folder grants.
2. **Separation of concerns:** the UI displays state and sends commands; Electron exposes a folder picker, while the Python agent validates and performs file actions.
3. **Event-driven character behavior:** the character's mood reflects application events.
4. **Honest capabilities:** unfinished features are identified as planned rather than presented as working.
5. **Lightweight operation:** character motion uses CSS/SVG, and AI and voice models load locally as needed.