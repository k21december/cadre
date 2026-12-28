import { useCallback, useEffect, useState } from "react";
import { ipc } from "@ipc";
import { money } from "../math";
import type { Board, BoardTask } from "../types";
import { Empty, Panel } from "./Panel";

export const BOARD_POLL_MS = 4000;
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const hhmm = (s?: string) => (s ? s.slice(11, 16) : "");

/** One poll of the box's task board, shared by the Board page, the Now feed and the Ask page's status cards. */
export function useBoard() {
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState("");
  const refresh = useCallback(async () => {
    if (!ipc.camiBoard) return;
    try {
      setBoard(await ipc.camiBoard());
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
    const id = window.setInterval(() => { if (document.visibilityState !== "hidden") void refresh(); }, BOARD_POLL_MS);
    return () => window.clearInterval(id);
  }, [refresh]);
  return { board, error, refresh };
}

/** "Edith: fixing noVNC, step 2/4" */
export const statusLine = (t: BoardTask) =>
  `${cap(t.owner)}: ${t.title}${t.step ? `, ${t.step}` : ""} (${t.status})`;

export function BoardPanel({ board, error, open }: { board: Board | null; error: string; open: (id: string) => void }) {
  const tasks = board?.tasks ?? [];
  return (
    <Panel name="board" title="Board" pulsing={false} testId="board-panel">
      <div className="panel-scroll">
        {error && <p className="result" data-testid="board-error">{error}</p>}
        {tasks.length === 0 ? <Empty>No bot tasks yet.</Empty> : (
          <table className="board-table" data-testid="board-table">
            <thead><tr><th>Who</th><th>Task</th><th>Status</th><th>Step</th><th>Cost</th><th>Updated</th></tr></thead>
            <tbody>
              {tasks.map((t) => (
                <tr key={t.id} className={`board-row st-${t.status}`} data-testid="board-row" tabIndex={0}
                  onClick={() => open(t.id)} onKeyDown={(e) => { if (e.key === "Enter") open(t.id); }}>
                  <td>{cap(t.owner)}</td><td>{t.title}</td><td>{t.status}</td><td>{t.step || "-"}</td>
                  <td>{money(t.cost_usd)}</td><td>{hhmm(t.updated)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </Panel>
  );
}

/** Full who-did-what history for one board task. Plain React text, no innerHTML. */
export function BoardDrawer({ task, onClose }: { task: BoardTask; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <aside className="drawer" data-testid="board-drawer" role="dialog" aria-label={task.title}>
      <header className="drawer-head">
        <h2>{task.title}</h2>
        <button className="btn icon" onClick={onClose} aria-label="Close" data-testid="drawer-close">×</button>
      </header>
      <p className="detail">{cap(task.owner)} · {task.status}{task.step ? ` · ${task.step}` : ""} · {money(task.cost_usd)}</p>
      <h3>History</h3>
      <ol className="board-events" data-testid="board-events">
        {task.events.map((e, i) => (
          <li key={i}><span className="muted">{hhmm(e.at)}</span> <strong>{cap(e.who)}</strong> {e.what}</li>
        ))}
      </ol>
    </aside>
  );
}

/** Home "Now" feed: one line per bot from the board. */
export function NowFeed({ board }: { board: Board | null }) {
  const lines = board?.summary ?? [];
  if (!lines.length) return null;
  return (
    <ul className="now-feed" data-testid="now-feed" aria-label="Now">
      {lines.map((l) => <li key={l}>{l}</li>)}
    </ul>
  );
}
