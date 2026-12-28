import { useState, type KeyboardEvent } from "react";
import { formatActivity, summarizeNeed } from "../humanize";
import type { Activity, Build, Need, Panel as PanelName, PlanItem, ReadyItem } from "../types";
import { Empty, Panel } from "./Panel";
import { Ring } from "./Ring";

export type Open = (sel: { id: string; title: string; detail?: string; build?: Build }) => void;
type Run = (text: string) => Promise<string>;
interface Base { pulsing: ReadonlySet<PanelName>; open: Open }

export function TodayPanel({ plan = [], pulsing, open }: Base & { plan?: PlanItem[] }) {
  return (
    <Panel name="today" title="Today plan" pulsing={pulsing.has("today")}>
      {plan.length === 0 ? <Empty>Nothing planned for today.</Empty> : (
        <ul className="list panel-scroll">
          {plan.map((p, i) => (
            <li key={p.id ?? i}>
              <button className={`item${p.done ? " done" : ""}`} data-testid={`item-${p.id}`}
                onClick={() => open({ id: p.id ?? "", title: p.title ?? "Plan item", detail: p.detail })}>
                <span className="tick" aria-label={p.done ? "done" : "open"}>{p.done ? "✓" : "○"}</span>
                <span>{p.title}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

export function BuildsPanel({ builds = [], pulsing, open }: Base & { builds?: Build[] }) {
  return (
    <Panel name="builds" title="Builds" pulsing={pulsing.has("builds")}
      extra={<span className="muted">{builds.length} projects · click ring for details</span>}>
      {builds.length === 0 ? <Empty>No builds.</Empty> : (
        <ul className="rings rings-compact" data-testid="builds-row">
          {builds.map((b, i) => (
            <li key={b.id ?? i}>
              <button className={`build build-compact state-${b.state}`} data-testid={`item-${b.id}`}
                title={`${b.name} (${b.state}) — ${b.phase ?? 0}/${b.phases_total ?? 0}`}
                onClick={() => open({ id: b.id ?? "", title: b.name ?? "Build", build: b })}>
                <Ring value={b.phase ?? 0} total={b.phases_total ?? 0} label={`${b.phase ?? 0}/${b.phases_total ?? 0}`} size={42} />
                <span className="build-name">{b.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

export function ReadyPanel({ ready = [], pulsing, open, run }: Base & { ready?: ReadyItem[]; run: Run }) {
  const [confirming, setConfirming] = useState(false);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const [sent, setSent] = useState<Record<string, "approved" | "skipped">>({});
  const approveAll = async () => { setConfirming(false); setMsg(await run("approve all")); };
  // Row stays until status.json drops it; "sent" only means the command was posted.
  const one = async (id: string, verb: "approve_item" | "skip_item") => {
    setBusy((b) => new Set(b).add(id));
    const res = await run(`${verb} ${id}`);
    setMsg(res);
    setBusy((b) => { const n = new Set(b); n.delete(id); return n; });
    if (!res.startsWith("Error")) setSent((s) => ({ ...s, [id]: verb === "approve_item" ? "approved" : "skipped" }));
  };
  return (
    <Panel name="ready" title="Ready to approve" accent="red" pulsing={pulsing.has("ready")}>
      {ready.length === 0 ? <Empty>Nothing waiting for approval.</Empty> : (
        <ul className="list panel-scroll">
          {ready.map((r, i) => {
            const label = r.title ?? "";
            const done = r.id ? sent[r.id] : undefined;
            return (
              <li key={r.id ?? i} className={`ready-row${done ? " sent" : ""}`} aria-label={done ? `${label} (${done}, sent)` : undefined}>
                <button className="item" data-testid={`item-${r.id}`} onClick={() => open({ id: r.id ?? "", title: label })}>
                  <span className="tag">{r.kind}</span>
                  <span>{r.title}</span>
                </button>
                {r.id && (
                  <span className="ready-row-actions">
                    <button className="btn btn-sm" data-testid={`approve-item-${r.id}`} aria-label={`Approve ${label}`} disabled={busy.has(r.id)} onClick={() => one(r.id!, "approve_item")}>Approve</button>
                    <button className="btn btn-sm" data-testid={`skip-item-${r.id}`} aria-label={`Skip ${label}`} disabled={busy.has(r.id)} onClick={() => one(r.id!, "skip_item")}>Skip</button>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <div className="actions">
        {!confirming ? (
          <button className="btn btn-sm btn-red" data-testid="approve-all" onClick={() => setConfirming(true)}>Approve all</button>
        ) : (
          <span className="confirm" role="group" aria-label="Confirm approve all">
            <span>Approve everything?</span>
            <button className="btn btn-sm btn-red" data-testid="approve-confirm" onClick={() => void approveAll()}>Yes, approve all</button>
            <button className="btn btn-sm" data-testid="approve-cancel" onClick={() => setConfirming(false)}>Cancel</button>
          </span>
        )}
      </div>
      {msg && <p className="result" data-testid="ready-result">{msg}</p>}
    </Panel>
  );
}

function NeedRow({ need, open, run }: { need: Need; open: Open; run: Run }) {
  const [text, setText] = useState("");
  const [msg, setMsg] = useState("");
  const [showDetails, setShowDetails] = useState(false);
  const qid = need.qid ?? "";
  const headline = summarizeNeed(need.question, need.ref);

  const sendText = async (answer: string) => {
    const clean = answer.trim();
    if (!clean) return;
    const res = await run(`answer ${qid} ${clean}`);
    setMsg(res);
    if (!res.startsWith("Error")) setText("");
  };

  const onKey = (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); void sendText(text); } };

  return (
    <li className="need" data-testid={`need-${qid}`}>
      <div className="need-head">
        <button type="button" className="need-headline" data-testid={`item-${qid}`} title={headline} onClick={() => open({ id: qid, title: headline, detail: need.question })}>{headline}</button>
        <button
          type="button"
          className="btn-link"
          data-testid={`details-${qid}`}
          aria-expanded={showDetails}
          onClick={() => setShowDetails((v) => !v)}
        >
          {showDetails ? "hide" : "details"}
        </button>
      </div>
      {showDetails && (
        <div className="need-details" data-testid={`details-body-${qid}`}>
          <p className="need-full">{need.question}</p>
          <button
            type="button"
            className="btn-link"
            data-testid={`open-thread-${qid}`}
            onClick={() => open({ id: qid, title: headline, detail: need.question })}
          >
            Open thread ({qid})
          </button>
        </div>
      )}
      <div className="quick-answers" role="group" aria-label={`Quick answers for ${qid}`}>
        <button type="button" className="btn btn-xs" data-testid={`quick-yes-${qid}`} onClick={() => void sendText("Yes")}>Yes</button>
        <button type="button" className="btn btn-xs" data-testid={`quick-no-${qid}`} onClick={() => void sendText("No")}>No</button>
        <button type="button" className="btn btn-xs" data-testid={`quick-manual-${qid}`} onClick={() => void sendText("I'll do it by hand")}>I'll do it by hand</button>
      </div>
      <div className="answer">
        <input aria-label={`Answer ${qid}`} data-testid={`answer-${qid}`} value={text} placeholder="Or type an answer…"
          onChange={(e) => setText(e.target.value)} onKeyDown={onKey} />
        <button className="btn btn-xs" data-testid={`send-${qid}`} onClick={() => void sendText(text)}>Send</button>
      </div>
      {msg && <p className="result">{msg}</p>}
    </li>
  );
}

export function NeedsPanel({ needs = [], pulsing, open, run }: Base & { needs?: Need[]; run: Run }) {
  return (
    <Panel name="needs" title="Needs you" accent="red" pulsing={pulsing.has("needs")}
      extra={needs.length > 0 ? <span className="muted">{needs.length} open</span> : undefined}>
      {needs.length === 0 ? <Empty>Nothing needs you right now.</Empty> : (
        <ul className="list panel-scroll">{needs.map((n, i) => <NeedRow key={n.qid ?? i} need={n} open={open} run={run} />)}</ul>
      )}
    </Panel>
  );
}

const byNewest = (a: Activity, b: Activity) => (Date.parse((b.ts ?? "").replace(/\s+/, "T")) || 0) - (Date.parse((a.ts ?? "").replace(/\s+/, "T")) || 0);

export function ActivityPanel({ activity = [], pulsing, open }: Base & { activity?: Activity[] }) {
  const rows = [...activity].sort(byNewest);
  return (
    <Panel name="activity" title="Activity log" pulsing={pulsing.has("activity")}
      extra={<span className="muted">{rows.length}</span>}>
      {rows.length === 0 ? <Empty>No activity yet.</Empty> : (
        <ol className="list log panel-scroll">
          {rows.map((a, i) => {
            const f = formatActivity(a);
            return (
              <li key={a.id ? `${a.id}-${i}` : i}>
                <button
                  className="item activity-item"
                  data-testid={`item-${a.id}`}
                  onClick={() => open({ id: a.id ?? "", title: f.title || "Activity", detail: f.rawText })}
                >
                  <time dateTime={a.ts}>{f.relTime || shortTime(a.ts)}</time>
                  <span className="activity-body">
                    {f.title && <strong className="activity-title">{f.title}</strong>}
                    <span className="activity-summary">{f.summary}</span>
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
}

export function shortTime(ts?: string) {
  const d = new Date((ts ?? "").replace(/\s+/, "T"));
  return isNaN(d.getTime()) ? (ts ?? "") : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
