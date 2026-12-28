"""File-backed task registry: tasks.json holds current state, tasks.jsonl is an append-only event log.

Every mutation takes an exclusive flock on tasks.lock, reads tasks.json, changes it,
and writes it back atomically (tmp file + os.replace), so two processes never clobber each other.
"""
import fcntl
import json
import os
import signal
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import cami

LOG_LINES = 20
WAITING = "waiting for you"
ACTIVE = ("running", WAITING)


def _short(goal: str, words: int = 8) -> str:
    parts = goal.split()
    return " ".join(parts[:words]) if len(parts) > words else goal.strip()


class Registry:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.state = self.root / "tasks.json"
        self.events = self.root / "tasks.jsonl"
        self.lock = self.root / "tasks.lock"

    @contextmanager
    def _locked(self):
        """Yield the task dict under an exclusive lock; whatever it holds on exit gets saved."""
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.lock, "w") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            tasks = json.loads(self.state.read_text()) if self.state.exists() else {}
            yield tasks
            tmp = self.state.with_suffix(".tmp")
            tmp.write_text(json.dumps(tasks, indent=1))
            os.replace(tmp, self.state)

    def _event(self, kind: str, task: dict):
        # Called while holding the lock, so lines never interleave.
        with open(self.events, "a") as f:
            f.write(json.dumps({"ts": time.time(), "event": kind, "id": task["id"], "task": task}) + "\n")

    def _read(self) -> dict:
        with self._locked() as tasks:
            return dict(tasks)

    def create(self, goal: str, tool: str, pid: int | None = None) -> str:
        now = time.time()
        task = {"id": uuid.uuid4().hex[:8], "goal": goal, "step": "starting", "tool": tool,
                "cost": 0.0, "log": [], "status": "running", "pid": pid,
                "pgid": os.getpgid(pid) if pid else None, "created": now, "updated": now}
        with self._locked() as tasks:
            tasks[task["id"]] = task
            self._event("create", task)
        return task["id"]

    def update(self, id: str, step=None, tool=None, cost=None, log_line=None) -> dict:
        with self._locked() as tasks:
            t = tasks[id]
            if step is not None:
                t["step"] = step
            if tool is not None:
                t["tool"] = tool
            if cost is not None:
                t["cost"] = round(float(cost), 4)
            if log_line is not None:
                t["log"] = (t["log"] + [log_line])[-LOG_LINES:]
            t["updated"] = time.time()
            self._event("update", t)
            return t

    def finish(self, id: str, status: str = "done") -> dict:
        assert status in ("done", "failed", "stopped"), status
        with self._locked() as tasks:
            t = tasks[id]
            t["status"], t["updated"] = status, time.time()
            self._event(status, t)
            return t

    # -- phase 3: browser ownership, takeover mode, approvals ------------------
    # Fields live on the task itself so the Tasks panel sees them with no extra file:
    #   browser_owner (bool), mode ("cami"|"human"), human_since (ts),
    #   needs_approval (bool), approval ("pending"|"approved"|"denied"|None), approval_what (str).

    def set(self, id: str, **fields) -> dict:
        with self._locked() as tasks:
            t = tasks[id]
            t.update(fields)
            t["updated"] = time.time()
            self._event("set", t)
            return t

    def claim_browser(self, id: str) -> bool:
        """Only one live task owns the browser. Returns False if another one already does."""
        with self._locked() as tasks:
            other = [t for t in tasks.values() if t.get("browser_owner") and t["id"] != id
                     and t["status"] in ACTIVE]
            if other:
                return False
            tasks[id].update(browser_owner=True, mode=tasks[id].get("mode") or "cami")
            self._event("claim_browser", tasks[id])
            return True

    def browser_owner(self) -> dict | None:
        return next((t for t in self._read().values() if t.get("browser_owner") and t["status"] in ACTIVE), None)

    def takeover(self, id: str) -> dict:
        return self.set(id, mode="human", human_since=time.time())

    def handback(self, id: str) -> dict:
        return self.set(id, mode="cami", human_since=None,
                        **({"status": "running"} if self.get(id)["status"] == WAITING else {}))

    def ask_approval(self, id: str, what: str) -> dict:
        return self.set(id, needs_approval=True, approval="pending", approval_what=what)

    def approve(self, id: str) -> dict:
        return self.set(id, approval="approved")

    def deny(self, id: str) -> dict:
        return self.set(id, approval="denied")

    def wait_for_you(self, id: str) -> dict:
        """Paused, not failed: the owner took over and never handed back."""
        return self.set(id, status=WAITING)

    def stop(self, id: str) -> dict:
        t = self.get(id)
        if t and t.get("pgid") and t["status"] in ACTIVE:
            try:
                os.killpg(t["pgid"], signal.SIGTERM)
            except ProcessLookupError:
                pass  # already gone
        return self.finish(id, "stopped")

    def get(self, id: str) -> dict | None:
        return self._read().get(id)

    def list_running(self) -> list[dict]:
        return sorted((t for t in self._read().values() if t["status"] == "running"),
                      key=lambda t: t["created"])

    def history(self, n: int = 10) -> list[dict]:
        done = [t for t in self._read().values() if t["status"] != "running"]
        return sorted(done, key=lambda t: t["updated"], reverse=True)[:n]

    def summary_say(self) -> str:
        running = self.list_running()
        if not running:
            return "I'm not working on anything right now."
        if len(running) == 1:
            t = running[0]
            step = f", currently {_short(t['step'])}" if t.get("step") else ""
            return f"I'm working on {_short(t['goal'])}{step}, about ${t['cost']:.2f} so far."
        goals = [_short(t["goal"]) for t in running[:2]]
        return f"I'm working on {len(running)} things right now, including {goals[0]} and {goals[1]}."


default = Registry(cami.RUNTIME)
