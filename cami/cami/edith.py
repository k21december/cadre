"""Cami -> Edith hand-offs: build/fix/system work runs as a `claude -p` job on the box (runner.run_task, same $5 cap,
policy gate already passed in router.handle, your deny rules in .claude/settings.json on top), registered
as a board task (owner edith) whose step and cost stream into board events for the Ask page's live status card.

Questions: Edith ends with a line "ASK: <question>" -> the board task goes waiting-you, the Ask page shows a reply
box, and answer() resumes the same Claude session (--resume <session id>) with the owner's answer.
"""
import re
import threading
import uuid

from . import board, tasks
from .reply import Reply

# Edith may read, edit and run commands; deny rules (no check/test edits, no secrets) still apply on top.
TOOLS = "Read,Glob,Grep,Edit,Write,Bash,WebSearch,WebFetch"
NOTE = """You are Edith, the engineer on the owner's box (Cami handed you this). Work in small steps.
Never edit a build's check or test files. Never push, send, submit, delete or buy anything: stop and say approval is needed.
If you need a decision only the owner can make, end your output with one line 'ASK: <one short question>' and stop;
you will be resumed with the owner's answer."""
_ASK = re.compile(r"^\s*ASK:\s*(.+)$", re.M)
_sessions: dict[str, str] = {}   # board id -> claude session id (also kept in the board task's inputs)


class BoardMirror:
    """A task Registry that also streams step/cost into the board task, one event per new step."""

    def __init__(self, reg, bid: str):
        self.reg, self.bid, self.last = reg, bid, None

    def __getattr__(self, name):
        return getattr(self.reg, name)

    def update(self, tid, step=None, tool=None, cost=None, log_line=None):
        out = self.reg.update(tid, step=step, tool=tool, cost=cost, log_line=log_line)
        fields = {"cost_usd": round(float(cost), 4)} if cost is not None else {}
        if step and step != self.last:
            self.last = step
            fields["step"] = step[:60]
        board.mod().update(self.bid, "edith", fields.get("step"), **fields)
        return out


def _run(bid: str, prompt: str, kind: str, cap_usd: float, on_progress, run_task, extra: list) -> Reply:
    from . import runner
    run_task = run_task or runner.run_task
    b = board.mod()
    b.update(bid, "edith", "started", status="running")
    reply = run_task(prompt, cap_usd=cap_usd, on_progress=on_progress, kind=kind,
                     registry=BoardMirror(tasks.default, bid), extra_args=extra + ["--allowedTools", TOOLS])
    t = tasks.default.get(reply.task_id) if reply.task_id else None
    q = _ASK.findall(f"{reply.show}\n{reply.say}")
    if q:
        b.update(bid, "edith", f"ASK: {q[-1].strip()}", status="waiting-you", step="waiting for your answer")
        return Reply(say=f"Edith has a question: {q[-1].strip()}", show=reply.show,
                     action={"board": bid}, task_id=reply.task_id)
    ok = bool(t and t["status"] == "done")
    b.update(bid, "edith", reply.say, status="done" if ok else "failed", result=(reply.show or "")[-2000:])
    reply.action = {**(reply.action or {}), "board": bid}
    return reply


def run(bid: str, text: str, kind: str = "debug", cap_usd: float = 5.0, on_progress=None, run_task=None) -> Reply:
    """Start Edith on a board task. run_task is injectable so tests never spend money."""
    sid = str(uuid.uuid4())
    _sessions[bid] = sid
    t = board.mod().get(bid) or {}
    board.mod().update(bid, "cami", f"Edith session {sid[:8]}", inputs={**t.get("inputs", {}), "session": sid})
    return _run(bid, f"{NOTE}\n\nTask from the owner: {text}", kind, cap_usd, on_progress, run_task, ["--session-id", sid])


def answer(bid: str, text: str, run_task=None, wait: bool = False):
    """The owner's reply to Edith's question: resume her session with it (in a thread unless wait=True)."""
    t = board.mod().get(bid)
    if not t or t["owner"] != "edith" or t["status"] != "waiting-you":
        return None
    sid = (t.get("inputs") or {}).get("session") or _sessions.get(bid)
    board.mod().update(bid, "owner", f"answer: {text[:300]}", status="running", step="resuming with your answer")
    extra = ["--resume", sid] if sid else []
    prompt = f"The owner answered your question: {text}\nContinue the task."
    kind = (t.get("inputs") or {}).get("kind", "debug")
    cap = float((t.get("inputs") or {}).get("cap_usd", 5.0))
    if wait:
        return _run(bid, prompt, kind, cap, None, run_task, extra)
    threading.Thread(target=_run, args=(bid, prompt, kind, cap, None, run_task, extra), daemon=True).start()
    return True


def selftest():
    """python -m cami.edith: the whole hand-off with a fake runner (no claude, no money), in a tmp board."""
    import tempfile
    from pathlib import Path

    from . import router
    real = tasks.default
    calls = []

    def fake(prompt, cap_usd, on_progress, kind, registry, extra_args):
        calls.append((prompt, extra_args))
        tid = registry.create(prompt[:40], "claude")
        registry.update(tid, step="Bash systemctl status", tool="Bash", cost=0.05)
        registry.update(tid, step="Read display.py", tool="Read", cost=0.12)
        registry.finish(tid, "done")
        if len(calls) == 1:
            return Reply(say="I found it.", show="x11vnc died at 12:40.\nASK: Restart x11vnc now?", task_id=tid)
        return Reply(say="Fixed, the live view is back.", show="Restarted x11vnc.", task_id=tid)

    with tempfile.TemporaryDirectory() as d:
        tasks.default = tasks.Registry(Path(d))
        try:
            r = router.handle("fix the noVNC connection", edith_run=lambda bid, text, **k: run(bid, text, run_task=fake, **k),
                              decide=lambda *a, **k: type("D", (), {"action": "run"})())
            b = board.mod()
            t = b.get(r.action["board"])
            assert t["owner"] == "edith" and t["status"] == "waiting-you", t
            assert t["step"] == "waiting for your answer" and t["cost_usd"] == 0.12, t
            assert any(e["what"] == "Read display.py" for e in t["events"])
            assert "--session-id" in calls[0][1] and "Edith" in r.say
            r2 = answer(t["id"], "yes, restart it", run_task=fake, wait=True)
            t = b.get(t["id"])
            assert t["status"] == "done" and calls[1][1][:2] == ["--resume", t["inputs"]["session"]], (t, calls[1])
            assert "yes, restart it" in calls[1][0] and r2.action["board"] == t["id"]
            print(b.table(b.tasks()))
            for e in t["events"]:
                print(f"  {e['at'][11:]} {e['who']:8} {e['what']}")
        finally:
            tasks.default = real
    print("cami.edith selftest ok")


if __name__ == "__main__":
    selftest()
