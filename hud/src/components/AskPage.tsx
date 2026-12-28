import { useCallback, useEffect, useRef, useState } from "react";
import { Markdown } from "../markdown";
import type { Board, BoardTask } from "../types";
import { statusLine } from "./Board";
import { Panel } from "./Panel";

export interface AskMsg {
  id: string;
  who: "me" | "cami";
  text: string;            // what you typed, or Cami's spoken line
  show?: string;           // Cami's long answer (Markdown)
  action?: Record<string, unknown> | null;
  task_id?: string | null;
  needs_approval?: boolean;
  ts: number;
  done?: string;           // "Approved" / "Skipped" once a button was used
}

const LS_THREAD = "cami_ask_thread_v1";
const LS_SPEAK = "cami_ask_speak_v1";
const KEEP = 200;
export const QUICK_MAX = 60;   // longer than this, or more than one line, opens the Ask page

const load = (): AskMsg[] => {
  try { const v = JSON.parse(localStorage.getItem(LS_THREAD) || "[]"); return Array.isArray(v) ? v : []; }
  catch { return []; }
};

/** The Ask thread, saved in localStorage so it survives reloads. */
export function useAskThread() {
  const [msgs, setMsgs] = useState<AskMsg[]>(load);
  useEffect(() => {
    try { localStorage.setItem(LS_THREAD, JSON.stringify(msgs.slice(-KEEP))); } catch { /* storage full/blocked */ }
  }, [msgs]);
  const add = useCallback((m: Omit<AskMsg, "id" | "ts">) =>
    setMsgs((p) => [...p, { ...m, id: `${Date.now()}-${p.length}`, ts: Date.now() }].slice(-KEEP)), []);
  const mark = useCallback((id: string, done: string) =>
    setMsgs((p) => p.map((m) => (m.id === id ? { ...m, done } : m))), []);
  const clear = useCallback(() => setMsgs([]), []);
  return { msgs, add, mark, clear };
}

/** Spoken replies: OFF unless you turn them on (saved per device). */
export function useSpeakPref() {
  const [on, setOn] = useState(() => { try { return localStorage.getItem(LS_SPEAK) === "1"; } catch { return false; } });
  const toggle = useCallback(() => setOn((v) => {
    try { localStorage.setItem(LS_SPEAK, v ? "0" : "1"); } catch { /* ignore */ }
    return !v;
  }), []);
  return { on, toggle };
}

const boardId = (m: AskMsg) => (typeof m.action?.board === "string" ? m.action.board : null);
const pageUrl = (m: AskMsg) => {
  const b = m.action?.browser as { url?: unknown } | undefined;
  return typeof b?.url === "string" && /^https?:\/\//i.test(b.url) ? b.url : null;
};
/** Edith's open question: the newest "ASK: ..." event on a waiting task. */
export const pendingQuestion = (t: BoardTask) =>
  t.status === "waiting-you" ? [...t.events].reverse().find((e) => /^ASK:/i.test(e.what))?.what.replace(/^ASK:\s*/i, "") ?? null : null;

function StatusCard({ t, onView, onAnswer }: { t: BoardTask; onView: () => void; onAnswer: (text: string) => void }) {
  const q = pendingQuestion(t);
  const [ans, setAns] = useState("");
  return (
    <div className={`ask-status st-${t.status}`} data-testid="ask-status">
      <button type="button" className="linkish" onClick={onView}>{statusLine(t)}</button>
      {q && (
        <form className="ask-answer" onSubmit={(e) => { e.preventDefault(); if (ans.trim()) { onAnswer(ans.trim()); setAns(""); } }}>
          <p><strong>{t.owner === "edith" ? "Edith asks:" : "Question:"}</strong> {q}</p>
          <input aria-label="Your answer" data-testid="ask-answer-input" value={ans} onChange={(e) => setAns(e.target.value)} />
          <button type="submit" className="btn btn-xs" disabled={!ans.trim()}>Reply</button>
        </form>
      )}
    </div>
  );
}

export function AskPage(props: {
  msgs: AskMsg[]; board: Board | null; busy: boolean; listening: boolean; speakOn: boolean;
  draft: string; setDraft: (s: string) => void;
  onSend: (text: string) => void; onMic: () => void; onToggleSpeak: () => void;
  onApprove: (m: AskMsg) => void; onSkip: (m: AskMsg) => void; onOpenLive: () => void;
  onViewTask: (id: string) => void; onAnswer: (boardId: string, text: string) => void; onClear: () => void;
}) {
  const { msgs, board, draft, setDraft } = props;
  const end = useRef<HTMLDivElement>(null);
  // Scroll the thread itself: scrollIntoView also moved the pager, so the app opened on Ask instead of its first page.
  useEffect(() => { const t = end.current?.parentElement; if (t) t.scrollTop = t.scrollHeight; }, [msgs.length]);
  const send = () => { if (draft.trim()) { props.onSend(draft.trim()); setDraft(""); } };
  return (
    <Panel name="ask" title="Ask Cami" pulsing={false} testId="ask-page"
      extra={<span className="ask-tools">
        <label className="ask-speak"><input type="checkbox" checked={props.speakOn} onChange={props.onToggleSpeak}
          data-testid="ask-speak" /> Speak replies</label>
        {msgs.length > 0 && <button type="button" className="btn btn-xs" onClick={props.onClear}>Clear</button>}
      </span>}>
      <div className="ask-thread" data-testid="ask-thread" aria-live="polite">
        {msgs.length === 0 && <p className="empty">Ask Cami anything. She can open pages in the Browser Automator, ask Jarvis, or hand work to Edith.</p>}
        {msgs.map((m) => {
          const bid = boardId(m);
          const t = bid ? board?.tasks.find((x) => x.id === bid) : undefined;
          const url = pageUrl(m);
          const live = !!m.action && ("browser" in m.action || t?.owner === "scripts");
          return (
            <div key={m.id} className={`ask-msg ask-${m.who}`} data-testid={`ask-msg-${m.who}`}>
              {m.who === "me" ? <p className="ask-text">{m.text}</p> : <>
                <p className="ask-say">{m.text}</p>
                {m.show && m.show.trim() !== m.text.trim() && <Markdown text={m.show} />}
                {t && <StatusCard t={t} onView={() => props.onViewTask(t.id)} onAnswer={(a) => props.onAnswer(t.id, a)} />}
                <div className="ask-actions">
                  {m.needs_approval && m.task_id && !m.done && <>
                    <button type="button" className="btn btn-xs btn-red" data-testid="ask-approve" onClick={() => props.onApprove(m)}>Approve</button>
                    <button type="button" className="btn btn-xs" data-testid="ask-skip" onClick={() => props.onSkip(m)}>Skip</button>
                  </>}
                  {m.done && <span className="muted">{m.done}</span>}
                  {live && <button type="button" className="btn btn-xs" data-testid="ask-open-live" onClick={props.onOpenLive}>Open Browser Automator</button>}
                  {bid && <button type="button" className="btn btn-xs" data-testid="ask-view-task" onClick={() => props.onViewTask(bid)}>View task</button>}
                  {url && <a className="btn btn-xs" href={url} target="_blank" rel="noopener noreferrer">Open page</a>}
                </div>
              </>}
            </div>
          );
        })}
        {props.busy && <p className="muted" data-testid="ask-busy">Cami is thinking…</p>}
        <div ref={end} />
      </div>
      <div className="ask-box">
        <textarea data-testid="ask-input" aria-label="Message Cami" rows={3} value={draft}
          placeholder="Ask Cami… (Enter sends, Shift+Enter for a new line)"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
        <div className="ask-box-btns">
          <button type="button" className={`btn${props.listening ? " btn-red" : ""}`} data-testid="ask-mic" onClick={props.onMic}
            aria-label={props.listening ? "Stop listening" : "Speak to Cami"}>{props.listening ? "Stop" : "Mic"}</button>
          <button type="button" className="btn" data-testid="ask-send" disabled={!draft.trim()} onClick={send}>Send</button>
        </div>
      </div>
    </Panel>
  );
}

/** Home's small bar: short one-line commands go straight to Cami; anything longer opens the Ask page. */
export function QuickAsk({ onSend, onOpen }: { onSend: (t: string) => void; onOpen: (draft: string) => void }) {
  const [t, setT] = useState("");
  return (
    <form className="quick-ask" data-testid="quick-ask" onSubmit={(e) => {
      e.preventDefault();
      const v = t.trim();
      if (!v) return onOpen("");
      if (v.length > QUICK_MAX) onOpen(v); else onSend(v);
      setT("");
    }}>
      <input aria-label="Quick ask" data-testid="quick-ask-input" value={t} placeholder="Quick ask Cami…" onChange={(e) => setT(e.target.value)} />
      <button type="submit" className="btn btn-xs">Ask</button>
    </form>
  );
}
