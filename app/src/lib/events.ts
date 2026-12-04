// Event contract between the agent and the UI.
// Source of truth: docs/events.md (mirrored in agent/myagent_agent/events.py).

export type AgentState =
  | "idle"
  | "listening"
  | "thinking"
  | "working"
  | "speaking"
  | "waiting_confirmation"
  | "error";

export type Tone = "neutral" | "happy" | "confused" | "sad";

export type TimerKind = "focus" | "short_break" | "long_break" | "timer";

export type Timer = {
  id: string;
  kind: TimerKind;
  label: string;
  duration_s: number;
  remaining_s: number;
  status: "running" | "paused";
  ends_at: number | null;
  cycle: number;
  cycles_before_long: number;
};

export type Features = {
  timer: boolean;
  router: boolean;
  voice: boolean;
  tts: boolean;
  wake: boolean;
  llm: boolean;
  vision: boolean;
  computer: boolean;
  computer_control?: boolean; // optional packages for mouse/keyboard/window control are installed
};

export type ControlMode = "off" | "assisted" | "trusted";
export type ComputerState = {
  mode: ControlMode;
  stopped: boolean;
  trusted_seconds_left: number;
  backend: string;
  windows: boolean; // can see and manage windows (Windows only)
  vision: boolean; // a local vision model is configured
};

export type Stats = { focus_minutes_today: number; sessions_today: number; coins: number };

export type PlanStep = { id: string; title: string };
export type StepStatus = "pending" | "running" | "done" | "unverified" | "failed" | "skipped" | "ask" | "started";

export type AgentEvent =
  | { type: "hello"; payload: { version: string; features: Features } }
  | { type: "agent.status"; payload: { state: AgentState; detail?: string | null } }
  | { type: "agent.transcript"; payload: { text: string; final: boolean } }
  | { type: "agent.message"; payload: { text: string; tone?: Tone } }
  | { type: "agent.plan"; payload: { task_id: string; goal: string; steps: PlanStep[] } }
  | { type: "agent.step"; payload: { task_id: string; step_id: string; title: string; status: StepStatus; note?: string | null } }
  | { type: "agent.confirm"; payload: { request_id: string; action: string; details: string; fingerprint: string } }
  | { type: "agent.confirm_closed"; payload: { request_id: string } }
  | { type: "agent.done"; payload: { task_id: string; ok: boolean; summary: string } }
  | { type: "timer.state"; payload: { timer: Timer | null } }
  | { type: "timer.done"; payload: { kind: TimerKind; label: string; next_kind?: TimerKind | null } }
  | { type: "stats"; payload: Stats }
  | { type: "game.open"; payload: { game: GameId } }
  | { type: "agent.wake"; payload: Record<string, never> }
  | { type: "prefs"; payload: Prefs }
  | { type: "resource.permissions"; payload: { grants: ResourceGrant[] } }
  | { type: "capability.permissions"; payload: { permissions: Record<string, boolean> } }
  | { type: "action.log"; payload: { entries: ActionLogEntry[] } }
  | { type: "computer.state"; payload: ComputerState }
  | { type: "music.playing"; payload: { title: string; query: string } }
  | { type: "error"; payload: { message: string } }
  | {
      type: "engine.status";
      payload: {
        engine: "local" | "gemini_live";
        state: "local" | "connecting" | "connected" | "fallback" | "closed";
        data_shared: boolean;
        audio_streaming: boolean;
        key_present: boolean;
        model?: string | null;
        reason?: string | null;
      };
    }
  | { type: "live.tool_call"; payload: { call_id: string; name: string; behavior: "BLOCKING" | "NON_BLOCKING" } }
  | { type: "live.tool_result"; payload: { call_id: string; name: string; ok: boolean; summary: string } };

export type GameId = "tictactoe" | "rps" | "memory";

export type Prefs = {
  wake_word: boolean;
  speak_replies: boolean;
  voice_engine: "local" | "gemini_live";
  gemini_live_model: string;
  panic_hotkey: string;
  panic_active: boolean;
};
export type EngineStatus = Extract<AgentEvent, { type: "engine.status" }>["payload"];
export type ResourceGrant = { path: string; read: boolean; write: boolean };
export type ActionLogEntry = {
  t: string;
  tool: string;
  args: Record<string, unknown>;
  ok: boolean;
  outcome: "done" | "unverified" | "failed" | "ask" | "started";
  result: string;
};
export const CAPABILITY_TIERS = {
  web_access: "T0",
  media: "T1",
  games: "T1",
  timers: "T1",
  desktop_apps: "T1",
  local_files_read: "T0",
  local_files_write: "T2",
  computer_observe: "T0",
  computer_reversible: "T1",
  computer_confirmed: "T2",
  screen_capture: "T0",
  window_text: "T0",
  camera: "T0",
  clipboard_read: "T2",
  gemini_text: "T2",
  gemini_audio: "T2",
} as const;
export type Capability = keyof typeof CAPABILITY_TIERS;

export type CommandName =
  | "say"
  | "timer.start"
  | "pomodoro.start"
  | "timer.pause"
  | "timer.resume"
  | "timer.stop"
  | "timer.skip"
  | "voice.start"
  | "voice.stop"
  | "voice.hush"
  | "game.result"
  | "prefs.set"
  | "resources.list"
  | "resources.grant"
  | "resources.update"
  | "resources.revoke"
  | "capability.permissions.list"
  | "capability.permissions.set"
  | "action.log.list"
  | "panic"
  | "panic.reset"
  | "computer.set_mode"
  | "computer.stop"
  | "computer.status"
  | "confirm.reply"
  | "agent.cancel";
