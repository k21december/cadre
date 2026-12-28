// Conversation gate: decides when audio may leave the Mac.
// off -> mic off. standby -> only the on-device wake listener runs, startSession is never called.
// connecting/conversation -> a realtime session owns the mic; 20 s of silence drops back to standby.
import cfg from "./realtime.json";
import type { RealtimeSession } from "./realtime";

export type Mode = "off" | "standby" | "connecting" | "conversation";

export interface GateDeps {
  startSession(): Promise<RealtimeSession>;
  wakeStart(): Promise<void>;
  wakeStop(): Promise<void>;
  onMode(mode: Mode): void;
  onError?(msg: string): void;
  silenceMs?: number;
  setTimeout?(fn: () => void, ms: number): unknown;
  clearTimeout?(id: unknown): void;
}

export type Gate = ReturnType<typeof createGate>;

export function createGate(d: GateDeps) {
  const silenceMs = d.silenceMs ?? cfg.silence_ms;
  const later = d.setTimeout ?? ((fn: () => void, ms: number) => setTimeout(fn, ms));
  const cancel = d.clearTimeout ?? ((id: unknown) => clearTimeout(id as ReturnType<typeof setTimeout>));
  let mode: Mode = "off";
  let session: RealtimeSession | null = null;
  let timer: unknown = null;
  let gen = 0; // bumped on mic-off so a session that arrives late is closed, not adopted

  const err = (e: unknown) => d.onError?.(String(e instanceof Error ? e.message : e).replace(/^Error:\s*/i, ""));
  const set = (m: Mode) => { mode = m; d.onMode(m); };
  const clearTimer = () => { if (timer !== null) { cancel(timer); timer = null; } };
  const arm = () => { clearTimer(); timer = later(hangUp, silenceMs); };
  const standby = () => { set("standby"); d.wakeStart().catch(err); };

  function hangUp() {
    if (mode !== "conversation") return;
    clearTimer();
    session?.close();
    session = null;
    standby();
  }

  async function open() {
    if (mode !== "standby") return; // ignores wake while connecting/in conversation: no double session
    const my = ++gen;
    set("connecting");
    // The native recognizer and WebRTC share the mic, so the wake listener stops first.
    await d.wakeStop().catch(() => {});
    try {
      const s = await d.startSession();
      if (my !== gen) { s.close(); return; }
      session = s;
      set("conversation");
      arm();
    } catch (e) {
      if (my !== gen) return;
      err(e);
      standby();
    }
  }

  return {
    get mode() { return mode; },
    get session() { return session; },
    start() { if (mode === "off") standby(); },
    wake() { void open(); },
    /** Manual Talk button: same as hearing the wake word. */
    talkNow() { void open(); },
    /** Any speech or reply in the session; follow-ups need no wake word while this keeps firing. */
    activity() { if (mode === "conversation") arm(); },
    /** The session ended on its own (network drop, server close). */
    hangUp,
    setMicOff(off: boolean) {
      if (!off) { if (mode === "off") standby(); return; }
      if (mode === "off") return;
      gen++;
      clearTimer();
      session?.close();
      session = null;
      set("off");
      d.wakeStop().catch(err);
    },
  };
}
