import { useEffect, useState, type ReactNode } from "react";
import { ipc } from "@ipc";
import { OFFLINE_MS } from "../humanize";
import type { Need, NowAgent, NowData, NowNeed, NowTask } from "../types";
import { Empty, Panel } from "./Panel";
import { NeedsPanel, type Open } from "./panels";

export const NOW_POLL_MS = 30_000;
const NEEDS_SHOWN = 5;
const DOWN = "Box not reachable.";

const ms = (ts?: string | null) => (ts ? Date.parse(ts) : NaN);
const since = (ts: string | null | undefined, now: number) => now - ms(ts);   // NaN when there is no time
const day = (d: Date) => d.toLocaleDateString("en-US", { month: "short", day: "numeric" });

/** 14 min, 2 h 5 min, 3 days */
export function span(d: number): string {
  const m = Math.max(0, Math.floor(d / 60_000));
  if (m < 60) return `${m} min`;
  if (m < 1440) return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
  const n = Math.floor(m / 1440);
  return `${n} day${n === 1 ? "" : "s"}`;
}
const ago = (d: number) => (Number.isNaN(d) ? "" : d < 60_000 ? "just now" : `${span(d)} ago`);

export function clock(ts: string | undefined | null, now: number): string {
  const d = new Date(ms(ts));
  if (Number.isNaN(d.getTime())) return "an unknown time";
  const t = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date(now).toDateString() ? t : `${day(d)}, ${t}`;
}

/** The box marks stale rows; the page checks again, because a copy keeps getting older after the box stops. */
export const agentStale = (a: NowAgent, now: number) =>
  !!a.stale || (["running", "waiting"].includes(a.state) && since(a.at, now) > OFFLINE_MS)
  || (a.state === "idle" && since(a.next_at, now) > OFFLINE_MS);

function agentTime(a: NowAgent, now: number): string {
  if (agentStale(a, now)) return a.state === "idle" ? `Missed its run ${span(since(a.next_at, now))} ago` : `No update for ${span(since(a.at, now))}`;
  if (a.state === "idle" && since(a.next_at, now) < 0) return `Next run in ${span(-since(a.next_at, now) + 59_000)}`;
  return ago(since(a.at, now));
}

/** YYYY-MM-DD as words. Compared as local days, so "today" is your today. */
export function dueWords(due: string, now: number): { text: string; soon: boolean } {
  const d = new Date(`${due.slice(0, 10)}T00:00`);
  if (Number.isNaN(d.getTime())) return { text: `Due ${due}`, soon: true };
  const days = Math.round((d.getTime() - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000);
  return { text: days < 0 ? `Was due ${day(d)}` : days === 0 ? "Due today" : days === 1 ? "Due tomorrow" : `Due ${day(d)}`, soon: days <= 1 };
}

const KIND: Record<string, string> = { login: "Login", approval: "Approve", question: "Question" };
const TASK_ORDER = ["running", "paused", "stopped", "unknown", "done"];
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** Polls the box every 30 s; when it can't be reached, the published copy (or the last answer, if newer) is shown. */
export function useNow(published?: NowData) {
  const [st, setSt] = useState<{ live: NowData | null; error: string | null; now: number }>({ live: null, error: null, now: Date.now() });
  useEffect(() => {
    let on = true;
    const poll = async () => {
      if (document.visibilityState === "hidden") return;
      try {
        const live = await ipc.camiNow?.();
        if (on && live) setSt({ live, error: null, now: Date.now() });
      } catch (e) {
        const m = e instanceof Error ? e.message : String(e);
        const error = /password|address/i.test(m) ? "Not signed in to the box. Add the Cami address and password in Settings." : /HTTP \d+/.test(m) ? "The box answered with an error." : DOWN;
        if (on) setSt((p) => ({ live: p.live, error, now: Date.now() }));
      }
    };
    void poll();
    const id = window.setInterval(() => void poll(), NOW_POLL_MS);
    const wake = () => void poll();   // a phone stops timers in the background: refresh as soon as you look
    document.addEventListener("visibilitychange", wake);
    return () => { on = false; window.clearInterval(id); document.removeEventListener("visibilitychange", wake); };
  }, []);
  const newer = !st.live || ms(published?.generated_at) > ms(st.live.generated_at) ? published ?? st.live : st.live;
  return { data: st.error || !st.live ? newer ?? null : st.live, error: st.error, now: st.now };
}

/** noVNC's password goes in the #fragment, so one tap lands in the browser. Only ever added to the box's own noVNC page. */
function useBrowserLink(signedIn: boolean) {
  const [live, setLive] = useState<string | null>(null);
  useEffect(() => {
    if (signedIn) void ipc.camiLiveUrl?.().then(setLive);
  }, [signedIn]);
  return (link: string) => {
    try {
      const a = new URL(link), b = new URL(live ?? "");
      return a.hostname === b.hostname && a.pathname.endsWith("/vnc.html") && !a.hash ? link + b.hash : link;
    } catch {
      return link;
    }
  };
}

const web = (link?: string) => (/^https?:\/\//i.test(link ?? "") ? link! : "");

function NeedItem({ n, now, href, questions, run, open, goPage }: {
  n: NowNeed; now: number; href: string; questions: Need[]; run: (t: string) => Promise<string>; open: Open; goPage: (id: string) => void;
}) {
  const [shown, setShown] = useState(false);
  const due = n.deadline ? dueWords(n.deadline, now) : null;
  const body = (<>
    <span className="now-main">
      <span className="now-line"><span className="now-kind">{KIND[n.kind] ?? cap(n.kind)}</span></span>
      <span className="now-sub">{n.what}</span>
      {due && <span className={due.soon ? "now-sub now-red" : "now-sub"}>{due.text}</span>}
    </span>
    <span className="now-go">{href ? n.link_label || "Open" : questions.length ? (shown ? "Close" : "Answer") : "Review"}</span>
  </>);
  return (
    <li data-testid={`now-need-${n.id}`}>
      {href ? <a className="now-row now-tap" href={href} target="_blank" rel="noopener noreferrer">{body}</a>
        : <button type="button" className="now-row now-tap" aria-expanded={questions.length ? shown : undefined}
            onClick={() => (questions.length ? setShown((v) => !v) : goPage("approve"))}>{body}</button>}
      {shown && questions.length > 0 && <NeedsPanel needs={questions} pulsing={new Set()} open={open} run={run} />}
    </li>
  );
}

const Row = ({ title, sub, side, red, state, testId, children }: {
  title: ReactNode; sub?: ReactNode; side?: ReactNode; red?: boolean; state?: string; testId?: string; children?: ReactNode;
}) => (
  <li className={`now-row${red ? " now-stale" : ""}`} data-testid={testId}>
    <span className="now-main"><span className="now-line"><strong>{title}</strong>{state && <span className="muted"> {state}</span>}</span>
      {sub && <span className="now-sub">{sub}</span>}
      {side && children && <span className="now-side now-under">{side}</span>}</span>
    {side && !children && <span className="now-side">{side}</span>}
    {children}
  </li>
);

export function NowPage({ published, needs = [], run, open, goPage }: {
  published?: NowData; needs?: Need[]; run: (t: string) => Promise<string>; open: Open; goPage: (id: string) => void;
}) {
  const { data, error, now } = useNow(published);
  const browser = useBrowserLink(!!data && !error);
  const [all, setAll] = useState(false);
  if (!data) return <p className="now-note" role="status" data-testid="now-note">{error ? `${error} No saved copy yet.` : "Loading…"}</p>;

  const agents = data.agents ?? [], waiting = data.needs ?? [], box = data.box;
  const tasks = [...(data.tasks ?? [])].sort((a: NowTask, b: NowTask) => TASK_ORDER.indexOf(a.state) - TASK_ORDER.indexOf(b.state));
  const beat = since(box?.heartbeat, now);

  const needsPanel = (
    <Panel name="needs" title="Needs you" accent="red" pulsing={false} testId="now-needs"
      extra={waiting.length > 0 ? <span className="muted">{waiting.length} waiting</span> : undefined}>
      {waiting.length === 0 ? <Empty>Nothing is waiting on you.</Empty> : (
        <ul className="now-list">
          {(all ? waiting : waiting.slice(0, NEEDS_SHOWN)).map((n) => {
            const ref = needs.find((x) => x.qid === n.id)?.ref;
            return <NeedItem key={n.id} n={n} now={now} href={web(n.link) && browser(n.link)} run={run} open={open} goPage={goPage}
              questions={needs.filter((x) => x.qid === n.id || (!!ref && x.ref === ref))} />;
          })}
          {waiting.length > NEEDS_SHOWN && (
            <li><button type="button" className="btn now-more" onClick={() => setAll((v) => !v)}>
              {all ? "Show fewer" : `Show ${waiting.length - NEEDS_SHOWN} more`}</button></li>
          )}
        </ul>
      )}
    </Panel>
  );

  return (<>
    {error && <p className="now-note now-red" role="status" data-testid="now-note">{error} Showing data from {clock(data.generated_at, now)}.</p>}
    {waiting.length > 0 && needsPanel}
    <Panel name="now" title="Now" pulsing={false} testId="now-agents">
      <ul className="now-list">
        {agents.map((a) => (
          <Row key={a.id} testId={`now-agent-${a.id}`} red={agentStale(a, now)} title={a.name}
            state={a.at ? cap(a.state) : ""} sub={a.step} side={agentTime(a, now)}>
            {web(a.link) ? <a className="btn now-open" href={browser(web(a.link))} target="_blank" rel="noopener noreferrer" aria-label={`Watch ${a.name}`}>Watch</a> : null}
          </Row>
        ))}
      </ul>
    </Panel>
    {waiting.length === 0 && needsPanel}
    <Panel name="now" title="Task board" pulsing={false} testId="now-tasks">
      <ul className="now-list">
        {tasks.map((t) => <Row key={t.id} title={t.name} sub={t.next} side={t.state === "unknown" ? "Not reported" : cap(t.state)} testId={`now-task-${t.id}`} />)}
      </ul>
    </Panel>
    {box && (
      <Panel name="now" title="Box health" pulsing={false} testId="now-box">
        <ul className="now-list">
          <Row title="Box" side={error ? "Paused or not reachable" : cap(box.state)} red={!!error || box.state !== "awake"} />
          <Row title="Services" side={`${box.services_up}/${box.services_total} running`} red={box.services_up < box.services_total} />
          <Row title="Last heartbeat" side={box.heartbeat ? `${clock(box.heartbeat, now)}, ${ago(beat)}` : "None"} red={!(beat <= OFFLINE_MS)} />
          <Row title="Keep awake routine" side={box.keep_awake?.on ? "On" : "Off"} sub={box.keep_awake?.note} red={!box.keep_awake?.on} />
        </ul>
      </Panel>
    )}
  </>);
}
