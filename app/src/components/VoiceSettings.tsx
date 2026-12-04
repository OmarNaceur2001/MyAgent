import { useEffect, useState } from "react";
import { sfx } from "../lib/sfx";
import { setPref, useMyAgent } from "../lib/store";
import { Toggle } from "./Toggle";

const FALLBACK_REASONS: Record<string, string> = {
  no_key: "API key missing",
  rejected_key: "API key rejected",
  unknown_model: "unknown model",
  quota: "quota exhausted",
  network: "network failure",
  permission_not_granted: "Google sharing permission disabled",
};

// Voice & sound switches. Wake word and spoken replies live in the agent
// (they control the mic and speaker there); sound effects are per window.
export function VoiceSettings() {
  const prefs = useMyAgent((s) => s.prefs);
  const features = useMyAgent((s) => s.features);
  const engineStatus = useMyAgent((s) => s.engineStatus);
  const [muted, setMuted] = useState(sfx.muted);
  const [modelDraft, setModelDraft] = useState("");
  const engineLabel = engineStatus?.state === "connected" ? "Gemini Live connected"
    : engineStatus?.state === "connecting" ? "Gemini Live connecting"
      : engineStatus?.state === "fallback"
        ? `Local fallback (${FALLBACK_REASONS[engineStatus.reason ?? ""] ?? "unavailable"})`
        : engineStatus?.engine === "gemini_live" && engineStatus.state === "closed"
          ? "Gemini Live closed"
          : "Local";

  useEffect(() => {
    if (prefs?.gemini_live_model) setModelDraft(prefs.gemini_live_model);
  }, [prefs?.gemini_live_model]);

  useEffect(() => {
    const off = sfx.onChange(setMuted);
    return () => {
      off();
    };
  }, []);

  return (
    <section className="settings" aria-label="Voice and sound">
      <h3 className="sub">Voice and sound</h3>
      <Toggle
        label="“Hey MyAgent”"
        hint={features?.wake ? "Say his name to talk, no button needed" : "Needs the voice setup (see README)"}
        checked={!!prefs?.wake_word && !!features?.wake}
        disabled={!features?.wake || !prefs}
        onChange={(v) => setPref("wake_word", v)}
      />
      <Toggle
        label="Speak replies"
        hint={features?.tts ? "MyAgent answers out loud" : "Needs the voice setup (see README)"}
        checked={!!prefs?.speak_replies && !!features?.tts}
        disabled={!features?.tts || !prefs}
        onChange={(v) => setPref("speak_replies", v)}
      />
      <Toggle label="Sound effects" hint="Boops, clicks and jingles" checked={!muted} onChange={(v) => sfx.setMuted(!v)} />
      <label className="voice-field">
        <span>Voice engine</span>
        <select
          value={prefs?.voice_engine ?? "local"}
          disabled={!prefs}
          onChange={(event) => {
            const value = event.target.value;
            if (value === "local" || value === "gemini_live") setPref("voice_engine", value);
          }}
        >
          <option value="local">Local (private)</option>
          <option value="gemini_live">Gemini Live</option>
        </select>
      </label>
      <label className="voice-field">
        <span>Gemini Live model</span>
        <input
          value={modelDraft}
          disabled={!prefs}
          maxLength={128}
          pattern="[A-Za-z0-9._/-]+"
          onChange={(event) => setModelDraft(event.target.value)}
          onBlur={() => {
            const model = modelDraft.trim();
            if (model && model !== prefs?.gemini_live_model) setPref("gemini_live_model", model);
            else setModelDraft(prefs?.gemini_live_model ?? "gemini-3.8-live");
          }}
        />
      </label>
      <div className={`engine-indicators engine-${engineStatus?.state ?? "local"}`} aria-live="polite">
        <p><strong>Engine:</strong> {engineLabel}</p>
        <p><strong>API key:</strong> {engineStatus
          ? engineStatus.key_present ? "Found (value hidden)" : "Not found"
          : "Checking"}
        </p>
        <p><strong>Session:</strong> {engineStatus?.data_shared
          ? "Open — text chat is sent to Google"
          : engineStatus?.state === "connecting" && engineStatus.engine === "gemini_live"
            ? "Connecting — session setup may be sent to Google"
            : "Closed — text stays local"}
        </p>
        <p><strong>Microphone:</strong> {engineStatus?.audio_streaming
          ? "Sending audio to Google"
          : "Not streaming"}
        </p>
      </div>
      <p className="kbd-hint muted">
        <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>Space</kbd> talk from anywhere · <kbd>Esc</kbd> stop
      </p>
    </section>
  );
}
