import type {
  Activity,
  Board,
  Build,
  CamiActionResult,
  CamiActResult,
  CamiTasks,
  Counts,
  Events,
  HostedUiInfo,
  Ipc,
  Need,
  NowData,
  Panel,
  PlanItem,
  ReadyItem,
  Settings,
  SettingsInput,
  Status,
  StatusPayload,
  UpdateInfo,
} from "./types";

const LS_PW = "cami_hud_pw_v1";
const LS_SETTINGS = "cami_hud_settings_v1";
const DEFAULT_STATUS_URL = "../data/council/status.json";
const DEFAULT_NTFY_BASE = "https://ntfy.sh";
// Box API address, e.g. https://your-box.your-tailnet.ts.net. Set it in Settings, or at build time with VITE_CAMI_URL.
// A saved http:// address is mixed content on an https HUD, so the browser blocks it: use the default there.
const DEFAULT_CAMI_URL: string = import.meta.env.VITE_CAMI_URL || "";
const camiUrl = (saved?: string) =>
  saved && !(location.protocol === "https:" && saved.startsWith("http:")) ? saved : DEFAULT_CAMI_URL;
const POLL_MS = 25000;
const MAC_ONLY = "realtime voice needs the Mac app";
const WAKE_MAC_ONLY = "wake word needs the Mac app";

interface StoredPrefs {
  status_url?: string;
  ntfy_base?: string;
  voice?: "nova" | "shimmer" | "coral";
  muted?: boolean;
  wake_word?: boolean;
  reduce_motion?: boolean;
  cami_api_url?: string;
}

interface EnvelopeV1 {
  v: number;
  alg: string;
  kdf: string;
  iter: number;
  salt: string;
  iv: string;
  ct: string;
}

const LS_CAMI_PW = "cami_api_pw_v1";
function camiPassword(): string | null {
  try { return localStorage.getItem(LS_CAMI_PW); } catch { return null; }
}

// Bearer token from POST /api/login, kept in memory only; a 401 logs in once more.
let camiToken: string | null = null;
async function camiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const pw = camiPassword();
  if (!pw) throw new Error("set the Cami password in Settings");
  const base = camiUrl(loadPrefs().cami_api_url).trim().replace(/\/+$/, "");
  if (!base) throw new Error("set the Cami address in Settings");   // never post the password to the HUD's own host
  for (let attempt = 0; ; attempt++) {
    if (!camiToken) {
      const r = await fetch(`${base}/api/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: pw }),
      });
      const j = (await r.json().catch(() => ({}))) as { ok?: boolean; token?: string };
      if (!r.ok || !j.ok || !j.token) throw new Error("Cami login refused: check the Cami password in Settings");
      camiToken = j.token;
    }
    const r = await fetch(`${base}${path}`, {
      ...init,
      cache: "no-store",
      headers: { ...(init.headers as Record<string, string>), Authorization: `Bearer ${camiToken}` },
    });
    if (r.status === 401 && attempt === 0) { camiToken = null; continue; }
    return r;
  }
}

async function camiPost(path: string): Promise<CamiActionResult> {
  try {
    const r = await camiFetch(path, { method: "POST" });
    const j = (await r.json().catch(() => ({}))) as Record<string, unknown>;
    return r.ok ? ({ ok: true, ...j } as CamiActionResult) : { ok: false, error: String(j.error || `Cami API HTTP ${r.status}`) };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

type Handler<K extends keyof Events> = (payload: Events[K]) => void;

const listeners: { [K in keyof Events]?: Set<Handler<K>> } = {};
function emit<K extends keyof Events>(event: K, payload: Events[K]) {
  const set = listeners[event];
  if (!set) return;
  for (const fn of set) {
    try {
      fn(payload);
    } catch {
      // ignore subscriber errors
    }
  }
}

let sessionPassword = "";
let askTopic = "";
let councilPin = "";
let vapidPublicKey = "";
let lastPayload: StatusPayload | null = null;
let lastAuthError = "";
let pollTimer: number | null = null;
let sse: EventSource | null = null;
let sseTopic = "";
const seenReplyIds = new Set<string>();

function loadPrefs(): StoredPrefs {
  try {
    return JSON.parse(localStorage.getItem(LS_SETTINGS) || "{}") as StoredPrefs;
  } catch {
    return {};
  }
}

function savePrefs(patch: StoredPrefs) {
  const cur = loadPrefs();
  localStorage.setItem(LS_SETTINGS, JSON.stringify({ ...cur, ...patch }));
}

export function getSavedPassword(): string {
  if (sessionPassword) return sessionPassword;
  try {
    return localStorage.getItem(LS_PW) || "";
  } catch {
    return "";
  }
}

export function setPassword(pw: string, remember: boolean) {
  sessionPassword = pw;
  try {
    if (remember && pw && localStorage.getItem(LS_PW) !== pw) {
      localStorage.setItem(LS_PW, pw);
      // Mac shell: a newly typed password also goes to the Keychain (bridge seeds it on the next launch).
      void window.__CAMI_NATIVE__?.saveSettings({ password: pw }).catch(() => undefined);
    }
    else if (!pw) localStorage.removeItem(LS_PW);
  } catch {
    // ignore storage errors
  }
}

export function clearPassword() {
  sessionPassword = "";
  askTopic = "";
  councilPin = "";
  vapidPublicKey = "";
  lastPayload = null;
  try {
    localStorage.removeItem(LS_PW);
  } catch {
    // ignore
  }
  stopSse();
  emit("conn", { state: "error", detail: "locked" });
}

export function getAuthError(): string {
  return lastAuthError;
}

function b64ToBytes(b64: string): Uint8Array<ArrayBuffer> {
  const bin = atob(b64);
  const out = new Uint8Array(new ArrayBuffer(bin.length));
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function urlB64ToBytes(b64url: string): Uint8Array<ArrayBuffer> {
  const pad = "=".repeat((4 - (b64url.length % 4)) % 4);
  const b64 = (b64url + pad).replace(/-/g, "+").replace(/_/g, "/");
  return b64ToBytes(b64);
}

async function decryptEnvelope(env: EnvelopeV1, password: string): Promise<string> {
  if (!env || env.v !== 1 || env.alg !== "AES-256-GCM") {
    throw new Error("Unsupported status envelope");
  }
  const enc = new TextEncoder();
  const baseKey = await crypto.subtle.importKey(
    "raw",
    enc.encode(password),
    "PBKDF2",
    false,
    ["deriveKey"]
  );
  const aesKey = await crypto.subtle.deriveKey(
    {
      name: "PBKDF2",
      salt: b64ToBytes(env.salt),
      iterations: env.iter,
      hash: "SHA-256",
    },
    baseKey,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );
  const plainBuf = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: b64ToBytes(env.iv) },
    aesKey,
    b64ToBytes(env.ct)
  );
  return new TextDecoder().decode(plainBuf);
}

function normalizeCouncil(raw: Record<string, unknown>): {
  status: Status;
  counts: Counts;
  ask_topic: string;
  council_pin: string;
  vapid_public_key: string;
} {
  const generated_at = String(raw.generated_at || raw.updated || "");

  // today.plan
  let today = raw.today as Status["today"];
  if (!today && ("plan" in raw || "plan_actions" in raw)) {
    const plan: PlanItem[] = [];
    if (typeof raw.plan === "string" && raw.plan.trim()) {
      plan.push({ id: "plan", title: raw.plan.trim(), detail: raw.plan.trim() });
    }
    if (Array.isArray(raw.plan_actions)) {
      raw.plan_actions.forEach((a, i) => {
        let title = "";
        if (typeof a === "string") title = a;
        else if (a && typeof a === "object") {
          const obj = a as Record<string, unknown>;
          title = String(obj.title || obj.text || obj.do || obj.action || JSON.stringify(a));
        } else {
          title = String(a);
        }
        plan.push({ id: `plan-${i + 1}`, title, detail: typeof a === "string" ? a : JSON.stringify(a) });
      });
    }
    today = { plan };
  }

  // builds
  const builds: Build[] = Array.isArray(raw.builds)
    ? (raw.builds as Record<string, unknown>[]).map((b) => {
        const councilShape = typeof b.phase === "string" || "done" in b;
        if (!councilShape) return b as unknown as Build;
        const done = Number(b.done || 0);
        const total = Number(b.total || 0);
        const title = typeof b.phase === "string" ? b.phase : "";
        return {
          id: String(b.id || b.name || ""),
          name: String(b.name || ""),
          state: String(b.state || ""),
          phase: done,
          phases_total: total,
          cost: Number(b.cost || 0),
          phases: Array.isArray(b.phases)
            ? (b.phases as Build["phases"])
            : title
            ? [{ title, state: String(b.state || "") }]
            : [],
        };
      })
    : [];

  // ready
  const ready: ReadyItem[] = Array.isArray(raw.ready)
    ? (raw.ready as Record<string, unknown>[])
        .filter((r) => r && r.id)
        .map((r) => {
          return {
            id: String(r.id),
            kind: String(r.kind || r.type || ""),
            title: String(r.title || r.label || r.id),
          };
        })
    : [];

  // needs
  const needs: Need[] = Array.isArray(raw.needs)
    ? (raw.needs as Record<string, unknown>[]).map((n) => ({
        qid: String(n.qid || ""),
        question: String(n.question || ""),
        ref: n.ref ? String(n.ref) : undefined,
        kind: n.kind ? String(n.kind) : undefined,
        created: n.created ? String(n.created) : undefined,
      }))
    : [];

  // threads
  const threads: Record<string, string> = {};
  if (raw.threads && typeof raw.threads === "object") {
    for (const [k, v] of Object.entries(raw.threads as Record<string, unknown>)) {
      if (Array.isArray(v)) threads[k] = v.map((x) => String(x)).join("\n");
      else if (typeof v === "string") threads[k] = v;
      else threads[k] = JSON.stringify(v);
    }
  }

  // activity
  const activity: Activity[] = Array.isArray(raw.activity)
    ? (raw.activity as Record<string, unknown>[]).map((a, i) => {
        if ("text" in a && !("line" in a)) return a as unknown as Activity;
        const line = String(a.line || "");
        const item = String(a.item || "");
        let ts = "";
        let body = line;
        if (line.startsWith("[") && line.includes("]")) {
          const idx = line.indexOf("]");
          ts = line.slice(1, idx);
          body = line.slice(idx + 1).trim();
        }
        return {
          id: item || `activity-${i + 1}`,
          ts,
          text: item ? `${item}: ${body}` : body,
        };
      })
    : [];

  const status: Status = {
    generated_at,
    today,
    builds,
    ready,
    needs,
    activity,
    threads,
    now: raw.now && typeof raw.now === "object" ? (raw.now as NowData) : undefined,
  };

  const counts: Counts = {
    needs: needs.length,
    ready: ready.length,
    builds_running: builds.filter((b) => b.state === "building" || b.state === "planning").length,
  };

  return {
    status,
    counts,
    ask_topic: String(raw.ask_topic || ""),
    council_pin: String(raw.council_pin || ""),
    vapid_public_key: String(raw.vapid_public_key || ""),
  };
}

function stopSse() {
  if (sse) {
    sse.close();
    sse = null;
    sseTopic = "";
  }
}

function ensureSse(topic: string) {
  if (!topic) return;
  const prefs = loadPrefs();
  const base = (prefs.ntfy_base || DEFAULT_NTFY_BASE).replace(/\/+$/, "");
  const replyTopic = `${topic}-reply`;
  if (sse && sseTopic === replyTopic) return;
  stopSse();
  sseTopic = replyTopic;
  try {
    const es = new EventSource(`${base}/${encodeURIComponent(replyTopic)}/sse`);
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data) as { id?: string; event?: string; message?: string; time?: number };
        if (msg.event !== "message" || !msg.message) return;
        if (msg.id && seenReplyIds.has(msg.id)) return;
        if (msg.id) seenReplyIds.add(msg.id);
        emit("reply", { text: msg.message, ts: (msg.time || Math.floor(Date.now() / 1000)) * 1000 });
      } catch {
        // ignore malformed SSE frame
      }
    };
    sse = es;
  } catch {
    // EventSource unavailable
  }
}

function computeChanged(prev: Status | null, next: Status): Panel[] {
  if (!prev) return [];
  const keys: Panel[] = ["today", "builds", "ready", "needs", "activity"];
  return keys.filter((k) => JSON.stringify(prev[k]) !== JSON.stringify(next[k]));
}

export async function refreshStatus(overridePassword?: string): Promise<StatusPayload> {
  const pw = overridePassword ?? getSavedPassword();
  if (!pw) {
    lastAuthError = "";
    emit("conn", { state: "error", detail: "locked" });
    throw new Error("locked");
  }
  const prefs = loadPrefs();
  const url = prefs.status_url || DEFAULT_STATUS_URL;
  const sep = url.includes("?") ? "&" : "?";
  emit("conn", { state: lastPayload ? "live" : "connecting", detail: "fetching" });
  const resp = await fetch(`${url}${sep}t=${Date.now()}`, { cache: "no-store" });
  if (!resp.ok) {
    emit("conn", { state: "retrying", detail: `HTTP ${resp.status}` });
    throw new Error(`Status fetch failed (${resp.status})`);
  }
  const env = (await resp.json()) as EnvelopeV1;
  let plainText = "";
  try {
    plainText = await decryptEnvelope(env, pw);
  } catch {
    lastAuthError = "Wrong password — couldn't decrypt status.";
    emit("conn", { state: "error", detail: "wrong password" });
    throw new Error("wrong_password");
  }
  lastAuthError = "";
  const raw = JSON.parse(plainText) as Record<string, unknown>;
  const norm = normalizeCouncil(raw);
  askTopic = norm.ask_topic;
  councilPin = norm.council_pin;
  vapidPublicKey = norm.vapid_public_key;

  const changed = computeChanged(lastPayload?.status ?? null, norm.status);
  const payload: StatusPayload = { status: norm.status, counts: norm.counts, changed };
  lastPayload = payload;
  emit("conn", { state: "live", detail: "ok" });
  emit("status", payload);
  if (askTopic) ensureSse(askTopic);
  startPolling();
  return payload;
}

function startPolling() {
  if (pollTimer !== null) return;
  pollTimer = window.setInterval(() => {
    if (document.visibilityState === "hidden") return;
    if (!getSavedPassword()) return;
    void refreshStatus().catch(() => {
      // transient error already updates conn state
    });
  }, POLL_MS);
}

// ntfy.sh rejects browser publishes (cross-site Origin / Sec-Fetch-Site) with HTTP 403
// and no Access-Control-Allow-Origin, which Safari surfaces as TypeError: Load failed.
// Publish commands to hosts that still accept browser POSTs; the box has to listen
// there too, or relay those messages onto its own topic.
const BROWSER_PUBLISH_BASES = ["https://ntfy.envs.net", "https://ntfy.adminforge.de"];

function publishBases(): string[] {
  const prefs = loadPrefs();
  const custom = (prefs.ntfy_base || "").replace(/\/+$/, "");
  const bases = [...BROWSER_PUBLISH_BASES];
  if (custom && !/ntfy\.sh$/i.test(custom) && !bases.includes(custom)) bases.unshift(custom);
  return bases;
}

async function postToCouncil(body: string): Promise<void> {
  if (!askTopic) throw new Error("Not connected to council topic yet.");
  const wire = councilPin ? `${body} #${councilPin}` : body;
  let last = "";
  for (const base of publishBases()) {
    try {
      // String body, no custom headers: CORS-safelisted Content-Type, no preflight.
      const resp = await fetch(`${base}/${encodeURIComponent(askTopic)}`, {
        method: "POST",
        body: wire,
      });
      if (resp.ok) return;
      last = `HTTP ${resp.status}`;
    } catch (e) {
      last = e instanceof Error ? e.message : String(e);
    }
  }
  throw new Error(`Couldn't send to Cami (${last || "network error"}). Check your connection and try again.`);
}

function parseCommand(input: string): { kind: string; body: string } {
  const trimmed = input.trim().replace(/\s+/g, " ");
  if (!trimmed) throw new Error("Empty command");
  const lower = trimmed.toLowerCase();
  if (lower === "approve all") {
    return { kind: "approve", body: lower };
  }
  if (/^answer [A-Za-z0-9_-]+ .+/.test(trimmed)) {
    return { kind: "answer", body: trimmed };
  }
  if (lower.startsWith("ask ") && trimmed.length > 4) {
    return { kind: "ask", body: trimmed };
  }
  // Free text goes to Cami's router (browser, Jarvis, Edith jobs), "ask X" stays Karen's.
  return { kind: "cami", body: lower.startsWith("cami ") ? `cami ${trimmed.slice(5)}` : `cami ${trimmed}` };
}

export const _parseCommand = parseCommand; // exported for tests

export type PushState = "unsupported" | "needs-home-screen" | "denied" | "prompt" | "enabled";

export function isStandalonePwa(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean };
  return Boolean(nav.standalone) || window.matchMedia?.("(display-mode: standalone)")?.matches === true;
}

export function isIosSafari(): boolean {
  const ua = navigator.userAgent || "";
  return /iPhone|iPad|iPod/i.test(ua);
}

export async function getPushState(): Promise<PushState> {
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) return "unsupported";
  if (isIosSafari() && !isStandalonePwa()) return "needs-home-screen";
  if (!("PushManager" in window) || !("Notification" in window)) return "unsupported";
  if (Notification.permission === "denied") return "denied";
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    const sub = await reg?.pushManager.getSubscription();
    if (sub && Notification.permission === "granted") return "enabled";
  } catch {
    // ignore
  }
  return "prompt";
}

export async function enableWebPush(): Promise<{ ok: boolean; message: string; state: PushState }> {
  if (!("serviceWorker" in navigator)) {
    return { ok: false, message: "Service Worker not supported in this browser.", state: "unsupported" };
  }
  if (isIosSafari() && !isStandalonePwa()) {
    return {
      ok: false,
      message: "On iPhone, tap Share -> Add to Home Screen first, then open Cami from your Home Screen and tap Push.",
      state: "needs-home-screen",
    };
  }
  if (!("PushManager" in window) || !("Notification" in window)) {
    return { ok: false, message: "Web Push is not supported in this browser.", state: "unsupported" };
  }
  if (!vapidPublicKey) {
    return { ok: false, message: "VAPID key not loaded yet — unlock and wait for live status.", state: "prompt" };
  }
  const perm = await Notification.requestPermission();
  if (perm !== "granted") {
    return { ok: false, message: "Notification permission was not granted.", state: perm === "denied" ? "denied" : "prompt" };
  }
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) {
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlB64ToBytes(vapidPublicKey),
    });
  }
  await postToCouncil(`subscribe ${JSON.stringify(sub.toJSON())}`);
  return { ok: true, message: "Push notifications enabled for this device.", state: "enabled" };
}

export const ipc: Ipc = {
  async getStatus() {
    if (lastPayload) return lastPayload;
    if (!getSavedPassword()) return null;
    try {
      return await refreshStatus();
    } catch {
      return null;
    }
  },
  async runCommand(text: string) {
    const parsed = parseCommand(text);
    await postToCouncil(parsed.body);
    // Refresh status shortly after approve/answer
    if (parsed.kind !== "ask" && parsed.kind !== "cami") {
      window.setTimeout(() => void refreshStatus().catch(() => {}), 4500);
    }
    return { kind: parsed.kind, body_preview: parsed.body };
  },
  async speak(text: string) {
    if ("speechSynthesis" in window && text) {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      window.speechSynthesis.speak(u);
    }
  },
  async ttsAudio() {
    return null;
  },
  async stopSpeaking() {
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  },
  async listenVoice() {
    throw new Error("Use the browser microphone button.");
  },
  async stopListening() {},
  async getHostedUiInfo(): Promise<HostedUiInfo> {
    return { available: false, version: "web-pwa" };
  },
  async checkUpdate(): Promise<UpdateInfo> {
    return { available: false, version: "web-pwa", notes: "Web PWA updates automatically on reload." };
  },
  async installUpdate() {
    window.location.reload();
    return true;
  },
  async getSettings(): Promise<Settings> {
    const p = loadPrefs();
    return {
      status_url: p.status_url || DEFAULT_STATUS_URL,
      ntfy_base: p.ntfy_base || DEFAULT_NTFY_BASE,
      has_password: Boolean(getSavedPassword()),
      has_ntfy_topic: Boolean(askTopic),
      voice: p.voice || "nova",
      muted: p.muted ?? true,
      wake_word: false,
      reduce_motion: p.reduce_motion ?? false,
      cami_api_url: camiUrl(p.cami_api_url),
      has_cami_password: Boolean(camiPassword()),
    };
  },
  async saveSettings(s: SettingsInput) {
    const patch: StoredPrefs = {};
    if (s.status_url !== undefined) patch.status_url = s.status_url;
    if (s.ntfy_base !== undefined) patch.ntfy_base = s.ntfy_base;
    if (s.voice !== undefined) patch.voice = s.voice;
    if (s.muted !== undefined) patch.muted = s.muted;
    if (s.reduce_motion !== undefined) patch.reduce_motion = s.reduce_motion;
    if (s.cami_api_url !== undefined) patch.cami_api_url = s.cami_api_url;
    savePrefs(patch);
    if (s.cami_api_url !== undefined || s.cami_api_password) camiToken = null;
    const native = window.__CAMI_NATIVE__;
    if (native && (s.cami_api_url !== undefined || s.cami_api_password)) {
      // Mac shell: box URL and Cami password go to the Keychain; the password never stays in the page.
      const n: { cami_api_url?: string; cami_api_password?: string } = {};
      if (s.cami_api_url !== undefined) n.cami_api_url = s.cami_api_url;
      if (s.cami_api_password) n.cami_api_password = s.cami_api_password;
      await native.saveSettings(n).catch(() => undefined);
    } else if (s.cami_api_password) {
      try { localStorage.setItem(LS_CAMI_PW, s.cami_api_password); } catch { /* storage blocked */ }
    }
    if (s.password) {
      setPassword(s.password, true);
      await refreshStatus(s.password);
    }
  },
  async openUrl(url: string) {
    if (/^https?:\/\//i.test(url)) window.open(url, "_blank", "noopener,noreferrer");
  },
  async openTarget(action: Record<string, unknown>) {
    const url = typeof action.url === "string" ? action.url : "";
    if (/^https?:\/\//i.test(url)) window.open(url, "_blank", "noopener,noreferrer");
  },
  async camiTasks(): Promise<CamiTasks> {
    try {
      const r = await camiFetch("/api/tasks");
      if (!r.ok) return { running: [], history: [], browser: null, live_url: "" };
      return (await r.json()) as CamiTasks;
    } catch {
      return { running: [], history: [], browser: null, live_url: "" };
    }
  },
  async camiLiveUrl(): Promise<string | null> {
    try {
      const r = await camiFetch("/api/live");
      return r.ok ? String(((await r.json()) as { url?: string }).url || "") || null : null;
    } catch {
      return null;
    }
  },
  async camiBoard(): Promise<Board> {
    const r = await camiFetch("/api/board");
    if (!r.ok) throw new Error(`Cami API HTTP ${r.status}`);
    const j = (await r.json()) as Partial<Board>;
    return { tasks: Array.isArray(j.tasks) ? j.tasks : [], summary: Array.isArray(j.summary) ? j.summary : [] };
  },
  async camiNow(): Promise<NowData> {
    const r = await camiFetch("/api/now", { signal: AbortSignal.timeout(10_000) });
    if (!r.ok) throw new Error(`Cami API HTTP ${r.status}`);
    return (await r.json()) as NowData;
  },
  async camiApprove(id: string): Promise<CamiActionResult> {
    return camiPost(`/api/approve/${encodeURIComponent(id)}`);
  },
  async camiAnswer(boardId: string, text: string): Promise<CamiActionResult> {
    try {
      const r = await camiFetch(`/api/board/${encodeURIComponent(boardId)}/answer`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
      });
      const j = (await r.json().catch(() => ({}))) as Record<string, unknown>;
      return r.ok ? ({ ok: true, ...j } as CamiActionResult) : { ok: false, error: String(j.error || `Cami API HTTP ${r.status}`) };
    } catch (e) {
      return { ok: false, error: e instanceof Error ? e.message : String(e) };
    }
  },
  async camiStop(id: string): Promise<CamiActionResult> {
    return camiPost(`/api/tasks/${encodeURIComponent(id)}/stop`);
  },
  async camiTakeover(): Promise<CamiActionResult> {
    return camiPost("/api/browser/takeover");
  },
  async camiHandback(): Promise<CamiActionResult> {
    return camiPost("/api/browser/handback");
  },
  // Realtime voice and the wake word need a desktop shell that sets window.__CAMI_NATIVE__: it holds the
  // OpenAI key and mints the short-lived secret, so the web bundle never sees the key. Without it these
  // calls reject, and "wake-error" is emitted, so the Voice panel shows why and stays idle.
  async realtimeSession(model: string, voice: string) {
    const n = window.__CAMI_NATIVE__;
    if (n?.realtimeSession) return n.realtimeSession(model, voice);
    throw new Error(MAC_ONLY);
  },
  async camiAct(text: string) {
    const n = window.__CAMI_NATIVE__;
    // Mac shell: it logs in with the Keychain cami_api_password (no CORS / mixed content in the page).
    if (n?.camiAct) return (await n.camiAct(text)) as CamiActResult;
    if (!camiPassword()) throw new Error(`${MAC_ONLY}, or set the Cami password in Settings`);
    const r = await camiFetch("/api/act", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    const j = (await r.json().catch(() => ({}))) as Record<string, unknown>;
    if (!r.ok) throw new Error(String(j.error || `Cami API HTTP ${r.status}`));
    return j as unknown as CamiActResult;
  },
  async wakeStart() {
    emit("wake-error", { message: WAKE_MAC_ONLY });
    throw new Error(WAKE_MAC_ONLY);
  },
  async wakeStop() {},
  async on<K extends keyof Events>(event: K, handler: Handler<K>) {
    if (!listeners[event]) listeners[event] = new Set() as never;
    (listeners[event] as Set<Handler<K>>).add(handler);
    return () => {
      (listeners[event] as Set<Handler<K>>)?.delete(handler);
    };
  },
};
