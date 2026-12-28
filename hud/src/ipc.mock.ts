// Mock IPC for `vite --mode mock` and vitest. Only reachable through the '@ipc' alias
// in vite.config.ts, so it never lands in a production build.
import sample from "../fixtures/status.sample.json";
import type { Board, CamiTasks, CommandResult, Counts, EventMap, Ipc, Panel, Settings, StatusPayload, UiStatus } from "./types";

type Call = { cmd: string; args: Record<string, unknown> };
type Handler = (p: never) => void;

const ALL: Panel[] = ["today", "builds", "ready", "needs", "activity"];

// The UI must never get ask_topic.
function redact(raw: unknown): UiStatus {
  const { ask_topic: _drop, ...rest } = (raw ?? {}) as Record<string, unknown>;
  return rest as UiStatus;
}
function counts(s: UiStatus): Counts {
  return {
    needs: s.needs?.length ?? 0,
    ready: s.ready?.length ?? 0,
    builds_running: (s.builds ?? []).filter((b) => b.state === "running").length,
  };
}
function payload(raw: unknown, changed: Panel[]): StatusPayload {
  const status = redact(raw);
  return { status, changed, counts: counts(status) };
}

// Small command parser, enough for the UI tests.
function parse(text: string): CommandResult {
  const t = text.trim().replace(/\s+/g, " ");
  if (!t) throw "empty command";
  if (t === "approve all") return { kind: "approve", body_preview: t };
  const it = /^(approve_item|skip_item) (\S+)$/.exec(t);
  if (it) {
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(it[2])) throw "question id must be 1-64 chars of A-Z a-z 0-9 _ -";
    return { kind: it[1], body_preview: t };
  }
  const m = /^answer (\S+) (.+)$/.exec(t);
  if (m) {
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(m[1])) throw "question id must be 1-64 chars of A-Z a-z 0-9 _ -";
    return { kind: "answer", body_preview: t };
  }
  if (t === "cami") throw "text must be 1-2000 characters";
  if (t.startsWith("ask ")) return { kind: "ask", body_preview: t };
  // Free text goes to Cami.
  return { kind: "cami", body_preview: t.startsWith("cami ") ? t : `cami ${t}` };
}

const DEFAULT_SETTINGS: Settings = {
  status_url: "http://127.0.0.1/status.json",
  ntfy_base: "http://127.0.0.1",
  has_password: true,
  has_ntfy_topic: true,
  voice: "nova",
  muted: false,
  wake_word: false,
  reduce_motion: false,
  cami_api_url: "", // no box in mock mode: an iframe to it would only log a failed request
  has_cami_password: true,
};

// Realistic Cami box data: 2 running (one owns the browser), 3 history.
const MOCK_TASKS: CamiTasks = {
  running: [
    {
      id: "t-rover-v2", goal: "What's going on with rover v2", step: "Reading the build log", tool: "Read",
      cost: 0.42, status: "running", mode: "cami", browser_owner: false, needs_approval: false, approval: null,
      log: ["Started", "Ran council.py thread rover-v2", "Found phase 3 of 5", "Reading the build log"],
      created: "2026-12-23T10:02:00Z", updated: "2026-12-23T10:03:10Z",
    },
    {
      id: "t-canvas-hw", goal: "Check Canvas for this week's homework", step: "Waiting for the login", tool: "browser",
      cost: 0.18, status: "waiting for you", mode: "human", browser_owner: true, needs_approval: false, approval: null,
      log: ["Opened canvas.example.edu", "Login page found", "Pinged your phone"],
      created: "2026-12-23T10:05:00Z", updated: "2026-12-23T10:05:40Z",
    },
  ],
  history: [
    { id: "t-lbo", goal: "Teach me LBOs in 5 minutes", status: "done", cost: 0.61, log: ["Done"] },
    { id: "t-motor", goal: "Draft a 2-channel motor driver schematic", status: "failed", cost: 1.9, log: ["KiCad ERC failed"] },
    { id: "t-gh", goal: "Open my notes repo on GitHub", status: "done", cost: 0, log: ["Opened"] },
  ],
  browser: { task_id: "t-canvas-hw", goal: "Check Canvas for this week's homework", mode: "human" },
  live_url: "/live",
};
let tasks: CamiTasks = structuredClone(MOCK_TASKS);

const handlers = new Map<keyof EventMap, Set<Handler>>();
const emit = <E extends keyof EventMap>(e: E, p: EventMap[E]) => handlers.get(e)?.forEach((h) => (h as (x: EventMap[E]) => void)(p));
// `?locked=1`: first launch (no status, no password/topic) so App's Settings gate shows before mount.
const LOCKED = typeof location !== "undefined" && new URLSearchParams(location.search).has("locked");
let current: StatusPayload | null = LOCKED ? null : payload(sample, ALL);
let settings: Settings = { ...DEFAULT_SETTINGS, ...(LOCKED && { has_password: false, has_ntfy_topic: false }) };
let mockTtsAudio: string | null = null;
let heard = "status";
const calls: Call[] = [];

const MOCK_BOARD: Board = {
  tasks: [
    { id: "b000001", title: "fix the noVNC connection", owner: "edith", status: "running", step: "2/4 reading logs",
      cost_usd: 0.42, created: "2026-12-26T12:00:00", updated: "2026-12-26T12:01:00",
      events: [{ at: "2026-12-26T12:00:00", who: "cami", what: "Cami handed a debug job to Edith" },
               { at: "2026-12-26T12:01:00", who: "edith", what: "step 2/4 reading logs" }] },
    { id: "b000002", title: "ask Jarvis how the traders did this week", owner: "jarvis", status: "done",
      cost_usd: 0, created: "2026-12-26T11:00:00", updated: "2026-12-26T11:05:00",
      events: [{ at: "2026-12-26T11:00:00", who: "karen", what: "approve jarvis: read-only question/report" }] },
  ],
  summary: ["Edith: fix the noVNC connection (running, 2/4 reading logs)", "Jarvis: ask Jarvis how the traders did this week (done)",
            "Karen: idle", "Scripts: idle"],
};
let board: Board = structuredClone(MOCK_BOARD);

export const hudMock = {
  calls,
  setBoard(b: Board) { board = b; },
  push(statusJson: unknown, changed: Panel[] = ALL) {
    current = payload(statusJson, changed);
    emit("status", current);
  },
  reply(text: string) { emit("reply", { text, ts: Math.floor(Date.now() / 1000) }); },
  voiceStart() { emit("voice-start", {}); },
  wake(heard = "hey cami") { emit("wake", { heard }); },
  conn(state: EventMap["conn"]["state"], detail = "") { emit("conn", { state, detail }); },
  setMockTts(base64Mp3: string | null) { mockTtsAudio = base64Mp3; },
  /** What the next listen_voice "hears" (native speech capture in the real app). */
  setHeard(text: string) { heard = text; },
  /** Test helper: start with no status and missing settings. */
  reset(opts: { status?: unknown | null; settings?: Partial<Settings> } = {}) {
    current = opts.status === null ? null : payload(opts.status ?? sample, ALL);
    settings = { ...DEFAULT_SETTINGS, ...opts.settings };
    mockTtsAudio = null;
    heard = "status";
    tasks = structuredClone(MOCK_TASKS);
    board = structuredClone(MOCK_BOARD);
    calls.length = 0;
  },
};
declare global { interface Window { __hudMock?: typeof hudMock } }
if (typeof window !== "undefined") window.__hudMock = hudMock;

const record = (cmd: string, args: Record<string, unknown> = {}) => calls.push({ cmd, args });

export const ipc: Ipc = {
  async getStatus() { record("get_status"); return current; },
  async runCommand(text) { record("run_command", { text }); return parse(text); },
  async speak(text) { record("speak", { text }); },
  async ttsAudio(text, voice) {
    record("tts_audio", { text, voice: voice ?? settings.voice });
    if (settings.muted) return null;
    return mockTtsAudio;
  },
  async stopSpeaking() { record("stop_speaking"); },
  async listenVoice() { record("listen_voice"); return heard; },
  async stopListening() { record("stop_listening"); },
  async getHostedUiInfo() { record("get_hosted_ui_info"); return { available: false, version: null }; },
  async checkUpdate() {
    record("check_update");
    // `?update=1` in mock mode shows the update banner, for layout tests and screenshots.
    const on = typeof location !== "undefined" && new URLSearchParams(location.search).has("update");
    return on ? { available: true, version: "0.7.0", notes: null } : { available: false, version: null, notes: null };
  },
  async installUpdate() { record("install_update"); return false; },
  async getSettings() { record("get_settings"); return { ...settings }; },
  async openUrl(url) { calls.push({ cmd: "open_url", args: { url } }); },
  async openTarget(action) { record("open_target", { action }); },
  async camiTasks() { record("cami_tasks"); return structuredClone(tasks); },
  async camiBoard() { record("cami_board"); return structuredClone(board); },
  async camiApprove(id) { record("cami_approve", { id }); return { ok: true }; },
  async camiAnswer(boardId, text) { record("cami_answer", { boardId, text }); return { ok: true }; },
  async camiStop(id) {
    record("cami_stop", { id });
    const t = tasks.running.find((x) => x.id === id);
    if (!t) return { error: "no such task" };
    tasks.running = tasks.running.filter((x) => x.id !== id);
    tasks.history.unshift({ ...t, status: "stopped" });
    if (tasks.browser?.task_id === id) tasks.browser = null;
    return { ok: true, task: t };
  },
  async camiTakeover() {
    record("cami_takeover");
    if (!tasks.browser) return { error: "no task owns the browser" };
    tasks.browser = { ...tasks.browser, mode: "human" };
    return { ok: true };
  },
  async camiHandback() {
    record("cami_handback");
    if (!tasks.browser) return { error: "no task owns the browser" };
    tasks.browser = { ...tasks.browser, mode: "cami" };
    return { ok: true };
  },
  async realtimeSession(model, voice) {
    record("realtime_session", { model, voice });
    return { client_secret: "ek_mock", expires_at: Math.floor(Date.now() / 1000) + 60, model: model.includes("mini") ? "gpt-realtime-mini" : "gpt-realtime" };
  },
  async camiAct(text) {
    record("cami_act", { text });
    if (/^(approve|submit|send|delete|push|buy)\b/i.test(text))
      return { say: "That needs your tap. It's waiting in Ready.", show: "", action: null, task_id: null, needs_approval: true };
    return { say: "On it. I'll tell you when it's done.", show: "", action: { runner: text }, task_id: null, needs_approval: false };
  },
  async wakeStart() { record("wake_start"); },
  async wakeStop() { record("wake_stop"); },
  async saveSettings(s) {
    // Record only which fields were sent, never the secret values themselves.
    record("save_settings", { fields: Object.keys(s).sort() });
    settings = {
      status_url: s.status_url ?? settings.status_url,
      ntfy_base: s.ntfy_base ?? settings.ntfy_base,
      has_password: settings.has_password || !!s.password,
      has_ntfy_topic: settings.has_ntfy_topic || !!s.ntfy_topic,
      voice: s.voice ?? settings.voice,
      muted: s.muted ?? settings.muted,
      wake_word: s.wake_word ?? settings.wake_word,
      reduce_motion: s.reduce_motion ?? settings.reduce_motion,
      cami_api_url: s.cami_api_url ?? settings.cami_api_url,
      has_cami_password: settings.has_cami_password || !!s.cami_api_password,
    };
  },
  async on(event, handler) {
    if (!handlers.has(event)) handlers.set(event, new Set());
    const set = handlers.get(event)!;
    set.add(handler as Handler);
    if (event === "conn") queueMicrotask(() => (handler as Handler)({ state: "live", detail: "" } as never));
    return () => { set.delete(handler as Handler); };
  },
};
