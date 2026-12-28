import { useEffect, useRef, useState } from "react";
import type { Counts, Need, Panel as PanelName } from "../types";
import { AnimatedNumber } from "./AnimatedNumber";
import { NeedsPanel, type Open } from "./panels";

type Run = (text: string) => Promise<string>;
type Pulsing = ReadonlySet<PanelName>;

/** Home: the two numbers that matter, then only the top "Needs you" item. */
export function HomeStats({ counts }: { counts: Counts }) {
  const nums = [
    { key: "needs", label: "needs you", value: counts.needs },
    { key: "ready", label: "ready", value: counts.ready },
  ];
  return (
    <div className="big-nums" data-testid="home-stats">
      {nums.map((n) => (
        <div key={n.key} className={`big-num big-${n.key}${n.key === "needs" && n.value > 0 ? " hot" : ""}`}>
          <AnimatedNumber value={n.value} testId={`big-${n.key}`} />
          <span className="big-label">{n.label}</span>
        </div>
      ))}
    </div>
  );
}

export function TopNeed({ needs = [], pulsing, open, run }: { needs?: Need[]; pulsing: Pulsing; open: Open; run: Run }) {
  const [i, setI] = useState(0);
  const seen = useRef<Set<string> | null>(null);
  // A question that just arrived jumps to the front (not on first load, when everything is "new").
  useEffect(() => {
    const ids = needs.map((n) => n.qid ?? "");
    const fresh = seen.current ? ids.findIndex((q) => q && !seen.current!.has(q)) : -1;
    if (fresh >= 0) setI(fresh);
    seen.current = new Set(ids);
  }, [needs]);
  const k = needs.length ? Math.min(i, needs.length - 1) : 0;
  return (
    <div className="top-need">
      <NeedsPanel needs={needs.slice(k, k + 1)} pulsing={pulsing} open={open} run={run} />
      {needs.length > 1 && (
        <div className="top-need-nav">
          <button type="button" className="btn btn-xs" data-testid="need-prev" disabled={k === 0} onClick={() => setI(k - 1)}>Previous</button>
          <span className="muted" data-testid="need-pos">{k + 1} of {needs.length}</span>
          <button type="button" className="btn btn-xs" data-testid="need-next" disabled={k >= needs.length - 1} onClick={() => setI(k + 1)}>Next</button>
        </div>
      )}
    </div>
  );
}
