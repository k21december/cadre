"""Fast-path tools: plain code wrapping Karen's CLI and the project folders. No AI here.
Every function takes runner= so tests can inject a Recorder and nothing real runs."""
import difflib
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from cami import KAREN, PROJECTS
from cami.reply import Reply

COUNCIL = [sys.executable, str(KAREN / "council.py")]
_ID = re.compile(r"^[\w.:-]+$")  # item ids like pr-42 or build.site


class Runner:
    def __call__(self, argv: list[str], timeout=60) -> tuple[int, str]:
        try:
            p = subprocess.run(argv, cwd=KAREN, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, f"timed out after {timeout}s"
        return p.returncode, (p.stdout + p.stderr).strip()


class Recorder(Runner):
    def __init__(self, out=(0, "ok")):
        self.calls, self.out = [], out

    def __call__(self, argv, timeout=60):
        self.calls.append(list(argv))
        return self.out


RUN = Runner()


def _done(rc, out, ok_say):
    if rc != 0:
        return Reply(say="That didn't go through. The details are on screen.", show=out)
    return Reply(say=ok_say, show=out)


def status(runner=RUN) -> Reply:
    rc, out = runner(COUNCIL + ["status"])
    ready = re.search(r"Ready to approve \((\d+)\)", out)
    needs = re.search(r"Needs you \((\d+)\)", out)
    say = "Here's where everything stands."
    if ready and needs:
        say = f"{ready[1]} ready for your approval and {needs[1]} waiting on you. The rest is on screen."
    return _done(rc, out, say)


def thread(item_id: str, runner=RUN) -> Reply:
    if not _ID.match(item_id):
        return Reply(say="I couldn't read that item name. Could you say it again?")
    rc, out = runner(COUNCIL + ["thread", item_id])
    return _done(rc, out, "Here's the full history for that one.")


# --- project status (files only, no subprocess) ---
ALIASES = {"rover": "autonomous-rover", "filing": "filing-intel", "filings": "filing-intel"}  # spoken name -> folder
FILLER = {"my", "the", "project", "build", "v1", "v2", "v3", "on", "with", "of"}


def match_project(name: str, projects_dir=PROJECTS) -> Path | None:
    root = Path(projects_dir)
    dirs = {d.name: d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")} if root.is_dir() else {}
    key = " ".join(w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in FILLER)
    if not key:
        return None
    slug = key.replace(" ", "-")
    if slug in dirs:
        return dirs[slug]
    if ALIASES.get(key) in dirs:
        return dirs[ALIASES[key]]
    hits = [d for d in dirs if slug in d]
    if len(hits) == 1:
        return dirs[hits[0]]
    close = difflib.get_close_matches(slug, list(dirs), n=1, cutoff=0.6)
    return dirs[close[0]] if close else None


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def _day(stamp: str) -> str:
    try:
        return datetime.strptime(stamp[:10], "%Y-%m-%d").strftime("%b %-d")
    except (TypeError, ValueError):
        return ""


def project_status(name: str, projects_dir=PROJECTS) -> Reply:
    d = match_project(name, projects_dir)
    if d is None:
        return Reply(say=f"I couldn't find a project called {name}. Can you tell me which one you mean?")
    pipe = _read_json(d / ".build" / "pipeline.json")
    live = _read_json(d / ".build" / "status.json")
    phases = pipe.get("phases")
    state, updated = pipe.get("state", "unknown"), pipe.get("updated", "")
    label = d.name.replace("-", " ").capitalize()
    say = f"{label} is {state}"
    if pipe.get("phase") and isinstance(phases, list):
        say += f", phase {pipe['phase']} of {len(phases)}"
    if isinstance(pipe.get("cost"), (int, float)):
        say += f", about ${round(pipe['cost'])} spent so far"
    say += "."
    # status.json holds the newest one-off task run on the project (e.g. rover v2 work after the pipeline finished)
    live_at = live.get("finished") or live.get("started") or ""
    if live.get("state") and live_at > updated:
        say += f" The latest task on it is {live['state']}, from {_day(live_at)}."
    elif _day(updated):
        say += f" Last update was {_day(updated)}."
    log = d / "BUILDLOG.md"
    tail = [l for l in log.read_text(errors="replace").splitlines() if l.strip()][-5:] if log.exists() else []
    readme = d / "README.md"
    rline = next((l for l in readme.read_text(errors="replace").splitlines() if re.search("status", l, re.I)),
                 "") if readme.exists() else ""
    show = "\n".join(filter(None, [
        f"{d.name}: {state}, updated {updated}",
        f"Latest task ({live.get('state')}): {live.get('task', '')[:300]}" if live else "",
        f"README: {rline.strip()}" if rline else "",
        "BUILDLOG tail:\n" + "\n".join(tail) if tail else ""]))
    return Reply(say=say, show=show)


def task_status(runner=RUN) -> Reply:
    """One line per task from karen/now.py; Karen's own status if that has no tasks."""
    rc, out = runner([sys.executable, str(KAREN / "now.py"), "show"])
    try:
        rows = [f"{t.get('name') or t['id']}: {t['state']} - {t.get('next') or 'nothing next'}"
                for t in json.loads(out)["tasks"]] if rc == 0 else []
    except (ValueError, KeyError, TypeError):
        rows = []
    if not rows:
        return status(runner=runner)
    running = sum(": running - " in r for r in rows)
    return Reply(say=f"{running} of {len(rows)} things are running. The list is on screen.", show="\n".join(rows))


def karen_ask(text: str, runner=RUN) -> Reply:
    """A plain question for Karen (council.py ask): say = first 1-2 sentences, show = the full answer."""
    rc, out = runner(COUNCIL + ["ask", text], timeout=120)
    if rc != 0 or not out.strip():
        return Reply(say="Karen couldn't answer that right now. The details are on screen.", show=out)
    sents = [x for x in re.split(r"(?<=[.!?])\s+", " ".join(out.split())) if x]
    return Reply(say=" ".join(sents[:2]), show=out.strip())


def approve(what: str) -> Reply:
    # Cami never taps approve itself; approving is always the owner's tap.
    return Reply(say="Want me to queue that for your approval tap?", show=what, needs_approval=True)
