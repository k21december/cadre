#!/usr/bin/env python3
"""What every agent is doing right now, what waits on the owner, task states and box health. No AI.
  now.py put <agent> "<step>" [--state running|waiting|idle|paused|stopped] [--next ISO] [--link URL]
  now.py task <id> <running|paused|done|stopped> "<next step>" [--name "Name"]
  now.py show
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("KAREN_DATA") or os.path.join(HERE, "data")
CACHE = os.path.expanduser("~/.cache/cadre")           # written by edith/box-alive.sh
SERVICES = os.environ.get("CADRE_SERVICES", "cami.api:cami.daemon:council.py listen").split(":")
AGENTS = {"edith": "Edith", "karen": "Karen", "cami": "Cami", "jarvis": "Jarvis"}
STATES = ("running", "waiting", "idle", "paused", "stopped")
TASK_STATES = ("running", "paused", "done", "stopped")
STALE = timedelta(minutes=10)


def iso(t=None):
    return (t or datetime.now()).astimezone().isoformat(timespec="seconds")


def every(minutes):
    """The next run of a */minutes cron line, for next_at."""
    s = minutes * 60
    return iso(datetime.fromtimestamp((int(time.time()) // s + 1) * s))


def when(s):
    try:
        return datetime.fromisoformat(s).astimezone()
    except (TypeError, ValueError):
        return None


def load(p, d):
    try:
        with open(p) as f:
            v = json.load(f)
        return v if isinstance(v, type(d)) else d
    except (OSError, ValueError):
        return d


def save(p, v):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(v, f, indent=1)
    os.replace(tmp, p)


def put(agent, step, state="running", next_at=None, link=""):
    """Never raises: a status write must not break a job."""
    try:
        if agent not in AGENTS:
            return
        save(os.path.join(DATA, "now", "agents", agent + ".json"),
             {"id": agent, "name": AGENTS[agent], "step": " ".join(str(step).split())[:200],
              "state": state if state in STATES else "running", "at": iso(), "next_at": next_at, "link": str(link or "")})
    except Exception:
        pass


def task(id, state, next_step, name=None):
    p = os.path.join(DATA, "now", "tasks.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = load(p, {})
        d[id] = {"id": id, "name": name or (d.get(id) or {}).get("name") or id, "at": iso(),
                 "state": state if state in TASK_STATES else "running", "next": " ".join(str(next_step).split())[:300]}
        save(p, d)


def is_stale(a, now):
    """A job that stopped reporting, or an idle one whose next run is overdue."""
    if a["state"] in ("running", "waiting"):
        at = when(a["at"])
        return bool(at) and now - at > STALE
    due = when(a["next_at"]) if a["state"] == "idle" else None
    return bool(due) and now - due > STALE


def agents():
    now, out = datetime.now().astimezone(), []
    for id, name in AGENTS.items():
        a = {"id": id, "name": name, "step": "No status yet", "state": "stopped", "at": None, "next_at": None, "link": "",
             **load(os.path.join(DATA, "now", "agents", id + ".json"), {})}
        out.append({**a, "stale": is_stale(a, now)})
    return out


def needs():
    """Karen's open questions, then the items ready for an approval tap."""
    out = [{"id": n["qid"], "kind": "question", "what": n["question"][:300], "link": "", "since": n.get("created", "")}
           for n in load(os.path.join(DATA, "needs.json"), []) if not n.get("answered")]
    return out + [{"id": r["id"], "kind": "approval", "what": f"Ready to approve: {r['label']}", "link": "",
                   "since": r.get("queued", "")} for r in load(os.path.join(DATA, "ready.json"), [])]


def running(pattern):
    return subprocess.run(["pgrep", "-f", "--", re.escape(pattern)], capture_output=True).returncode == 0


def heartbeat():
    """The last line of the once-a-minute heartbeat log: the box pauses when nothing runs."""
    try:
        with open(os.path.join(CACHE, "box-alive.log"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400))
            return datetime.fromtimestamp(int(f.read().split(b"\n")[-2].split()[0])).astimezone()
    except (OSError, ValueError, IndexError):
        return None


def snapshot():
    hb = heartbeat()
    on = bool(hb) and time.time() - hb.timestamp() < 120
    return {"generated_at": iso(), "agents": agents(), "needs": needs(),
            "tasks": list(load(os.path.join(DATA, "now", "tasks.json"), {}).values()),
            "box": {"state": "awake" if on else "paused", "services_up": sum(map(running, SERVICES)),
                    "services_total": len(SERVICES), "heartbeat": iso(hb) if hb else None,
                    "keep_awake": {"on": on, "note": "" if on else "No heartbeat. Is edith/box-alive.sh in cron?"}}}


if __name__ == "__main__":
    a = sys.argv[1:]
    opt = lambda k, d="": a[a.index(k) + 1] if k in a[:-1] else d
    if a[:1] == ["put"] and len(a) > 2:
        put(a[1], a[2], opt("--state", "running"), opt("--next") or None, opt("--link"))
    elif a[:1] == ["task"] and len(a) > 3:
        task(a[1], a[2], a[3], opt("--name") or None)
    elif a == ["show"]:
        print(json.dumps(snapshot(), indent=1))
    else:
        print(__doc__)
