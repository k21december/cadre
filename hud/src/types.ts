/** Shape of the decrypted status.json. Every field is optional
 *  so a missing field never crashes a panel. */

export type Panel = "today" | "builds" | "ready" | "needs" | "activity";

export interface PlanItem { id?: string; title?: string; detail?: string; done?: boolean }
export interface Phase { title?: string; engine?: string; state?: string; cost?: number }
export interface Build { id?: string; name?: string; state?: string; phase?: number; phases_total?: number; cost?: number; phases?: Phase[] }
export interface ReadyItem { id?: string; kind?: string; title?: string }
export interface Need { qid?: string; question?: string; ref?: string; kind?: string; created?: string }
export interface Activity { id?: string; ts?: string; text?: string }

export interface Status {
  generated_at?: string;
  today?: { plan?: PlanItem[] };
  builds?: Build[];
  ready?: ReadyItem[];
  needs?: Need[];
  activity?: Activity[];
  threads?: Record<string, string>;
  now?: NowData;
}

/** GET /api/now; also in the published status as "now". */
export interface NowAgent { id: string; name: string; step: string; state: string; at: string | null; next_at?: string | null; link?: string; stale?: boolean }
export interface NowNeed { id: string; kind: string; what: string; deadline?: string; link: string; link_label?: string; since?: string }
export interface NowTask { id: string; name: string; state: string; next: string; at?: string | null }
export interface NowData {
  generated_at: string;
  agents: NowAgent[];
  needs: NowNeed[];
  tasks: NowTask[];
  box: { state: string; services_up: number; services_total: number; heartbeat: string | null; keep_awake: { on: boolean; note?: string } };
}

export interface Counts { needs: number; ready: number; builds_running: number }
export interface StatusPayload { status: Status; counts: Counts; changed: Panel[] }
export interface CommandResult { kind: string; body_preview: string }
export type ConnState = "connecting" | "live" | "retrying" | "error";
export type CamiState = "idle" | "listening" | "thinking" | "speaking";
export type CamiVoice = "nova" | "shimmer" | "coral";

export interface HostedUiInfo { available: boolean; version?: string | null }
export interface UpdateInfo { available: boolean; version?: string | null; notes?: string | null }

export interface Settings {
  status_url: string;
  ntfy_base: string;
  has_password: boolean;
  has_ntfy_topic: boolean;
  voice?: CamiVoice;
  muted?: boolean;
  wake_word?: boolean;
  reduce_motion?: boolean;
  cami_api_url?: string;
  has_cami_password?: boolean;
}

export interface SettingsInput {
  status_url?: string;
  ntfy_base?: string;
  password?: string;
  ntfy_topic?: string;
  voice?: CamiVoice;
  muted?: boolean;
  wake_word?: boolean;
  reduce_motion?: boolean;
  cami_api_url?: string;
  cami_api_password?: string;
}

/** Cami box API (GET /api/tasks). */
export type CamiTaskStatus = "running" | "waiting for you" | "done" | "failed" | "stopped";
export interface CamiTask {
  id: string;
  goal: string;
  step?: string;
  tool?: string;
  cost?: number;
  log?: string[];
  status?: CamiTaskStatus;
  mode?: "cami" | "human";
  browser_owner?: boolean;
  needs_approval?: boolean;
  approval?: "pending" | "approved" | "denied" | null;
  approval_what?: string;
  created?: string;
  updated?: string;
}
export interface CamiBrowser { task_id: string; goal: string; mode: "cami" | "human" }
export interface CamiTasks { running: CamiTask[]; history: CamiTask[]; browser: CamiBrowser | null; live_url: string }
/** Bot-to-bot task board (GET /api/board on the box). */
export type BoardOwner = "cami" | "edith" | "jarvis" | "karen" | "scripts";
export type BoardStatus = "queued" | "running" | "waiting-you" | "done" | "failed" | "blocked";
export interface BoardEvent { at: string; who: string; what: string }
export interface BoardTask {
  id: string; title: string; owner: BoardOwner; status: BoardStatus; step?: string;
  inputs?: Record<string, unknown>; result?: unknown; cost_usd?: number; created?: string; updated?: string;
  events: BoardEvent[];
}
export interface Board { tasks: BoardTask[]; summary: string[] }
export interface CamiActionResult { ok?: boolean; task?: CamiTask; error?: string }

export interface EventMap {
  status: StatusPayload;
  reply: { text: string; ts: number };
  conn: { state: ConnState; detail: string };
  "voice-start": Record<string, never>;
  /** On-device wake word fired. No audio left the Mac before this. */
  wake: { heard: string };
  /** Wake listener could not run (no permission, not macOS, on-device model missing). */
  "wake-error": { message: string };
}

export interface RealtimeSession {
  client_secret: string;
  expires_at: number;
  model: string;
}

export interface CamiActResult {
  say: string;
  show: string;
  action: Record<string, unknown> | null;
  task_id: string | null;
  needs_approval: boolean;
}

export interface Ipc {
  getStatus(): Promise<StatusPayload | null>;
  runCommand(text: string): Promise<CommandResult>;
  speak(text: string): Promise<void>;
  ttsAudio(text: string, voice?: string): Promise<string | null>;
  stopSpeaking(): Promise<void>;
  listenVoice(): Promise<string>;
  stopListening(): Promise<void>;
  getHostedUiInfo(): Promise<HostedUiInfo>;
  checkUpdate(): Promise<UpdateInfo>;
  installUpdate(): Promise<boolean>;
  getSettings(): Promise<Settings>;
  saveSettings(s: SettingsInput): Promise<void>;
  openUrl(url: string): Promise<void>;
  openTarget(action: Record<string, unknown>): Promise<void>;
  camiTasks(): Promise<CamiTasks>;
  /** Signed-in noVNC URL with the VNC password in its #fragment; null when not signed in (web only). */
  camiLiveUrl?(): Promise<string | null>;
  camiStop(id: string): Promise<CamiActionResult>;
  /** The bot-to-bot task board (web: GET /api/board). */
  camiBoard?(): Promise<Board>;
  /** The Now page's data (web: GET /api/now). Throws when the box can't be reached. */
  camiNow?(): Promise<NowData>;
  /** Approve a Cami task waiting for your tap (POST /api/approve/<id>). */
  camiApprove?(id: string): Promise<CamiActionResult>;
  /** Your answer to a board task's question (Edith's "ASK: ..."); POST /api/board/<id>/answer. */
  camiAnswer?(boardId: string, text: string): Promise<CamiActionResult>;
  camiTakeover(): Promise<CamiActionResult>;
  camiHandback(): Promise<CamiActionResult>;
  /** Get a short-lived OpenAI Realtime client secret from the desktop shell, which holds the real key.
   *  `model` is the effective one after any fallback. */
  realtimeSession(model: string, voice: string): Promise<RealtimeSession>;
  /** Send one command to the box (POST /api/act). Returns the Cami reply object. */
  camiAct(text: string): Promise<CamiActResult>;
  /** Start/stop the on-device wake-word listener (macOS SFSpeechRecognizer, on-device only). */
  wakeStart(): Promise<void>;
  wakeStop(): Promise<void>;
  on<K extends keyof Events>(event: K, handler: (payload: Events[K]) => void): Promise<() => void>;
}

export type Events = EventMap;
export type UiStatus = Status;

/** Injected by a desktop shell before this page loads (the shell is not in this repo); absent on the plain web. */
export interface CamiNative {
  platform: "mac";
  boxStatus(): Promise<{ reachable: boolean }>;
  tailscaleConnect(): Promise<string>;
  realtimeSession(model: string, voice: string): Promise<{ client_secret: string; expires_at: number; model: string }>;
  camiAct(text: string): Promise<unknown>;
  /** Writes the passwords and box API URL to the macOS Keychain-backed settings. */
  saveSettings(input: { password?: string; cami_api_url?: string; cami_api_password?: string }): Promise<unknown>;
}
declare global { interface Window { __CAMI_NATIVE__?: CamiNative } }
