"""Bot-to-bot task board: who (cami, edith, jarvis, karen, scripts) is doing what, and every handoff.

data/board.json holds current tasks; data/board.jsonl is the append-only event log. Writes take an flock
on data/board.lock, so Cami's daemon, the API and the scripts can all write safely.

CLI:
  python3 board.py list                     # short table
  python3 board.py show <id>                # one task with its full event history
  python3 board.py summary                  # one line per bot (what Cami says for "what's everyone doing?")
  python3 board.py add <owner> <title>
"""
import fcntl
import json
import os
import secrets
import sys
import time
from contextlib import contextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("KAREN_DATA") or os.path.join(HERE, "data")
BOARD = os.path.join(DATA, "board.json")
LOG = os.path.join(DATA, "board.jsonl")
LOCK = os.path.join(DATA, "board.lock")
OWNERS = ("cami", "edith", "jarvis", "karen", "scripts")
STATUSES = ("queued", "running", "waiting-you", "done", "failed", "blocked")
ACTIVE = ("queued", "running", "waiting-you")
FIELDS = ("title", "owner", "status", "step", "inputs", "result", "cost_usd")


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


@contextmanager
def _locked():
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    with open(LOCK, "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def _read():
    try:
        with open(BOARD) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"tasks": {}}


def _write(b):
    tmp = BOARD + ".tmp"
    with open(tmp, "w") as f:
        json.dump(b, f, indent=1)
    os.replace(tmp, BOARD)


def _log(rec):
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")


def create(title, owner, inputs=None, status="queued", who="cami", what=None):
    if owner not in OWNERS or status not in STATUSES:
        raise ValueError(f"bad owner/status: {owner}/{status}")
    t = {"id": "b" + secrets.token_hex(3), "title": str(title)[:200], "owner": owner, "status": status,
         "step": "", "inputs": inputs or {}, "result": None, "cost_usd": 0.0, "created": now(), "updated": now(),
         "events": []}
    ev = {"at": now(), "who": who, "what": what or f"handed to {owner}: {t['title'][:120]}"}
    t["events"].append(ev)
    with _locked():
        b = _read()
        b["tasks"][t["id"]] = t
        _write(b)
        _log({"task": t["id"], **ev})
    return t


def update(tid, who, what=None, **fields):
    """Change fields and/or add one event. Unknown task -> None (a late callback must never crash a bot)."""
    bad = set(fields) - set(FIELDS)
    if bad or fields.get("status", "queued") not in STATUSES or fields.get("owner", "cami") not in OWNERS:
        raise ValueError(f"bad update: {sorted(bad) or fields}")
    with _locked():
        b = _read()
        t = b["tasks"].get(tid)
        if not t:
            return None
        t.update(fields)
        t["updated"] = now()
        if what:
            ev = {"at": now(), "who": who, "what": str(what)[:500]}
            t["events"].append(ev)
            t["events"] = t["events"][-200:]
            _log({"task": tid, **ev})
        _write(b)
        return t


def event(tid, who, what):
    """Log an event; tid None/unknown still lands in board.jsonl so no decision is lost."""
    if tid and update(tid, who, what):
        return
    with _locked():
        _log({"task": tid or "-", "at": now(), "who": who, "what": str(what)[:500]})


def get(tid):
    return _read()["tasks"].get(tid)


def tasks(limit=50):
    ts = sorted(_read()["tasks"].values(), key=lambda t: t["updated"], reverse=True)
    return ts[:limit]


def summary():
    """One line per bot: its newest active task, else its newest one. Plain code, no AI."""
    ts = tasks(500)
    lines = []
    for o in ("edith", "jarvis", "karen", "scripts", "cami"):
        mine = [t for t in ts if t["owner"] == o]
        t = next((t for t in mine if t["status"] in ACTIVE), mine[0] if mine else None)
        if t:
            step = f", {t['step']}" if t.get("step") else ""
            lines.append(f"{o.capitalize()}: {t['title'][:70]} ({t['status']}{step})")
        elif o != "cami":
            lines.append(f"{o.capitalize()}: idle")
    return lines


def table(ts=None):
    ts = tasks(20) if ts is None else ts
    rows = [f"{'id':8} {'owner':7} {'status':11} {'step':22} {'cost':>6} {'updated':19} title"]
    for t in ts:
        rows.append(f"{t['id']:8} {t['owner']:7} {t['status']:11} {str(t.get('step', ''))[:22]:22} "
                    f"{t.get('cost_usd', 0):6.2f} {t['updated']:19} {t['title'][:50]}")
    return "\n".join(rows)


def main(a):
    c = a[0] if a else "list"
    if c == "list":
        print(table())
    elif c == "show" and len(a) > 1:
        t = get(a[1])
        print(json.dumps(t, indent=1) if t else "no such task")
    elif c == "summary":
        print("\n".join(summary()))
    elif c == "add" and len(a) > 2:
        print(create(" ".join(a[2:]), a[1], who="owner")["id"])
    else:
        print(__doc__)


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    main(sys.argv[1:])
