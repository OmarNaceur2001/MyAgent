import { RefreshCw, ShieldCheck } from "lucide-react";
import { useEffect } from "react";
import { CAPABILITY_TIERS, type Capability } from "../lib/events";
import { send, setPref, useMyAgent } from "../lib/store";

const CAPABILITIES: { id: Capability; label: string; detail: string }[] = [
  { id: "web_access", label: "Web search and websites", detail: "Search the web or open a requested site." },
  { id: "media", label: "YouTube media", detail: "Open requested media in the browser." },
  { id: "games", label: "MyAgent games", detail: "Open an in-app game." },
  { id: "timers", label: "Timers", detail: "Start or manage timers and Pomodoro sessions." },
  { id: "desktop_apps", label: "Allowlisted desktop apps", detail: "Open supported apps only." },
  { id: "local_files_read", label: "Read granted files", detail: "Requires a separate folder grant." },
  { id: "local_files_write", label: "Write granted files", detail: "Requires a writable folder and confirmation." },
  { id: "computer_observe", label: "Inspect computer state", detail: "Requires Computer Control to be enabled." },
  { id: "computer_reversible", label: "Reversible computer actions", detail: "Requires Computer Control to be enabled." },
  { id: "computer_confirmed", label: "Confirmed computer actions", detail: "Requires Computer Control and per-action confirmation." },
  { id: "screen_capture", label: "Screen capture", detail: "Not available yet; remains disabled." },
  { id: "window_text", label: "Window text", detail: "Requires Computer Control to be enabled." },
  { id: "camera", label: "Camera capture", detail: "Not available yet; remains disabled." },
  { id: "clipboard_read", label: "Read clipboard", detail: "Requires Computer Control and per-action confirmation." },
  { id: "gemini_text", label: "Send conversation text to Google", detail: "Required before Gemini Live can open a session or receive typed text." },
  { id: "gemini_audio", label: "Send microphone audio to Google", detail: "Required before Gemini Live can stream microphone audio." },
];

const PANIC_HOTKEYS = [
  ["CommandOrControl+Alt+Shift+X", "Ctrl/⌘ + Alt + Shift + X"],
  ["CommandOrControl+Shift+Escape", "Ctrl/⌘ + Shift + Esc"],
  ["CommandOrControl+Alt+Shift+P", "Ctrl/⌘ + Alt + Shift + P"],
  ["CommandOrControl+Alt+Shift+F12", "Ctrl/⌘ + Alt + Shift + F12"],
] as const;

export function SafetySettings() {
  const connected = useMyAgent((s) => s.connected);
  const permissions = useMyAgent((s) => s.capabilityPermissions);
  const entries = useMyAgent((s) => s.actionLog);
  const prefs = useMyAgent((s) => s.prefs);

  useEffect(() => {
    if (connected) {
      send("capability.permissions.list");
      send("action.log.list");
    }
  }, [connected]);

  return (
    <section className="safety-settings" aria-label="Safety and permissions">
      <div className="resource-heading">
        <div>
          <h3 className="sub">Permissions</h3>
          <p className="resource-description">
            Assistant capabilities start disabled. These grants do not replace folder grants,
            Computer Control mode, or required confirmations.
          </p>
        </div>
        <ShieldCheck size={22} aria-hidden />
      </div>
      <ul className="capability-list">
        {CAPABILITIES.map(({ id, label, detail }) => (
          <li key={id}>
            <label>
              <input
                type="checkbox"
                checked={permissions[id] ?? false}
                disabled={!connected || !(id in permissions)}
                onChange={(event) => send("capability.permissions.set", {
                  capability: id,
                  enabled: event.target.checked,
                })}
              />
              <span>
                <strong>{label}</strong>
                <small>{detail}</small>
              </span>
              <em>{CAPABILITY_TIERS[id]}</em>
            </label>
          </li>
        ))}
      </ul>

      <label className="voice-field">
        <span>PANIC global shortcut</span>
        <select
          value={prefs?.panic_hotkey ?? PANIC_HOTKEYS[0][0]}
          disabled={!prefs}
          onChange={(event) => setPref("panic_hotkey", event.target.value)}
        >
          {PANIC_HOTKEYS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <p className="resource-footnote">PANIC stops running actions, microphone capture, playback, and the Gemini session. It stays active until cleared.</p>

      <div className="action-log-heading">
        <h3 className="sub">Recent actions</h3>
        <button className="chip" type="button" onClick={() => send("action.log.list")} disabled={!connected}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>
      {entries.length === 0 ? (
        <p className="resource-empty">No actions have been logged.</p>
      ) : (
        <ol className="action-log">
          {entries.slice(-20).reverse().map((entry, index) => (
            <li key={`${entry.t}-${entry.tool}-${index}`} data-outcome={entry.outcome}>
              <strong>{entry.tool}</strong>
              <span>{entry.t} · {entry.outcome}</span>
              <p>{entry.result}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
