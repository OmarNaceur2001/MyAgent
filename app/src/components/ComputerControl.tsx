import { MonitorCog, OctagonX } from "lucide-react";
import { useEffect, useState } from "react";
import type { ControlMode } from "../lib/events";
import { send, useMyAgent } from "../lib/store";

const MODES: { mode: ControlMode; title: string; body: string }[] = [
  { mode: "off", title: "Off", body: "MyAgent cannot touch the mouse, keyboard or other apps." },
  {
    mode: "assisted",
    title: "Assisted",
    body: "MyAgent can look at windows and do ordinary clicking and typing. It asks first for anything risky.",
  },
  {
    mode: "trusted",
    title: "Trusted for 30 minutes",
    body: "Skips the routine questions for half an hour. Sending, paying, deleting, terminals and settings still ask.",
  },
];

function minutesLeft(seconds: number) {
  return Math.max(1, Math.ceil(seconds / 60));
}

export function ComputerControl() {
  const connected = useMyAgent((s) => s.connected);
  const features = useMyAgent((s) => s.features);
  const state = useMyAgent((s) => s.computer);
  const [now, setNow] = useState(Date.now());

  // Refresh once a trusted session should have run out, so the UI never claims a stale mode.
  useEffect(() => {
    if (state?.mode !== "trusted") return;
    const id = setInterval(() => setNow(Date.now()), 15_000);
    return () => clearInterval(id);
  }, [state?.mode]);
  useEffect(() => {
    if (state?.mode === "trusted" && state.trusted_seconds_left > 0) {
      const id = setTimeout(() => send("computer.status"), state.trusted_seconds_left * 1000 + 500);
      return () => clearTimeout(id);
    }
  }, [state?.mode, state?.trusted_seconds_left, now]);

  const installed = features?.computer_control ?? false;
  const active = !!state && state.mode !== "off" && !state.stopped;

  return (
    <section className="resource-settings computer-control" aria-label="Computer control">
      <div className="resource-heading">
        <div>
          <h3 className="sub">Computer control</h3>
          <p className="resource-description">
            Let MyAgent use your computer the way you do: see windows, click, type and open apps. It is off until you turn it on.
          </p>
        </div>
        <MonitorCog size={22} aria-hidden />
      </div>

      {!installed && (
        <p className="resource-notice" role="status">
          The control packages aren't installed. In <code>agent/.venv</code> run{" "}
          <code>python -m pip install -r requirements-computer.txt</code>, then restart MyAgent.
        </p>
      )}

      <div className="mode-list" role="radiogroup" aria-label="Control mode">
        {MODES.map((m) => (
          <label key={m.mode} className="mode-option" data-selected={state?.mode === m.mode && !state.stopped}>
            <input
              type="radio"
              name="computer-mode"
              checked={state?.mode === m.mode && !state?.stopped}
              disabled={!connected || !installed}
              onChange={() => send("computer.set_mode", { mode: m.mode, minutes: 30 })}
            />
            <span>
              <strong>{m.title}</strong>
              <small className="muted">{m.body}</small>
            </span>
          </label>
        ))}
      </div>

      {state?.stopped && (
        <p className="resource-notice" role="alert">
          Emergency stop is active. Choose a mode above to let MyAgent continue.
        </p>
      )}
      {state?.mode === "trusted" && !state.stopped && (
        <p className="resource-footnote">Trusted mode ends in about {minutesLeft(state.trusted_seconds_left)} min.</p>
      )}

      <button className="btn-primary btn-danger btn-sm" type="button" onClick={() => send("computer.stop")} disabled={!connected || !active}>
        <OctagonX size={17} /> Emergency stop
      </button>
      <p className="resource-footnote">
        Shortcut from any app: <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>X</kbd>. You can also slam the mouse into a screen corner to abort the action in progress.
      </p>

      {state && (
        <p className="resource-footnote">
          Window awareness: {state.windows ? "on" : "off (Windows only; I will ask more often)"} · Screen vision:{" "}
          {state.vision ? "on" : "off (set MYAGENT_VISION_MODEL to enable)"}
        </p>
      )}
      <p className="resource-footnote">
        Always asks before: sending or paying, deleting, installing, anything typed into a terminal, system settings. Never opens
        password managers or security tools, never types into password fields, never uses lock or sign-out shortcuts.
      </p>
    </section>
  );
}
