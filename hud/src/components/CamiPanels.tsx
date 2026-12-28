import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ipc } from "@ipc";
import { money } from "../math";
import type { CamiActionResult, CamiTask, CamiTasks } from "../types";
import { Empty, Panel } from "./Panel";

export const POLL_MS = 3000;

// One label per field; data-label lets the UI check assert no label repeats in a card.
const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="cami-field">
    <span className="cami-label" data-label={label}>{label}</span>
    <span className="cami-value">{children}</span>
  </div>
);

function TaskCard({ t, onStop }: { t: CamiTask; onStop: (id: string) => void }) {
  return (
    <li className="cami-card" data-testid="cami-task-card">
      <div className="cami-card-head">
        <strong className="cami-goal">{t.goal}</strong>
        <button type="button" className="btn btn-xs btn-red" data-testid="cami-stop" onClick={() => onStop(t.id)}>Stop</button>
      </div>
      {t.status && t.status !== "running" && <span className="tag cami-status">{t.status}</span>}
      <Field label="Step">{t.step || "-"}</Field>
      <Field label="Tool">{t.tool || "-"}</Field>
      <Field label="Cost">{money(t.cost)}</Field>
      <Field label="Log">
        <ul className="cami-log">{(t.log ?? []).slice(-3).map((l, i) => <li key={i}>{l}</li>)}</ul>
      </Field>
    </li>
  );
}

export function TasksPanel({ data, error, onStop }: { data: CamiTasks | null; error: string; onStop: (id: string) => void }) {
  const running = data?.running ?? [];
  const history = data?.history ?? [];
  return (
    <Panel name="tasks" title="Cami tasks" pulsing={false} testId="cami-tasks-panel">
      <div className="panel-scroll">
        {error && <p className="result" data-testid="cami-error">{error}</p>}
        {running.length === 0 ? <Empty>Cami isn't working on anything.</Empty> : (
          <ul className="list">{running.map((t) => <TaskCard key={t.id} t={t} onStop={onStop} />)}</ul>
        )}
        {history.length > 0 && (
          <>
            <h3 className="cami-sub">History</h3>
            <ul className="list cami-history">
              {history.map((t) => (
                <li key={t.id} className="cami-history-row">
                  <span className="cami-goal">{t.goal}</span>
                  <span className="muted">{t.status}</span>
                  <span className="muted">{money(t.cost)}</span>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </Panel>
  );
}

export function LivePanel({ camiUrl, data, onTakeover, onHandback }: {
  camiUrl?: string; data: CamiTasks | null; onTakeover: () => void; onHandback: () => void;
}) {
  const b = data?.browser ?? null;
  // Signed in: open noVNC directly with its password (no Credentials prompt). Otherwise the box's /live page.
  const [direct, setDirect] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    if (camiUrl && ipc.camiLiveUrl) void ipc.camiLiveUrl().then((u) => { if (alive) setDirect(u); });
    return () => { alive = false; };
  }, [camiUrl]);
  return (
    <Panel name="live" title="Browser Automator" pulsing={false} testId="cami-live-panel">
      {/* No task owns the browser: nothing to take over, so say it's yours instead of showing greyed buttons. */}
      <p className="cami-owner" data-testid="cami-owner">{b ? `Browser: ${b.goal}` : "Browser: free — click in the view to drive"}</p>
      {b && <div className="cami-live-controls">
        <span className="muted" data-testid="cami-mode">{b.mode === "human" ? "Mode: you're driving" : "Mode: Cami is driving"}</span>
        <button type="button" className="btn btn-xs" data-testid="cami-takeover" disabled={b.mode === "human"} onClick={onTakeover}>Take over</button>
        <button type="button" className="btn btn-xs" data-testid="cami-handback" disabled={b.mode !== "human"} onClick={onHandback}>Hand back</button>
      </div>}
      {camiUrl ? (
        // Cross-origin frame: scripts for noVNC, but no top navigation or popups.
        <iframe className="cami-live" data-testid="cami-live-frame" title="Browser Automator" src={direct || `${camiUrl}/live`}
          sandbox="allow-scripts allow-same-origin allow-forms" />
      ) : <Empty>Set the Cami address in Settings.</Empty>}
    </Panel>
  );
}

/** Both Cami panels share one poll of the box's task list. */
export function useCamiTasks() {
  const [data, setData] = useState<CamiTasks | null>(null);
  const [error, setError] = useState("");
  const refresh = useCallback(async () => {
    try {
      setData(await ipc.camiTasks());
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
    // shortcut: polls every 3 s instead of SSE because the box API has no stream; upgrade to an SSE event when the box offers one.
    const id = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(id);
  }, [refresh]);
  const act = useCallback(async (p: Promise<CamiActionResult>) => {
    try {
      const r = await p;
      setError(r.error ?? "");
    } catch (e) {
      setError(String(e));
    }
    await refresh();
  }, [refresh]);
  return { data, error, act };
}
