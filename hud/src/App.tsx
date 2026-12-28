import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ipc } from "@ipc";
import {
  clearPassword,
  enableWebPush,
  getAuthError,
  getPushState,
  getSavedPassword,
  ipc as webIpc,
  refreshStatus,
  setPassword,
  type PushState,
} from "./ipc.web";
import type { CamiState, ConnState, Settings as S, SettingsInput, StatusPayload, UpdateInfo } from "./types";
import { usePulse } from "./usePulse";
import { listenOnce, VOICE_UNAVAILABLE } from "./voice";
import { CamiAudioPlayer } from "./audio";
import { isOpenAction, parseCamiReply } from "./cami";
import { CamiFace } from "./components/CamiFace";
import { ActivityPanel, BuildsPanel, ReadyPanel, TodayPanel } from "./components/panels";
import { HomeStats, TopNeed } from "./components/pages";
import { Pager } from "./components/Pager";
import { ThreadDrawer, type DrawerSel } from "./components/Drawer";
import { CommandBar } from "./components/CommandBar";
import { Settings } from "./components/Settings";
import { ReplyPanel, StatusStrip } from "./components/StatusStrip";
import { LivePanel, TasksPanel, useCamiTasks } from "./components/CamiPanels";
import { VoicePanel } from "./components/VoicePanel";
import { BoardDrawer, BoardPanel, NowFeed, useBoard } from "./components/Board";
import { NowPage } from "./components/NowPage";
import { AskPage, QuickAsk, useAskThread, useSpeakPref } from "./components/AskPage";
import type { BoardTask } from "./types";

const ZERO = { needs: 0, ready: 0, builds_running: 0 };
export const NO_ANSWER_MS = 20000;
export const NO_ANSWER = "Cami didn't answer: box offline?";
const missing = (s: S | null) => !s || !s.status_url || !s.has_password || !s.has_ntfy_topic;
// True in the phone build (@ipc -> ipc.web.ts); false under vitest, where @ipc is the mock, so the
// shared HUD tests run unchanged and the password gate below only exists on the web.
const WEB = ipc === webIpc;
// The Mac shell loads this same web build and adds window.__CAMI_NATIVE__ (its init script runs first).
const NATIVE = typeof window !== "undefined" && !!window.__CAMI_NATIVE__;

function UnlockScreen({ onUnlocked }: { onUnlocked: (payload: StatusPayload) => void }) {
  const [pw, setPw] = useState("");
  const [remember, setRemember] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(getAuthError());

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!pw.trim()) return;
    setBusy(true);
    setErr("");
    try {
      setPassword(pw, remember);
      const payload = await refreshStatus(pw);
      onUnlocked(payload);
    } catch {
      clearPassword();
      setErr(getAuthError() || "Wrong password — couldn't decrypt Cami HUD.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="unlock-wrap">
      <form className="unlock-card" onSubmit={(e) => void submit(e)}>
        <div className="unlock-brand">CAMI HUD</div>
        <p className="unlock-sub">Karen &amp; approvals console. Enter your dashboard password to decrypt.</p>
        <input
          className="unlock-input"
          type="password"
          autoComplete="current-password"
          placeholder="Dashboard password"
          value={pw}
          onChange={(e) => setPw(e.target.value)}
          autoFocus
        />
        <label className="unlock-remember">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          <span>Remember on this device</span>
        </label>
        {err && <p className="unlock-err">{err}</p>}
        <button className="btn unlock-btn" type="submit" disabled={busy || !pw.trim()}>
          {busy ? "Decrypting…" : "Unlock Cami"}
        </button>
      </form>
    </div>
  );
}


export function App() {
  const [data, setData] = useState<StatusPayload | null>(null);
  const [conn, setConn] = useState<ConnState>("connecting");
  const [settings, setSettings] = useState<S | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [sel, setSel] = useState<DrawerSel | null>(null);
  const [bar, setBar] = useState<{ hint?: string; result?: string } | null>(null);
  const [reply, setReply] = useState("");
  const [camiState, setCamiState] = useState<CamiState>("idle");
  const { pulsing, pulse } = usePulse();
  const cami = useCamiTasks();
  const bd = useBoard();
  const [boardSel, setBoardSel] = useState<string | null>(null);
  const boardTask = bd.board?.tasks.find((t) => t.id === boardSel) ?? null;
  const thread = useAskThread();
  const speakPref = useSpeakPref();
  const speakRef = useRef(false);
  speakRef.current = speakPref.on;
  const [draft, setDraft] = useState("");
  const [askBusy, setAskBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [goto, setGoto] = useState<{ id: string; n: number } | undefined>();
  const goPage = useCallback((id: string) => setGoto((g) => ({ id, n: (g?.n ?? 0) + 1 })), []);
  const [update, setUpdate] = useState<UpdateInfo | null>(null);
  const [updating, setUpdating] = useState(false);
  const [updateMsg, setUpdateMsg] = useState("");
  const [locked, setLocked] = useState<boolean>(() => WEB && !getSavedPassword());
  const [pushState, setPushState] = useState<PushState>("prompt");

  const audioLevelRef = useRef<number>(0);
  const settingsRef = useRef<S | null>(null);
  settingsRef.current = settings;
  const thinkTimerRef = useRef<number | null>(null);

  const playerRef = useRef<CamiAudioPlayer | null>(null);
  if (!playerRef.current) {
    playerRef.current = new CamiAudioPlayer(ipc, audioLevelRef, (speaking) => {
      setCamiState((prev) => (speaking ? "speaking" : prev === "speaking" ? "idle" : prev));
    });
  }

  // Every action (buttons, answer boxes, command bar, voice) ends here: one path to the command parser.
  const run = useCallback(async (text: string) => {
    try {
      const r = await ipc.runCommand(text);
      const asked = r.kind === "ask" || r.kind === "cami";
      if (asked) {
        setCamiState("thinking");
        if (thinkTimerRef.current !== null) window.clearTimeout(thinkTimerRef.current);
        thinkTimerRef.current = window.setTimeout(() => {
          thinkTimerRef.current = null;
          setCamiState((prev) => {
            if (prev !== "thinking") return prev;
            setReply(NO_ANSWER);
            return "idle";
          });
        }, NO_ANSWER_MS);
      }
      // Show what was sent once: body_preview already starts with its verb ("ask ..."), so
      // "${kind}: ${body}" read as the doubled "ask: ask ...".
      const sent = asked ? r.body_preview.replace(/^(ask|cami)\s+/, "") : r.body_preview;
      return asked ? `Asked Cami: ${sent}` : `Sent: ${sent}`;
    } catch (e) {
      setCamiState("idle");
      return `Error: ${String(e)}`;
    }
  }, []);

  // Ask page / quick ask: POST /api/act gives Cami's first reply at once (with its action buttons); later
  // replies (progress, final answer) arrive on the reply stream below. No box login -> the ntfy path.
  const sendAsk = useCallback(async (text: string) => {
    thread.add({ who: "me", text });
    setAskBusy(true);
    try {
      const r = await ipc.camiAct(text);
      thread.add({ who: "cami", text: r.say, show: r.show, action: r.action, task_id: r.task_id, needs_approval: r.needs_approval });
      setReply(r.show || r.say);
      if (speakRef.current && r.say) void ipc.speak(r.say);
      if (isOpenAction(r.action)) void ipc.openTarget(r.action).catch(() => undefined);
    } catch {
      await run(text.toLowerCase().startsWith("cami ") ? text : `cami ${text}`);
    } finally {
      setAskBusy(false);
    }
  }, [run, thread.add]);

  const startAskMic = useCallback(() => {
    playerRef.current?.stop();
    const ok = listenOnce({
      onFinal: (t) => void sendAsk(t),
      onError: (m) => thread.add({ who: "cami", text: m }),
      onEnd: () => setListening(false),
    });
    setListening(ok);
  }, [sendAsk, thread.add]);

  const submitBar = useCallback(async (text: string) => {
    setBar((b) => ({ hint: b?.hint, result: "…" }));
    const result = await run(text);
    setBar((b) => (b ? { ...b, result } : { result }));
  }, [run]);

  const startVoice = useCallback(() => {
    playerRef.current?.stop();
    const ok = listenOnce({
      onFinal: (t) => {
        setBar({ result: `heard: ${t}` });
        void submitBar(t);
      },
      onError: (m) => {
        setCamiState("idle");
        setBar({ hint: m });
      },
      onEnd: () => {
        setCamiState((prev) => (prev === "listening" ? "idle" : prev));
      },
    });
    if (ok) {
      setCamiState("listening");
      setBar({ hint: "Listening… (press mic again to stop)" });
    } else {
      setCamiState("idle");
      setBar({ hint: VOICE_UNAVAILABLE });
    }
  }, [submitBar]);

  const toggleMute = useCallback(async () => {
    const nextMuted = !(settingsRef.current?.muted ?? false);
    if (nextMuted) playerRef.current?.stop();
    setSettings((prev) => (prev ? { ...prev, muted: nextMuted } : prev));
    try {
      await ipc.saveSettings({ muted: nextMuted });
      setSettings(await ipc.getSettings());
    } catch {
      // keep optimistic UI if mock/settings unavailable
    }
  }, []);

  useEffect(() => {
    let alive = true;
    const player = playerRef.current!;
    const offs = [
      ipc.on("status", (p) => { setData(p); setLocked(false); pulse(p.changed ?? []); }),
      // The reply stream stays subscribed, so a long Cami job's "On it.", progress lines and
      // final answer all arrive here in order. The 20 s timer only guards the first reply.
      ipc.on("reply", (p) => {
        if (thinkTimerRef.current !== null) {
          window.clearTimeout(thinkTimerRef.current);
          thinkTimerRef.current = null;
        }
        const cami = parseCamiReply(p.text);
        setReply(cami ? cami.show || cami.say : p.text);
        setAskBusy(false);
        thread.add(cami ? { who: "cami", text: cami.say, show: cami.show, action: cami.action, task_id: cami.task_id,
          needs_approval: cami.needs_approval } : { who: "cami", text: p.text });
        setCamiState("idle"); // muted playReply never reports "done speaking", so leave "thinking" here
        if (cami && isOpenAction(cami.action)) {
          ipc.openTarget(cami.action).catch((e) => setReply(`Couldn't open that: ${String(e)}`));
        }
        const cur = settingsRef.current;
        void player.playReply(cami ? cami.say : p.text, {
          muted: cur?.muted ?? false,
          voice: cur?.voice ?? "nova",
        });
      }),
      ipc.on("conn", (p) => setConn(p.state)),
      ipc.on("voice-start", () => startVoice()),
    ];
    // Mac shell fires this on Option+Space and on the "Hey Cami" wake word. In the shell, VoicePanel's
    // own Talk answers it (web listenOnce has no mic), so just show Home; elsewhere open Ask and listen.
    const talk = () => { if (NATIVE) { goPage("home"); return; } goPage("ask"); startAskMic(); };
    window.addEventListener("cami:talk", talk);
    void Promise.all([ipc.getStatus().catch(() => null), ipc.getSettings().catch(() => null)]).then(([st, se]) => {
      if (!alive) return;
      if (st) setData(st);
      setSettings(se);
      if (WEB) { if (!st && (!getSavedPassword() || getAuthError())) setLocked(true); }
      else if (!st && missing(se)) setShowSettings(true);
    });
    return () => {
      alive = false;
      window.removeEventListener("cami:talk", talk);
      player.stop();
      if (thinkTimerRef.current !== null) window.clearTimeout(thinkTimerRef.current);
      offs.forEach((o) => void o.then((f) => f()));
    };
  }, [pulse, startVoice, startAskMic, goPage, thread.add]);

  // Cami speaks a short update only when a bot's task finishes, fails or needs you (and only if spoken replies are on).
  const lastStatus = useRef<Record<string, string> | null>(null);
  useEffect(() => {
    const tasks: BoardTask[] = bd.board?.tasks ?? [];
    const prev = lastStatus.current;
    lastStatus.current = Object.fromEntries(tasks.map((t) => [t.id, t.status]));
    if (!prev || !speakRef.current) return;
    const owner = (t: BoardTask) => t.owner.charAt(0).toUpperCase() + t.owner.slice(1);
    for (const t of tasks) {
      if (prev[t.id] === t.status || !["done", "failed", "waiting-you"].includes(t.status)) continue;
      const what = t.status === "done" ? "finished" : t.status === "failed" ? "hit a problem with" : "needs you on";
      void ipc.speak(`${owner(t)} ${what} ${t.title.slice(0, 60)}.`);
    }
  }, [bd.board]);

  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setBar((b) => b ?? {}); }
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);

  // One silent check per launch: a failure never blocks the UI (Settings shows the reason).
  useEffect(() => {
    ipc.checkUpdate()
      .then((u) => { if (u.available) setUpdate(u); })
      .catch((e) => console.warn("update check:", e));
  }, []);

  const installUpdate = async () => {
    setUpdating(true);
    setUpdateMsg("Downloading and installing… Cami will restart.");
    try {
      // A successful install restarts the app, so returning at all means nothing was installed.
      await ipc.installUpdate();
      setUpdateMsg("No update was installed.");
    } catch (e) {
      setUpdateMsg(`Install failed: ${String(e)}`);
    }
    setUpdating(false);
  };

  useEffect(() => {
    if (WEB) void getPushState().then(setPushState);
  }, []);

  const enablePush = async () => {
    const res = await enableWebPush();
    setPushState(res.state);
    setReply(res.message);
  };

  const saveSettings = async (s: SettingsInput) => {
    await ipc.saveSettings(s);
    setSettings(await ipc.getSettings());
  };

  const s = data?.status ?? {};
  const counts = data?.counts ?? ZERO;
  const closeDrawer = useCallback(() => setSel(null), []);

  if (locked) {
    return (
      <UnlockScreen
        onUnlocked={(payload) => {
          setData(payload);
          setLocked(false);
          void ipc.getSettings().then(setSettings);
          void getPushState().then(setPushState);
        }}
      />
    );
  }
  const reactorPulse = ["needs", "ready", "builds"].some((p) => pulsing.has(p as never));
  const reduceMotion = settings?.reduce_motion ?? false;
  const muted = settings?.muted ?? false;

  return (
    <div className={`hud${WEB ? " hud-web" : ""}${reduceMotion ? " reduce-motion" : ""}`}>
      <StatusStrip
        conn={conn}
        generatedAt={s.generated_at}
        camiState={camiState}
        muted={muted}
        onToggleMute={() => void toggleMute()}
        onMic={startVoice}
        onSettings={() => setShowSettings(true)}
        apiUrl={settings?.cami_api_url}
        web={WEB ? {
          pushState,
          onEnablePush: () => void enablePush(),
          onRefresh: () => void refreshStatus().catch(() => {}),
          onAsk: () => goPage("ask"),
        } : undefined}
      />
      {update && (
        <div className="update-banner" role="status" data-testid="update-banner">
          <span>{update.version ? `v${update.version} is ready` : "A new version is ready"}</span>
          <button type="button" className="btn btn-xs btn-red" data-testid="update-banner-install" disabled={updating} onClick={() => void installUpdate()}>
            Update available — Install &amp; Restart
          </button>
          {updateMsg && <span className="result" data-testid="update-banner-msg">{updateMsg}</span>}
        </div>
      )}
      <Pager goto={goto} pages={[
        { id: "now", label: "Now", body: <NowPage published={s.now} needs={s.needs} run={run} open={setSel} goPage={goPage} /> },
        { id: "home", label: "Home", hot: reactorPulse, body: (<>
          <CamiFace counts={counts} pulsing={reactorPulse} state={camiState} audioLevelRef={audioLevelRef} reduceMotion={reduceMotion} />
          <HomeStats counts={counts} />
          <QuickAsk onSend={(t) => void sendAsk(t)} onOpen={(d) => { if (d) setDraft(d); goPage("ask"); }} />
          <NowFeed board={bd.board} />
          <TopNeed needs={s.needs} pulsing={pulsing} open={setSel} run={run} />
          {/* The web pages talk through the Ask page; the wake-word panel stays in the Mac app only. */}
          {(!WEB || NATIVE) && <VoicePanel />}
        </>) },
        { id: "ask", label: "Ask Cami", body:
          <AskPage msgs={thread.msgs} board={bd.board} busy={askBusy} listening={listening} speakOn={speakPref.on}
            draft={draft} setDraft={setDraft} onSend={(t) => void sendAsk(t)} onMic={startAskMic}
            onToggleSpeak={speakPref.toggle} onClear={thread.clear}
            onApprove={(m) => { if (m.task_id && ipc.camiApprove) void ipc.camiApprove(m.task_id).then((r) => thread.mark(m.id, r.ok === false ? `Approve failed: ${r.error}` : "Approved")); }}
            onSkip={(m) => { if (m.task_id) void ipc.camiStop(m.task_id).then(() => thread.mark(m.id, "Skipped")); }}
            onOpenLive={() => goPage("live")} onViewTask={(id) => { goPage("board"); setBoardSel(id); }}
            onAnswer={(id, a) => { thread.add({ who: "me", text: a }); if (ipc.camiAnswer) void ipc.camiAnswer(id, a).then((r) => { if (r.ok === false) thread.add({ who: "cami", text: `I couldn't pass that on: ${r.error}` }); void bd.refresh(); }); }} /> },
        { id: "approve", label: "Approve", hot: pulsing.has("ready"), body:
          <ReadyPanel ready={s.ready} pulsing={pulsing} open={setSel} run={run} /> },
        { id: "builds", label: "Builds", hot: pulsing.has("builds"), body:
          <BuildsPanel builds={s.builds} pulsing={pulsing} open={setSel} /> },
        { id: "activity", label: "Activity", hot: ["today", "activity"].some((p) => pulsing.has(p as never)), body: (<>
          <TodayPanel plan={s.today?.plan} pulsing={pulsing} open={setSel} />
          <TasksPanel data={cami.data} error={cami.error} onStop={(id) => void cami.act(ipc.camiStop(id))} />
          <ActivityPanel activity={s.activity} pulsing={pulsing} open={setSel} />
        </>) },
        { id: "board", label: "Board", body:
          <BoardPanel board={bd.board} error={bd.error} open={setBoardSel} /> },
        { id: "live", label: "Browser Automator", body:
          <LivePanel camiUrl={settings?.cami_api_url} data={cami.data}
            onTakeover={() => void cami.act(ipc.camiTakeover())} onHandback={() => void cami.act(ipc.camiHandback())} /> },
      ]} />
      <ReplyPanel text={reply} hint={WEB ? "Tap Ask or the mic to talk to Cami." : undefined} />
      {boardTask && <BoardDrawer task={boardTask} onClose={() => setBoardSel(null)} />}
      {sel && <ThreadDrawer sel={sel} thread={s.threads?.[sel.id]} onClose={closeDrawer} />}
      {bar && <CommandBar hint={bar.hint} result={bar.result} onSubmit={(t) => void submitBar(t)} onClose={() => setBar(null)} />}
      {showSettings && <Settings initial={settings} onSave={saveSettings} onClose={() => setShowSettings(false)} />}
    </div>
  );
}
