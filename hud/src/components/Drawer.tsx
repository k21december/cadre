import { useEffect } from "react";
import { money } from "../math";
import type { Build } from "../types";

export interface DrawerSel { id: string; title: string; detail?: string; build?: Build }

/** Side drawer for any clicked item: its detail, build phases if it's a build, and threads[id].
 *  Everything is rendered as React text: status data is untrusted, so no innerHTML anywhere. */
export function ThreadDrawer({ sel, thread, onClose }: { sel: DrawerSel; thread?: string; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  const b = sel.build;
  const phases = b?.phases ?? [];
  const total = phases.length ? phases.reduce((s, p) => s + (Number(p.cost) || 0), 0) : b?.cost;
  const text = thread ?? "No thread for this item yet.";
  return (
    <aside className="drawer" data-testid="drawer" role="dialog" aria-label={sel.title}>
      <header className="drawer-head">
        <h2>{sel.title}</h2>
        <button className="btn icon" onClick={onClose} aria-label="Close" data-testid="drawer-close">×</button>
      </header>
      {sel.detail && <p className="detail" data-testid="drawer-detail">{sel.detail}</p>}
      {b && (
        <>
          <table className="phases" data-testid="phases-table">
            <thead><tr><th>Phase</th><th>Engine</th><th>State</th><th>Cost</th></tr></thead>
            <tbody>
              {phases.map((p, i) => (
                <tr key={i} className={`state-${p.state}`}><td>{p.title}</td><td>{p.engine}</td><td>{p.state}</td><td>{money(p.cost)}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="total" data-testid="total-cost">Total cost: {money(total)}</p>
        </>
      )}
      <h3>Thread</h3>
      <pre className="thread-text" data-testid="thread-text">{text}</pre>
    </aside>
  );
}
