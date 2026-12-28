import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { ipc } from "@ipc";
import cfg from "../realtime.json";
import { createGate, type Gate, type Mode } from "../conversation";
import { startRealtime, type VoiceState } from "../realtime";

export const TASK_POLL_MS = 5000;
const KEY = { micOff: "cami.micOff", model: "cami.model", voice: "cami.voice" };
const LABEL: Record<string, string> = {
  off: "Mic off", standby: 'Waiting for "Hey Cami"', connecting: "Connecting",
  listening: "Listening", thinking: "Thinking", speaking: "Speaking",
};

// Saved ids are checked against realtime.json so a removed model or voice falls back to the default.
const load = (key: string, ids: string[], dflt: string) => {
  const v = localStorage.getItem(key);
  return v && ids.includes(v) ? v : dflt;
};

export function VoicePanel() {
  const [mode, setMode] = useState<Mode>("off");
  const [vstate, setVstate] = useState<VoiceState>("listening");
  const [micOff, setMicOff] = useState(() => localStorage.getItem(KEY.micOff) === "1");
  const [model, setModel] = useState(() => load(KEY.model, cfg.models.map((m) => m.id), cfg.default_model));
  const [voice, setVoice] = useState(() => load(KEY.voice, cfg.voices.map((v) => v.id), cfg.default_voice));
  const [effective, setEffective] = useState("");
  const [line, setLine] = useState("");
  const [latency, setLatency] = useState<number | null>(null);
  const [error, setError] = useState("");

  // The gate lives for the panel's life; it reads the current model/voice through a ref.
  const pick = useRef({ model, voice });
  pick.current = { model, voice };
  const gateRef = useRef<Gate | null>(null);
  if (!gateRef.current) {
    const gate: Gate = createGate({
      startSession: () => {
        setError("");
        setVstate("listening");
        return startRealtime({
          ...pick.current,
          onState: (s) => (s === "closed" ? gate.hangUp() : s !== "connecting" && setVstate(s)),
          onTranscript: (role, text) => setLine(`${role === "user" ? "You" : "Cami"}: ${text}`),
          onActivity: () => gate.activity(),
          onLatency: setLatency,
          onModel: setEffective,
          onError: setError,
        });
      },
      // The Mac shell runs the wake listener itself; the web ipc would only report "needs the Mac app".
      wakeStart: () => (window.__CAMI_NATIVE__ ? Promise.resolve() : ipc.wakeStart()),
      wakeStop: () => ipc.wakeStop(),
      // Paint "connecting" now: a fast failure (no API key) would otherwise batch it away and Talk looks dead.
      onMode: (m) => (m === "connecting" ? flushSync(() => setMode(m)) : setMode(m)),
      onError: setError,
    });
    gateRef.current = gate;
  }
  const gate = gateRef.current;

  useEffect(() => {
    if (!micOff) gate.start();
    const offs = [
      ipc.on("wake", () => gate.wake()),
      ipc.on("wake-error", (p) => setError(p.message)),
    ];
    // Mac shell: Option+Space and the native "Hey Cami" dispatch this; same as pressing Talk.
    const talk = () => gate.talkNow();
    window.addEventListener("cami:talk", talk);
    return () => {
      window.removeEventListener("cami:talk", talk);
      gate.setMicOff(true);
      offs.forEach((o) => void o.then((f) => f()));
    };
    // Mount/unmount only: later mic changes go through toggleMic.
  }, [gate]);

  // While talking, tell Cami when a task that was running finishes so she can say so.
  useEffect(() => {
    if (mode !== "conversation") return;
    let running: Map<string, string> | null = null;
    const poll = async () => {
      try {
        const t = await ipc.camiTasks();
        if (running) {
          const all = [...t.running, ...t.history];
          for (const [id, goal] of running) {
            const now = all.find((x) => x.id === id);
            if (now?.status && now.status !== "running") gate.session?.notify(`${goal} is ${now.status}`);
          }
        }
        running = new Map(t.running.filter((x) => (x.status ?? "running") === "running").map((x) => [x.id, x.goal]));
      } catch {
        // the Tasks panel already shows box errors
      }
    };
    void poll();
    const id = window.setInterval(() => void poll(), TASK_POLL_MS);
    return () => window.clearInterval(id);
  }, [mode, gate]);

  const toggleMic = () => {
    const off = !micOff;
    setMicOff(off);
    localStorage.setItem(KEY.micOff, off ? "1" : "0");
    gate.setMicOff(off);
  };
  const choose = (key: string, v: string, set: (v: string) => void) => { set(v); localStorage.setItem(key, v); };

  const shown = mode === "conversation" ? vstate : mode;
  const full = model !== cfg.models[0].id;
  return (
    <section className="voice" data-testid="voice-panel" aria-label="Voice">
      <div className="voice-row">
        <span className={`voice-indicator voice-${shown}`} data-testid="voice-indicator" data-mode={shown} role="status" aria-live="polite">
          <i className="voice-dot" aria-hidden="true" />{LABEL[shown]}
        </span>
        <span className="spacer" />
        <button type="button" className="btn btn-xs" data-testid="talk" disabled={mode !== "standby"}
          onClick={() => gate.talkNow()} title="Talk without the wake word">Talk</button>
        <button type="button" className={`btn btn-xs${micOff ? " btn-muted" : ""}`} data-testid="mic-toggle"
          aria-pressed={!micOff} aria-label={micOff ? "Turn mic on" : "Turn mic off"} onClick={toggleMic}>
          {micOff ? "Mic off" : "Mic on"}
        </button>
      </div>
      <div className="voice-row">
        <button type="button" className="btn btn-xs" data-testid="model-toggle" aria-label={`Model: ${full ? "Full" : "Mini"}, switch`}
          onClick={() => choose(KEY.model, cfg.models[full ? 0 : 1].id, setModel)}>
          {full ? "Full" : "Mini"}
        </button>
        <label className="voice-pick">
          <span className="muted">Voice</span>
          <select data-testid="voice-picker" value={voice} onChange={(e) => choose(KEY.voice, e.target.value, setVoice)}>
            {cfg.voices.map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}
          </select>
        </label>
        {effective && <small className="muted" data-testid="voice-model">{effective}</small>}
        {latency !== null && <small className="muted" data-testid="voice-latency">first audio {Math.round(latency)} ms</small>}
      </div>
      {line && <p className="voice-line" data-testid="voice-line">{line}</p>}
      {error && <p className="result" data-testid="voice-error">{error}</p>}
    </section>
  );
}
