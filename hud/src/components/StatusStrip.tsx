import { useCallback, useEffect, useState } from "react";
import type { CamiState, ConnState } from "../types";
import type { PushState } from "../ipc.web";
import { isStale, OFFLINE_MS, relativeTime } from "../humanize";
import { probeBox } from "../boxConn";

// Inline line icons (16px, 1.5 stroke, currentColor): no icon dependency, nothing fetched under the strict CSP.
const Icon = ({ d }: { d: string }) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
);
const SPEAKER = "M11 5 6 9H2v6h4l5 4V5z";
const WAVES = "M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14";
const CROSS = "m16 9 6 6m0-6-6 6";
const MIC = "M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3zM19 10v2a7 7 0 0 1-14 0v-2M12 19v3";
const BELL = "M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0";
const REFRESH = "M23 4v6h-6M1 20v-6h6M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15";
const GEAR = "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1 7 17M17 7l2.1-2.1";

const pushTitle = (p: PushState) =>
  p === "enabled" ? "Push notifications ON"
    : p === "needs-home-screen" ? "Add to Home Screen in Safari to enable iOS push"
    : "Enable push notifications";

export function StatusStrip({
  conn,
  generatedAt,
  camiState,
  muted,
  onToggleMute,
  onMic,
  onSettings,
  web,
  apiUrl,
}: {
  conn: ConnState;
  generatedAt?: string;
  camiState: CamiState;
  muted: boolean;
  onToggleMute: () => void;
  onMic: () => void;
  onSettings: () => void;
  /** Phone PWA only: push toggle, manual refresh, and a tap target for the command bar (no Cmd+K on a phone). */
  web?: { pushState: PushState; onEnablePush: () => void; onRefresh: () => void; onAsk: () => void };
  /** Box API base URL (Settings cami_api_url); probed for the Tailscale/box indicator. */
  apiUrl?: string;
}) {
  const [, tick] = useState(0);
  const [box, setBox] = useState<boolean | null>(null); // null = first probe still running
  const [tsMsg, setTsMsg] = useState("");
  const probe = useCallback(() => { void probeBox(apiUrl).then(setBox); }, [apiUrl]);
  useEffect(() => {
    probe();
    const t = window.setInterval(() => { tick((n) => n + 1); probe(); }, 30_000); // also keeps "Xm ago" fresh
    window.addEventListener("online", probe);
    window.addEventListener("focus", probe);
    return () => { window.clearInterval(t); window.removeEventListener("online", probe); window.removeEventListener("focus", probe); };
  }, [probe]);
  const native = window.__CAMI_NATIVE__;
  const connectTailscale = async () => {
    let m: string;
    try { m = await native!.tailscaleConnect(); } catch (e) { m = String(e); }
    setTsMsg(m);
    window.setTimeout(() => setTsMsg(""), 6000);
    probe();
  };
  const stale = isStale(generatedAt, Date.now(), OFFLINE_MS);
  // Two tiers: >10 min the box is probably asleep; >30 min (spec) the data itself is stale.
  const veryStale = isStale(generatedAt);
  return (
    <div className="strip" data-testid="status-strip">
      <span className="brand">CAMI</span>
      <span className={`conn conn-${conn}`} data-testid="conn"><i className="dot" />{conn}</span>
      {stale ? (
        <span className="stale-warn" data-testid="stale-warning" title={veryStale
          ? "status.json has not changed for over 30 minutes: the publisher on the box may be down, so these numbers can be out of date."
          : "status.json has not changed for over 10 minutes: the box is probably asleep or off, so these numbers can be out of date."}>
          ⚠ {veryStale ? "data stale" : "box offline"} — last update {generatedAt ? relativeTime(generatedAt) : "never"}
        </span>
      ) : <span className="muted" data-testid="updated">updated {relativeTime(generatedAt)}</span>}
      <span className={`box-conn${box === false ? " box-down" : ""}`} data-testid="box-conn" title="Cami box over Tailscale">
        {box ? "Tailscale/box: connected" : box === false ? "Tailscale/box: not reachable" : "Tailscale/box: checking…"}
      </span>
      <span className={`state-pill state-${camiState}`}>{camiState}</span>
      <span className="spacer" />
      {web ? (<>
        <button className="btn btn-xs" onClick={web.onAsk} aria-label="Ask Cami or type a command" data-testid="open-command">Ask</button>
        <button
          className={`btn icon${web.pushState === "enabled" ? " btn-push-on" : ""}`}
          onClick={web.onEnablePush}
          aria-label={pushTitle(web.pushState)}
          title={pushTitle(web.pushState)}
          data-testid="push-toggle"
        >
          <Icon d={BELL} />
        </button>
        <button className="btn icon" onClick={web.onRefresh} aria-label="Refresh" title="Refresh status" data-testid="refresh"><Icon d={REFRESH} /></button>
      </>) : <span className="muted kbd">⌘K</span>}
      <button
        className={`btn icon${muted ? " btn-muted" : ""}`}
        onClick={onToggleMute}
        aria-label={muted ? "Unmute Cami" : "Mute Cami"}
        title={muted ? "Unmute voice" : "Mute voice"}
        data-testid="mute-toggle"
      >
        <Icon d={SPEAKER + (muted ? CROSS : WAVES)} />
      </button>
      <button className="btn icon" onClick={onMic} aria-label="Voice" title="Talk to Cami (Option+Space)" data-testid="mic"><Icon d={MIC} /></button>
      <button className="btn icon" onClick={onSettings} aria-label="Settings" title="Settings" data-testid="open-settings"><Icon d={GEAR} /></button>
      {box === false && (
        <div className="box-tip" data-testid="box-tip" role="status">
          <span>{tsMsg || "Open Tailscale and connect, then check the box is online."}</span>
          {native?.tailscaleConnect && (
            <button className="btn btn-xs" onClick={() => void connectTailscale()} data-testid="tailscale-connect">Connect Tailscale</button>
          )}
        </div>
      )}
    </div>
  );
}

export function ReplyPanel({ text, hint = "Ask Cami with ⌘K or Option+Space." }: { text: string; hint?: string }) {
  return (
    <div className="reply" data-testid="reply-panel" aria-live="polite">
      <span className="reply-label">CAMI</span>
      <p data-testid="reply-text">{text || hint}</p>
    </div>
  );
}
