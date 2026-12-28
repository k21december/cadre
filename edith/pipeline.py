#!/usr/bin/env python3
"""Goal -> architecture -> engine choice -> build, end to end, supervised in the background.

  create <name> "<goal>"    Claude (architect) plans the system, scores every available engine with the
                            same rubric, picks one per phase, writes each phase's prompt, then the
                            phases run one after another in the background.
  projects                  one line per project: phase, engine, state, cost so far
  pstatus <name>            details for one project (plan summary, phases, last result)
  pgo <name> [budget]       resume after a Lovable hand-off or a parked failure (rare: network errors, usage
                            limits, hangs and dead workers now recover on their own);
                            a number raises this project's Claude budget to that many dollars
  pstop <name>              stop the background worker now (work so far stays); resume with pgo

Spend: every Claude run gets --max-budget-usd = min(phase_budget_usd, money left in the project),
so one phase can't blow through the project budget. A phase that hits its cap pauses; pgo continues it.

Engines: claude (Claude Code), free (any CLI you set as "free_engine_cmd", e.g. OpenCode on a free model),
codex (Codex CLI, if installed and signed in), lovable (Lovable: link to you, or via Claude's
Lovable connector if config "lovable_via_claude": true).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKSPACE = os.environ.get("CADRE_WORKSPACE", ROOT)
PROJECTS = os.environ.get("CADRE_PROJECTS", os.path.join(WORKSPACE, "projects"))
CONFIG = os.environ.get("CADRE_CONFIG", os.path.join(WORKSPACE, "config.json"))


def load_config():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

ARCHITECT = """You are the architect for this project. Goal:
{goal}

Plan an end-to-end architecture, then split the build into 2-6 phases that each end in something
that runs and is tested. For EVERY phase, choose the engine with this rubric, scoring each AVAILABLE
engine 1-5 on: (a) capability fit for that phase, (b) cost to the owner, (c) can run unattended on
this Linux machine, (d) output can be tested here. Total = 2a + b + c + d. Pick the highest total;
break ties by lower cost. Be neutral: you are one of the candidates and get no preference.
One rule overrides the score: routine coding (well-specified, single-component) goes to "free" when it is available.

Available engines and facts (use only these):
{engines}

Tools on this machine that any engine can use (via shell), and that Claude Code can also use via MCP:
{tools}

Lessons from earlier builds (follow them; they were paid for):
{lessons}

Cost history of earlier phases (project | phase | engine | outcome | $):
{history}

Every engine has free rein on HOW to build: it may install any tools, compilers, libraries or system
packages it needs (apt, pip, npm, jars or tarballs in ~/tools), search the web and read docs. If a
phase needs a tool (an autorouter, a simulator, a cross-compiler), the phase prompt should say to
install it first rather than work around its absence.

Hard rules: Lovable only for web front ends (React/Tailwind apps). Keep the stack something the owner can explain.

Write two files in the current folder:
1. PLAN.md: architecture (components, data flow), the rubric table per phase with scores, the choice
   and a one-line reason, and risks.
2. plan.json exactly like:
{{"summary": "<2 sentences>", "phases": [{{"title": "...", "engine": "claude|free|codex|lovable",
  "prompt": "<complete self-contained prompt for that engine, including what to build, where,
  tests to write, and the line: Finish with DONE:, RUN:, NEXT:>", "done_when": "<testable check>",
  "check": "<one shell command run from the project folder that exits 0 only when done_when is met,
  e.g. bash scripts/check.sh or ctest --test-dir build; empty string only for Lovable phases>"}}]}}
The pipeline runs each phase's check after the engine finishes. A phase is done only if it passes.
Do not write any application code yourself. Finish with: PLANNED: <one line>."""

ENGINE_FACTS = {
    "claude": "claude: Claude Code. Strongest for complex, "
              "multi-file, systems/C++/CUDA/algorithm work. Costs plan credit.",
    "free": "free: a CLI on a free hosted coding model. $0 but rate-limited; "
            " good for well-specified, routine, single-component work; weaker on long reasoning.",
    "codex": "codex: OpenAI Codex CLI. Strong general coder; cost depends on the owner's OpenAI plan.",
    "lovable": "lovable: Lovable app builder, paid in credits. Best for web UIs and dashboards "
               "(React, Tailwind, Supabase). Not for back-end services, scripts or embedded code.",
}


RULES = """You have free rein on how to build this. Install whatever you need: compilers, libraries,
system packages (apt/sudo if available), pip/npm packages, jars or tarballs in ~/tools. Search the web
and read docs. Restructure the project if that is the better design. Don't stop because a tool is
missing: install it, or find the next-best tool and say which in the README.
Hard limits, no exceptions: never flash or upload firmware to any device; never order, buy or quote
anything (boards, parts, services); never commit API keys, tokens or .env files; never touch
files outside this project and ~/tools; never send emails or publish anything.
Build in small working steps, run the code and tests, commit after each step, and keep README.md
current with design decisions and why. If something can't be finished, say exactly what's left."""

LESSON_SEED = """# Build lessons (read by every new project's architect)

- PCB routing: install Freerouting (needs Java) and autoroute (export Specctra DSN via pcbnew Python, route headless, import SES). Don't hand-route with an LLM; it is slow, costly and rarely finishes.
- Set net classes (power track widths, clearances) before autorouting, then fix leftover DRC (e.g. starved thermals with a via fan-out).
- Hardware phases: done means ERC 0, DRC 0 errors and 0 unconnected, Gerbers + drill exported. A human reviews before anything is ordered.
- Give every phase a real check command (e.g. bash scripts/check.sh). An engine saying DONE is not proof.
- Keep one portable entry point (like flightStep) shared by firmware and simulator so the sim tests the real code.
"""


def lessons_path(cfg):
    return os.path.join(PROJECTS, "LESSONS.md")


def stats_path(cfg):
    return os.path.join(PROJECTS, ".stats.csv")


def read_lessons(cfg):
    p = lessons_path(cfg)
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(LESSON_SEED)
    lines = [l for l in open(p).read().splitlines() if l.startswith("- ")]
    return "\n".join(lines[-60:]) or "None yet."


def add_lessons(cfg, name, text):
    new = [l.strip() for l in text.splitlines() if l.strip().startswith("- ")][:3]
    if not new:
        return 0
    read_lessons(cfg)
    with open(lessons_path(cfg), "a") as f:
        f.write(f"\n<!-- {name} {time.strftime('%Y-%m-%d')} -->\n" + "\n".join(l[:300] for l in new) + "\n")
    return len(new)


def log_stat(cfg, name, ph, outcome, cost):
    p = stats_path(cfg)
    new = not os.path.exists(p)
    with open(p, "a") as f:
        if new:
            f.write("date,project,phase,engine,outcome,cost,attempts\n")
        title = ph["title"].replace(",", " ")[:60]
        f.write(f"{time.strftime('%Y-%m-%d')},{name},{title},{ph['engine']},{outcome},{cost or 0:.2f},{ph.get('attempts', 0)}\n")


def history(cfg):
    p = stats_path(cfg)
    if not os.path.exists(p):
        return "None yet."
    rows = open(p).read().splitlines()[1:]
    return "\n".join(" | ".join(r.split(",")[1:6]) for r in rows[-30:]) or "None yet."


def run_check(cmd, root):
    """Returns (passed, tail_of_output). No AI involved."""
    if not cmd or not cmd.strip():
        return True, ""
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=1800, cwd=root)
    except subprocess.TimeoutExpired:
        return False, "check timed out after 30 minutes"
    out = (r.stdout + "\n" + r.stderr).strip()
    return r.returncode == 0, out[-1500:]


def retro(cfg, root, name, st):
    """One cheap Claude pass that turns this project's log into reusable lessons."""
    if not claude_bin():
        return
    res, cost, ok = run_engine("claude", "Read BUILDLOG.md, README.md and .build/pipeline.json for this project. "
                               "Write at most 3 lessons that would make FUTURE builds of any project cheaper, faster or "
                               "more correct (tools to install first, approaches that failed, checks that caught bugs). "
                               "Reusable lessons only, nothing project-specific. Output only lines starting with '- '. "
                               "Don't edit any files.", root, cfg, turns="8", cap=0.75, free_rein=False,
                               purpose="lessons retro")
    st["cost"] += cost or 0.0
    n = add_lessons(cfg, name, res if ok else "")
    if n:
        notify(f"{name}: added {n} lesson(s) to LESSONS.md for future builds.", name)


def proj_root(cfg, name):
    return os.path.join(PROJECTS, name)


def st_path(root):
    return os.path.join(root, ".build", "pipeline.json")


def load_st(root):
    p = st_path(root)
    st = json.load(open(p)) if os.path.exists(p) else None
    # One-time spend backfill (.build/cost_backfill.json {"usd": x, "note": ...}). Applied on every load until a
    # save persists the "cost_backfill" marker, so a worker running older code that rewrites the file can't lose it,
    # and the marker stops it being counted twice.
    bf = os.path.join(root, ".build", "cost_backfill.json")
    if st is not None and "cost_backfill" not in st and os.path.exists(bf):
        try:
            usd = float(json.load(open(bf))["usd"])
            st["cost"] = st.get("cost", 0.0) + usd
            st["cost_backfill"] = usd
        except (ValueError, KeyError, OSError):
            pass
    return st


def save_st(root, st):
    p = st_path(root)
    if (st.get("budget") is None) and os.path.exists(p):
        try:
            disk = json.load(open(p))
            if disk.get("budget") is not None:
                st["budget"] = float(disk["budget"])
        except Exception:
            pass
    st["updated"] = time.strftime("%Y-%m-%d %H:%M")
    json.dump(st, open(p + ".tmp", "w"), indent=1)
    os.replace(p + ".tmp", p)


def claude_bin():
    b = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    return b if os.path.exists(b) else None


def available(cfg):
    av = []
    if claude_bin():
        av.append("claude")
    t = cfg.get("free_engine_cmd") or []
    if t and shutil.which(t[0]):
        av.append("free")
    t = cfg.get("codex_cmd") or []
    if t and shutil.which(t[0]):
        av.append("codex")
    av.append("lovable")
    return av


def tool_facts(cfg):
    lines = []
    if shutil.which("kicad-cli"):
        lines.append("kicad-cli: ERC, DRC, netlist, BOM, Gerber/drill, PDF/SVG/3D exports for KiCad projects. "
                     "Hardware phases should end with clean ERC/DRC reports and exports; a human signs off before ordering boards.")
    if cfg.get("claude_extra_tools"):
        lines.append("Claude Code MCP tools: " + ", ".join(cfg["claude_extra_tools"]) +
                     " (KiCad schematic/PCB read and edit, ERC/DRC). Prefer the claude engine for schematic/PCB edits.")
    for t, d in (("pio", "PlatformIO: build embedded firmware for MCU boards (no flashing here)."),
                 ("arm-none-eabi-gcc", "ARM GCC cross-compiler for MCU firmware."),
                 ("nvcc", "CUDA compiler (still no GPU to run on).")):
        if shutil.which(t):
            lines.append(f"{t}: {d}")
    return "\n".join(lines) or "No special tools installed."


def notify(msg, name, event=False):
    """Phone push through ntfy, and always a line in the projects folder's notifications.log."""
    try:
        with open(os.path.join(PROJECTS, "notifications.log"), "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M')} {msg}\n")
        topic = load_config().get("ntfy_topic")
        if topic and (event or load_config().get("notify_all")):
            base = os.environ.get("CADRE_NTFY_BASE", "https://ntfy.sh").rstrip("/")
            urllib.request.urlopen(urllib.request.Request(f"{base}/{topic}", data=msg.encode()[:3500],
                                                          headers={"Title": f"Project: {name}"}), timeout=15).close()
    except OSError:
        pass


def log_run(project, purpose, engine, data=None, cost=None, ok=True, seconds=None):
    """One line per engine run in the projects folder's .usage.jsonl: what ran, for what, and what it cost."""
    u = (data or {}).get("usage") or {}
    with open(os.path.join(PROJECTS, ".usage.jsonl"), "a") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M"), "project": project, "purpose": purpose[:120],
                            "engine": engine, "ok": bool(ok), "cost_usd": round(float(cost or 0), 4),
                            "input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0),
                            "seconds": round(seconds or ((data or {}).get("duration_ms") or 0) / 1000)}) + "\n")


def run_engine(engine, prompt, root, cfg, turns="60", env_extra=None, extra_args=None, cap=None, free_rein=True,
               purpose="phase"):
    """Run one engine once in the project folder. Returns (result_text, cost_usd_or_None, ok).
    cap: hard dollar ceiling for this Claude run (Claude Code stops itself when it reaches it)."""
    if engine == "claude":
        base = ["Read", "Edit", "Write", "Bash", "Grep", "Glob"]
        if free_rein:
            base += ["WebSearch", "WebFetch", "Task", "Agent", "Skill", "TodoWrite", "NotebookEdit"]
        tools = ",".join(base + cfg.get("claude_extra_tools", []))
        # stream-json so the hang check can watch this run's own output (see _exec)
        cmd = [claude_bin(), "-p", prompt, "--output-format", "stream-json", "--verbose", "--max-turns", turns,
               "--append-system-prompt", RULES, "--allowedTools", tools]
        if free_rein and not extra_args:
            cmd += ["--permission-mode", cfg.get("claude_permission_mode", "acceptEdits"),
                    "--permission-prompts", "none", "--add-dir", os.path.expanduser("~")]
        cmd += extra_args or []
        if cap is not None:
            cmd += ["--max-budget-usd", f"{max(cap, 0.05):.2f}"]
    elif engine in ("free", "codex"):
        tmpl = cfg["free_engine_cmd"] if engine == "free" else cfg["codex_cmd"]
        cmd = [x.replace("{task}", RULES + "\n\n" + prompt) for x in tmpl]
    else:
        raise ValueError(engine)
    proj, t0 = os.path.basename(os.path.abspath(root)), time.time()
    env = dict(os.environ, **(env_extra or {}))
    if engine == "claude":
        env.setdefault("API_TIMEOUT_MS", "600000")   # 10 min per API request; Claude Code kills + retries it itself
        env.update({k: env.get(k, v) for k, v in CLAUDE_WATCHDOG_ENV.items()})
        env.update(BASH_CAP_ENV)     # forced, not setdefault: nothing inherited may raise the 15-min cap
    r = _exec(cmd, root, env, cfg)
    if engine == "claude" and "bypassPermissions" in cmd and r.returncode != 0 and _result_json(r.stdout) is None \
            and re.search(r"bypass|permission", r.stderr or "", re.I):
        # The org disabled bypass mode: fall back to accept-edits plus the broad tool allowlist.
        i = cmd.index("bypassPermissions")
        cmd[i] = "acceptEdits"
        r = _exec(cmd, root, env, cfg)
    if r.killed:
        cost = _killed_cost(r.stdout, root, t0) if engine == "claude" else None
        log_run(proj, purpose, engine, None, cost, False, time.time() - t0)
        return f"[{r.killed}] " + (r.stderr or r.stdout or "")[-500:], cost, False
    if engine == "claude":
        try:
            d = _result_json(r.stdout)
            res, bad = d.get("result") or "", d.get("is_error", False) or d.get("subtype", "success") != "success"
            if bad:
                res = f"[stopped: {d.get('subtype', 'error')}] " + res
            log_run(proj, purpose, "claude", d, d.get("total_cost_usd"), not bad)
            return res, d.get("total_cost_usd"), not bad
        except Exception:
            pass
    out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()[-3000:]
    log_run(proj, purpose, engine, None, 0.0 if engine == "free" else None, r.returncode == 0,
            time.time() - t0)
    return out, (0.0 if engine == "free" else None), r.returncode == 0


# Claude Code aborts + retries a stalled API stream itself (300000 ms is the minimum it honours).
CLAUDE_WATCHDOG_ENV = {"CLAUDE_ENABLE_STREAM_WATCHDOG": "1", "CLAUDE_ENABLE_BYTE_WATCHDOG": "1",
                       "CLAUDE_STREAM_IDLE_TIMEOUT_MS": "300000"}
# Any single Bash tool call Claude makes is capped at 15 minutes.
BASH_CAP_ENV = {"BASH_DEFAULT_TIMEOUT_MS": "900000", "BASH_MAX_TIMEOUT_MS": "900000"}


def _killed_cost(stdout, root, t0):
    """Spend of a killed Claude run: its result line if it got that far, else the last cost-state total in the
    newest session jsonl for this project written during the run. None if neither exists."""
    d = _result_json(stdout)
    if d and d.get("total_cost_usd") is not None:
        return d["total_cost_usd"]
    sess = os.path.join(os.path.expanduser("~/.claude/projects"), re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(root)))
    try:
        files = [os.path.join(sess, f) for f in os.listdir(sess) if f.endswith(".jsonl")]
        f = max((x for x in files if os.path.getmtime(x) >= t0), key=os.path.getmtime)
    except (OSError, ValueError):
        return None
    cost = None
    for line in open(f, errors="replace"):
        if '"cost-state"' in line:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "cost-state" and d.get("totalCostUSD") is not None:
                cost = d["totalCostUSD"]
    return cost


def _write_activity(root, data):
    """.build/engine_activity.json: this Claude run's own output size + when it last grew (for the status view and for you)."""
    f = os.path.join(root, ".build", "engine_activity.json")
    try:
        if data is None:
            os.remove(f)
        else:
            json.dump(data, open(f + ".tmp", "w"))
            os.replace(f + ".tmp", f)
    except OSError:
        pass


def _result_json(stdout):
    """The final {"type":"result",...} event of a stream-json run (same fields as --output-format json)."""
    for line in reversed((stdout or "").splitlines()):
        if line.startswith("{"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "result":
                return d
    return None


class Ran:
    def __init__(self, returncode, stdout, stderr, killed=""):
        self.returncode, self.stdout, self.stderr, self.killed = returncode, stdout, stderr, killed


def _newest_mtime(paths, skip_build=False):
    newest = 0.0
    skip = {".git", "node_modules", "__pycache__", ".venv"} | ({".build"} if skip_build else set())
    for top in paths:
        if not os.path.isdir(top):
            continue
        for dp, dn, fn in os.walk(top):
            dn[:] = [d for d in dn if d not in skip]
            for f in fn:
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(dp, f)))
                except OSError:
                    pass
    return newest


def _exec(cmd, root, env, cfg):
    """Run an engine; kill it if it runs past the hard limit OR goes quiet for too long. For Claude, "quiet" means
    its own stream-json output stopped growing. File times are not enough: background servers and logs keep them
    fresh while the session itself is silent."""
    import tempfile, signal
    hard = float(cfg.get("phase_timeout_minutes", 180)) * 60
    idle = float(cfg.get("idle_kill_minutes", 40)) * 60
    sess = os.path.join(os.path.expanduser("~/.claude/projects"), re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(root)))
    out, err = tempfile.TemporaryFile("w+"), tempfile.TemporaryFile("w+")
    p = subprocess.Popen(cmd, cwd=root, env=env, stdout=out, stderr=err, text=True, start_new_session=True)
    pidf = os.path.join(root, ".build", "engine.pid")
    try:
        os.makedirs(os.path.dirname(pidf), exist_ok=True)
        open(pidf, "w").write(str(p.pid))     # so pstop can stop the engine, not just the worker
    except OSError:
        pass
    stall = float(cfg.get("no_progress_kill_minutes", 75)) * 60
    stream = "stream-json" in cmd
    t0, last, last_proj, killed, size = time.time(), time.time(), time.time(), "", 0
    # non-streaming engines get no record
    _write_activity(root, {"pid": p.pid, "started": t0, "size": 0, "last_growth": t0} if stream else None)
    while p.poll() is None:
        time.sleep(float(cfg.get("poll_seconds", 30)))
        now = time.time()
        n = os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size
        if n != size:
            size, last = n, now
            if stream:
                _write_activity(root, {"pid": p.pid, "started": t0, "size": n, "last_growth": now})
        if not stream:          # free/codex engines may not stream: fall back to file activity
            last = max(last, _newest_mtime([root, sess]))
        mp = _newest_mtime([root], skip_build=True)   # real work = project files changing, not just chatter
        if mp > last_proj:
            last_proj = mp
        if now - t0 > hard:
            killed = f"stopped after {hard / 60:.0f} minutes"
        elif now - max(last, t0) > idle:
            killed = f"hung: no activity for {idle / 60:.0f} minutes"
        elif now - max(last_proj, t0) > stall:
            killed = f"no progress: busy but no project file changed in {stall / 60:.0f} minutes"
        if killed:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                except Exception:
                    pass
                try:
                    p.wait(timeout=20)
                    break
                except subprocess.TimeoutExpired:
                    continue
            kill_project_procs(root, f"engine {killed}")   # background jobs it started outside its process group
            break
    _write_activity(root, None)
    try:
        os.remove(pidf)
    except OSError:
        pass
    out.seek(0); err.seek(0)
    return Ran(p.returncode if p.returncode is not None else -9, out.read(), err.read(), killed)


TRANSIENT = re.compile(r"connection|connect|ECONN|ETIMEDOUT|EAI_AGAIN|socket|SSL|TLS|timed? ?out|overloaded|"
                       r"\b5\d\d\b|internal server error|bad gateway|service unavailable|api error|network|"
                       r"fetch failed|hung: no activity|stopped after", re.I)
USAGE = re.compile(r"usage limit|limit reached|rate.?limit|\b429\b|too many requests|quota|out of (extra )?usage|"
                   r"resets? (at|in)|try again (later|in)", re.I)


def classify(res, ok):
    """What kind of failure: 'usage' (plan limit: wait for reset), 'transient' (network/API/hang: back off),
    'partway' (ran out of turns/cap mid-work: just continue), 'error' (a real failure)."""
    if ok:
        return "ok"
    t = res or ""
    if USAGE.search(t):
        return "usage"
    if t.startswith("[no progress"):
        return "stalled"
    if "[stopped:" in t and re.search(r"turns|budget", t):
        return "partway"
    if not t.strip() or TRANSIENT.search(t[-2000:]):
        return "transient"
    return "error"


def wait_for_usage_reset(res, cfg):
    """Seconds to sleep before retrying after a usage-limit stop. Parses 'resets 3pm' / 'resets at 15:00' / 'in 2 hours'."""
    t = res or ""
    m = re.search(r"\|(\d{10})\b", t)              # "Claude AI usage limit reached|1765900800"
    if m and float(m.group(1)) > time.time():
        return min(float(m.group(1)) - time.time() + 180, 6 * 3600)
    m = re.search(r"in (\d+) ?(hour|hr|minute|min)", t, re.I)
    if m:
        n = int(m.group(1))
        return min(n * (3600 if m.group(2).lower().startswith("h") else 60) + 120, 6 * 3600)
    m = re.search(r"resets?(?: at)? (\d{1,2})(?::(\d{2}))? ?(am|pm)?", t, re.I)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3):
            h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
        now = time.localtime()
        target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, h, mi, 0, 0, 0, -1))
        if target <= time.time():
            target += 86400
        return min(target - time.time() + 180, 6 * 3600)
    return float(cfg.get("usage_wait_minutes", 30)) * 60


def project_procs(root):
    """PIDs of processes (other than this process, its ancestors and the engine) that run inside the project folder
    or name it on their command line, in any process group/session, e.g. a training job or a nohup/setsid script
    the engine started in the background."""
    roots = {os.path.realpath(root), os.path.abspath(root)}
    me, p = {os.getpid()}, os.getpid()
    while p > 1:                    # never the chain that is calling us
        try:
            p = int(open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()[1])
        except Exception:
            break
        me.add(p)
    try:
        me.add(int(open(os.path.join(root, ".build", "engine.pid")).read().strip()))
    except Exception:
        pass
    # root followed by "/", whitespace or end, so site never matches site-2
    rx = re.compile("|".join(re.escape(r) for r in roots) + r"(?=/|\s|$)")
    out = []
    for d in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not d.isdigit() or int(d) in me:
            continue
        try:
            cwd = os.path.realpath(os.readlink(f"/proc/{d}/cwd"))
        except Exception:
            cwd = ""
        try:
            cl = open(f"/proc/{d}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
        except Exception:
            cl = ""
        if any(cwd == r or cwd.startswith(r + os.sep) for r in roots) or rx.search(cl):
            out.append(int(d))
    return out


def kill_project_procs(root, why=""):
    """SIGTERM, then SIGKILL, every leftover project process (see project_procs). Logs to BUILDLOG.md if any."""
    import signal
    pids = project_procs(root)
    if not pids:
        return []
    desc = []
    for pid in pids:
        try:
            desc.append(f"{pid} " + open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(
                errors="replace").strip()[:120])
        except Exception:
            desc.append(str(pid))
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 2)):
        live = [p for p in pids if alive(p)]
        for p in live:
            try:
                os.kill(p, sig)
            except Exception:
                pass
        if live:
            time.sleep(wait)
    try:
        with open(os.path.join(root, "BUILDLOG.md"), "a") as f:
            f.write(f"\n## {time.strftime('%Y-%m-%d %H:%M')} killed {len(pids)} leftover process(es)"
                    f"{' (' + why + ')' if why else ''}\n" + "".join(f"- {d}\n" for d in desc))
    except OSError:
        pass
    return pids


def wait_bg(root, max_wait=None, cfg=None):
    """Before a check (or the next attempt), let the project's own background jobs finish, up to a limit, so a
    result file written at the end of a 5-minute run isn't reported as missing."""
    limit = float(max_wait if max_wait is not None else (cfg or {}).get("bg_wait_minutes", 12)) * 60
    t0 = time.time()
    while time.time() - t0 < limit:
        if not project_procs(root):
            return True
        time.sleep(15)
    left_over = project_procs(root)
    if left_over:   # bounded wait, so it can't hang the phase; record what is still running so it isn't silent
        try:
            with open(os.path.join(root, "BUILDLOG.md"), "a") as f:
                f.write(f"\n## {time.strftime('%Y-%m-%d %H:%M')} background job(s) still running after "
                        f"{limit / 60:.0f} min wait: pids {', '.join(map(str, left_over))} (pstop kills them)\n")
        except OSError:
            pass
    return not left_over


DEFAULT_PROJECT_CAP = 30.0
HIGH_CAP_ALERT_USD = 50.0


def sync_budget_from_disk(root, st):
    """Adopt any live budget edit written on disk and never drop an existing budget."""
    p = st_path(root)
    if os.path.exists(p):
        try:
            disk = json.load(open(p))
            if disk.get("budget") is not None:
                st["budget"] = float(disk["budget"])
        except Exception:
            pass
    return st.get("budget")


def require_budget(root, st, name):
    """Return validated float budget or None (and pause project) if missing/invalid.
    Also pings the owner if the project's cap is above $50."""
    sync_budget_from_disk(root, st)
    raw = st.get("budget")
    try:
        bud = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        bud = None
    if bud is None or bud <= 0:
        msg = f"{name}: missing project budget cap in state; refusing to start phase. Set one with: pgo {name} <budget>"
        st["state"], st["error"] = "paused", msg
        save_st(root, st)
        notify(msg, name, event=True)
        return None
    st["budget"] = bud
    if bud > HIGH_CAP_ALERT_USD and st.get("high_cap_alerted") != bud:
        st["high_cap_alerted"] = bud
        save_st(root, st)
        notify(f"{name}: project budget cap is ${bud:.2f} (above ${HIGH_CAP_ALERT_USD:.0f}).", name, event=True)
    return bud


def left(st, cfg):
    bud = st.get("budget")
    if bud is None:
        return 0.0
    return float(bud) - st.get("cost", 0.0)


def phase_cap(st, cfg):
    return min(float(cfg.get("phase_budget_usd", 4)), left(st, cfg))


def stop_reason(res):
    m = re.match(r"\[stopped: ([^\]]+)\]", res or "")
    r = m.group(1) if m else ""
    if "budget" in r:
        return "hit its spend cap partway"
    if "turns" in r:
        return "ran out of turns partway"
    return f"errored ({r})" if r else "errored"


def lovable_phase(phase, root, cfg, name):
    if cfg.get("lovable_via_claude") and claude_bin():
        p = ("Use your Lovable connector tools to create a new Lovable project and send it this prompt, "
             "then report the Lovable project URL. Prompt:\n\n" + phase["prompt"] + "\n\nFinish with DONE: <url>.")
        res, cost, ok = run_engine("claude", p, root, cfg, turns="15", cap=1.0, purpose=f"Lovable hand-off: {phase['title']}")
        return res, cost, ok, False
    link = "https://lovable.dev/#prompt=" + urllib.parse.quote(phase["prompt"][:1900], safe="")
    notify(f"{name}: phase '{phase['title']}' is a Lovable build. Open, check, click send: {link}", name, event=True)
    return f"Handed to the owner as a Lovable link: {link}", 0.0, True, True


def watcher(root, name, stop):
    """Hourly phone push with no AI."""
    while not stop.wait(3600):
        st = load_st(root) or {}
        i = st.get("phase", 0)
        ph = (st.get("phases") or [{}])[i] if st.get("phases") else {}
        notify(f"{name}: {st.get('state')} - phase {i + 1}/{len(st.get('phases') or [])} "
               f"'{ph.get('title', '')}' on {ph.get('engine', '')}. ${st.get('cost', 0):.2f} so far.", name)


PARALLEL_HINT = ("\n\nWork in parallel where you can: first list this phase's tasks and which depend on which. Then hand "
                 "every task whose inputs are ready to its own subagent (Task tool), several at once, each owning its own "
                 "files so they don't edit the same file. Keep shared files (interfaces, headers, configs) with you. When "
                 "they return, integrate, run the tests and the phase check yourself, and fix what doesn't fit. Don't "
                 "parallelize tasks that depend on each other.")


def run(name):
    cfg = load_config()
    root = proj_root(cfg, name)
    st = load_st(root)
    st["pid"] = os.getpid()
    st["run_started"] = time.time()     # "no progress" is measured from here or the last commit
    save_st(root, st)
    budget = require_budget(root, st, name)
    if budget is None:
        return
    stop = threading.Event()
    threading.Thread(target=watcher, args=(root, name, stop), daemon=True).start()
    try:
        plan_tries = 0
        while st["state"] == "planning":
            plan_tries += 1
            facts = "\n".join(ENGINE_FACTS[e] for e in available(cfg))
            res, cost, ok = run_engine("claude", ARCHITECT.format(goal=st["goal"], engines=facts, tools=tool_facts(cfg),
                                                       lessons=read_lessons(cfg), history=history(cfg)),
                                       root, cfg, turns="30", cap=phase_cap(st, cfg), purpose="architecture plan")
            st["cost"] += cost or 0.0
            if cfg.get("plan_review") and os.path.exists(os.path.join(root, "PLAN.md")):
                # Optional, needs the EGM plugin: fresh reviewers read only PLAN.md, then the architect revises once.
                rev, c2, ok2 = run_engine("claude", "/egm:egm-review PLAN.md 6", root, cfg, turns="25",
                                          env_extra={"CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0"},
                                          extra_args=["--permission-mode", "acceptEdits",
                                                      "--allowedTools", "Read,Write,Edit,Glob,Grep,Task,Agent,Skill",
                                                      "--add-dir", os.path.expanduser("~/.claude/plugins")],
                                          cap=min(2.0, left(st, cfg)), purpose="plan review (EGM)")
                st["cost"] += c2 or 0.0
                if ok2 and rev.strip():
                    with open(os.path.join(root, "PLAN_REVIEW.md"), "w") as f:
                        f.write(rev)
                    _, c3, _ = run_engine("claude", "Independent reviewers read PLAN.md cold and reported the findings in "
                                          "PLAN_REVIEW.md. Fix the real gaps in PLAN.md and plan.json (same format); ignore "
                                          "nitpicks. Do not write application code. Finish with: REVISED: <one line>.",
                                          root, cfg, turns="20", cap=min(1.5, left(st, cfg)), purpose="plan revision")
                    st["cost"] += c3 or 0.0
            try:
                plan = json.load(open(os.path.join(root, "plan.json")))
                st["summary"] = plan["summary"]
                st["phases"] = [{"title": p["title"], "engine": p["engine"] if p["engine"] in available(cfg) else "claude",
                                 "prompt": p["prompt"], "done_when": p.get("done_when", ""), "check": p.get("check", ""),
                                 "state": "queued",
                                 "cost": 0.0, "result": ""} for p in plan["phases"]]
                st["state"], st["phase"] = "building", 0
                notify(f"{name}: plan ready. " + " | ".join(f"{i + 1}. {p['title']} ({p['engine']})"
                                                             for i, p in enumerate(st["phases"])), name, event=True)
            except Exception:
                kind = classify(res, ok)
                if plan_tries < int(cfg.get("max_hard_fails", 6)) or kind in ("usage", "transient"):
                    wait_s = wait_for_usage_reset(res, cfg) if kind == "usage" else 60 * min(30, 2 * plan_tries)
                    st["note"] = f"Planning didn't finish ({kind}); retrying in {wait_s / 60:.0f} min."
                    save_st(root, st)
                    time.sleep(wait_s)
                    continue
                st["state"], st["error"] = "failed", "Architect didn't produce a valid plan.json. " + res[-300:]
            save_st(root, st)
        while st["state"] == "building" and st["phase"] < len(st["phases"]):
            budget = require_budget(root, st, name)
            if budget is None:
                break
            ph = st["phases"][st["phase"]]
            if ph["engine"] == "claude" and left(st, cfg) < 0.5:
                st["state"], st["error"] = "paused", (f"Claude budget used (${st['cost']:.2f} of ${budget:.0f}). "
                                                      f"To keep going: pgo {name} <new total budget>")
                break
            ph["state"] = "running"
            save_st(root, st)
            if ph["engine"] == "lovable":
                res, cost, ok, wait = lovable_phase(ph, root, cfg, name)
            else:
                wait = False
                prompt = ph["prompt"] + "\n\nDone when: " + ph["done_when"]
                if ph["engine"] == "claude" and cfg.get("parallel_subagents", True):
                    prompt += PARALLEL_HINT
                if ph.get("attempts"):
                    prompt += ("\n\nAn earlier attempt at this phase stopped partway. Read BUILDLOG.md, git log and the "
                               "files first, keep what works, and continue from where it stopped. Don't start over.")
                label = f"phase {st['phase'] + 1}: {ph['title']}" + (" (retry)" if ph.get("attempts") else "")
                wait_bg(root, cfg=cfg)          # don't start a new attempt on top of a still-running job
                res, cost, ok = run_engine(ph["engine"], prompt, root, cfg,
                                           cap=phase_cap(st, cfg) if ph["engine"] == "claude" else None, purpose=label)
                if not ok and ph["engine"] in ("free", "codex") and cfg.get("engine_fallback", "claude") == "claude" \
                        and claude_bin():
                    # The free/codex engine errored (outage, server error): hand the same phase to Claude.
                    notify(f"{name}: phase {st['phase'] + 1} failed on {ph['engine']} ({res[:80]}). Switching it to Claude.", name)
                    with open(os.path.join(root, "BUILDLOG.md"), "a") as f:
                        f.write(f"\n### {ph['engine']} failed, falling back to claude\n\n{res[:500]}\n")
                    ph["engine"] = "claude"
                    res, cost, ok = run_engine("claude", prompt, root, cfg, cap=phase_cap(st, cfg),
                                               purpose=label + " (fallback from free engine)")
            ph["attempts"] = ph.get("attempts", 0) + 1
            ph["cost"] = ph.get("cost", 0.0) + (cost or 0.0)
            st["cost"] += cost or 0.0
            ph["result"] = res[-1500:]
            with open(os.path.join(root, "BUILDLOG.md"), "a") as f:
                f.write(f"\n## Phase {st['phase'] + 1}: {ph['title']} ({ph['engine']}) {time.strftime('%Y-%m-%d %H:%M')}\n\n{res}\n")
            kind = classify(res, ok)
            if kind != "ok":
                log_stat(cfg, name, ph, stop_reason(res) if kind != "transient" else "transient", cost)
                # Never park the build on something that fixes itself. Only repeated REAL failures stop it.
                if kind == "usage":
                    wait_s = wait_for_usage_reset(res, cfg)
                    st["note"] = f"Claude usage limit hit; waiting {wait_s / 60:.0f} min for it to reset, then continuing."
                    ph["state"] = "queued"; save_st(root, st)
                    notify(f"{name}: {st['note']}", name)
                    time.sleep(wait_s)
                    continue
                if kind == "transient":
                    ph["transient"] = ph.get("transient", 0) + 1
                    wait_s = min(60 * [1, 3, 5, 10, 20, 30][min(ph["transient"] - 1, 5)], 1800)
                    st["note"] = f"Phase {st['phase'] + 1}: {res[:80]!r}. Retrying in {wait_s // 60} min."
                    ph["state"] = "queued"; save_st(root, st)
                    if ph["transient"] in (1, 6, 20):
                        notify(f"{name}: {st['note']} (automatic, no action needed)", name)
                    time.sleep(wait_s)
                    continue
                if kind == "stalled":
                    ph["stalls"] = ph.get("stalls", 0) + 1
                    ph["hard_fails"] = ph.get("hard_fails", 0) + 1
                    if "STALL NOTE" not in ph["prompt"]:
                        ph["prompt"] += ("\n\nSTALL NOTE: the last attempt stayed busy for over an hour without changing a "
                                         "single project file. Before anything else, find what blocked it: a missing tool "
                                         "(e.g. Docker not available here), a command waiting for input (use -y / "
                                         "-auto-approve / non-interactive flags), a long foreground process (run servers "
                                         "and pollers in the background with a timeout), or a network call that hangs. If "
                                         "a tool can't run on this machine, switch to an alternative that can and write "
                                         "the decision in BUILDLOG.md. Commit small steps as you go.")
                    ph["state"] = "queued"; save_st(root, st)
                    notify(f"{name}: phase {st['phase'] + 1} was busy with no progress for over an hour; restarted it "
                           f"with instructions to find the blocker ({ph['stalls']}).", name)
                    if ph["hard_fails"] >= int(cfg.get("max_hard_fails", 6)):
                        ph["state"], st["state"] = "failed", "paused"
                        st["error"] = f"Phase {st['phase'] + 1} stalled repeatedly with no progress. See BUILDLOG.md."
                        break
                    continue
                if kind == "partway":
                    ph["partway"] = ph.get("partway", 0) + 1
                    if ph["partway"] <= int(cfg.get("max_continuations", 8)):
                        ph["state"] = "queued"; save_st(root, st)
                        continue                         # it was making progress: pick up where it stopped
                ph["hard_fails"] = ph.get("hard_fails", 0) + 1
                if ph["hard_fails"] < int(cfg.get("max_hard_fails", 6)):
                    if ph["hard_fails"] == 3:
                        ph["prompt"] += ("\n\nThis phase has failed 3 times. Change approach: break it into smaller steps, "
                                         "write them into BUILDLOG.md, and finish them one at a time. Use a different "
                                         "tool or method for whatever kept failing.")
                    ph["state"] = "queued"; save_st(root, st)
                    notify(f"{name}: phase {st['phase'] + 1} errored ({res[:80]!r}); retrying automatically "
                           f"({ph['hard_fails']}/{cfg.get('max_hard_fails', 6)}).", name)
                    time.sleep(60)
                    continue
                ph["state"], st["state"] = "failed", "paused"
                st["error"] = (f"Phase {st['phase'] + 1} failed {ph['hard_fails']} times in a row with a real error "
                               f"(not network/limits): {res[:150]}. Work is saved. Look at BUILDLOG.md, then: pgo {name}")
                break
            ph["transient"] = 0
            st.pop("note", None)
            if not wait and ph.get("check"):
                wait_bg(root, cfg=cfg)          # let a background run finish writing its result file first
                passed, out = run_check(ph["check"], root)
                with open(os.path.join(root, "BUILDLOG.md"), "a") as f:
                    f.write(f"\n### Check `{ph['check']}`: {'PASS' if passed else 'FAIL'}\n\n```\n{out[-800:]}\n```\n")
                if not passed:
                    log_stat(cfg, name, ph, "check-failed", cost)
                    ph["check_fails"] = ph.get("check_fails", 0) + 1
                    if ph["check_fails"] <= int(cfg.get("phase_check_retries", 4)):
                        ph["state"] = "queued"
                        extra = ("\n\nThe phase's check command `" + ph["check"] + "` FAILED after the last attempt. "
                                 "Output tail:\n" + out[-1000:] + "\nFix the cause; don't weaken the check.")
                        if ph["check_fails"] == 3:
                            extra += " Two fixes didn't work: step back, find the root cause, try a different method."
                        ph["prompt"] += extra
                        notify(f"{name}: phase {st['phase'] + 1} check failed; fixing it automatically "
                               f"({ph['check_fails']}/{cfg.get('phase_check_retries', 4)}).", name)
                        save_st(root, st)
                        continue
                    ph["state"], st["state"] = "failed", "paused"
                    st["error"] = (f"Phase {st['phase'] + 1}'s check still fails after {ph['check_fails']} fixes: "
                                   f"{out.splitlines()[-1][:150] if out else ''}. Details in BUILDLOG.md. Then: pgo {name}")
                    break
            log_stat(cfg, name, ph, "done", cost)
            auto_push(root, name, cfg)
            ph["state"] = "waiting-on-you" if wait else "done"
            done = next((l for l in res.splitlines() if l.startswith("DONE")), "")
            notify(f"{name}: phase {st['phase'] + 1}/{len(st['phases'])} {ph['title']} finished. {done[:140]}", name)
            st["phase"] += 1
            if wait:
                st["state"] = "waiting-on-you"
                break
        if st["state"] == "building":
            st["state"] = "done"
            save_st(root, st)
            retro(cfg, root, name, st)
        save_st(root, st)
        msg = {"done": f"{name}: all phases done. ${st['cost']:.2f} total. See README and BUILDLOG.md.",
               "paused": f"{name}: paused. {st.get('error', '')}",
               "failed": f"{name}: failed. {st.get('error', '')[:200]}",
               "waiting-on-you": f"{name}: waiting on your Lovable send. Then: pgo {name}"}.get(st["state"])
        if msg:
            notify(msg, name, event=True)
    finally:
        stop.set()


def start_bg(name):
    root = proj_root(load_config(), name)
    os.makedirs(os.path.join(root, ".build"), exist_ok=True)
    log = open(os.path.join(root, ".build", "worker.log"), "a")
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "_run", name],
                         start_new_session=True, stdout=log, stderr=log)
    st = load_st(root)
    if st is not None:          # record the pid now so a second check can't start a duplicate worker
        st["pid"] = p.pid
        save_st(root, st)


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def last_activity(root):
    newest = 0
    for dp, dn, fn in os.walk(root):
        if "/.git" in dp or "/.build" in dp:
            continue
        for f in fn:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(dp, f)))
            except OSError:
                pass
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(newest)) if newest else "never"


def check_worker(root, name):
    """If the background worker died (computer restarted, crash, killed), restart it right away so the build
    keeps going. Only a crash loop (5 restarts within an hour) parks it, because that's a real bug."""
    st = load_st(root)
    if not st:
        return st
    dead = st.get("pid") and not alive(st["pid"])
    old_pause = st["state"] == "paused" and str(st.get("error", "")).startswith("The background worker stopped")
    if (st["state"] in ("planning", "building") and dead) or old_pause:
        now = time.time()
        recent = [t for t in st.get("restarts", []) if now - t < 3600]
        for p in st.get("phases", []):
            if p["state"] == "running":
                p["state"] = "queued"
        if len(recent) >= 5:
            st["state"] = "paused"
            st["error"] = (f"The worker crashed 5 times in an hour, so it's parked to stop a loop. "
                           f"Last lines are in BUILDLOG.md. Resume with: pgo {name}")
            save_st(root, st)
            notify(f"{name}: {st['error']}", name, event=True)
            return st
        st["restarts"] = recent + [now]
        if st["state"] == "paused":
            st["state"] = "building" if st.get("phases") else "planning"
            st.pop("error", None)
        save_st(root, st)
        start_bg(name)
        notify(f"{name}: the worker had stopped (computer slept/restarted); restarted it automatically.", name)
        st = load_st(root)
    return st


def stop_worker(root, st):
    """Stop the build worker AND the engine it's running (they're separate process groups)."""
    import signal
    targets = []
    try:
        targets.append(int(open(os.path.join(root, ".build", "engine.pid")).read().strip()))
    except Exception:
        pass
    if st.get("pid"):
        targets.append(int(st["pid"]))
    for sig, wait in ((signal.SIGINT, 20), (signal.SIGTERM, 10), (signal.SIGKILL, 0)):
        live = [t for t in targets if alive(t)]
        if not live:
            break
        for t in live:
            try:
                os.killpg(t, sig)
            except Exception:
                try:
                    os.kill(t, sig)
                except Exception:
                    pass
        time.sleep(wait)
    kill_project_procs(root, "pstop")    # background jobs the build started, in any process group/session


SECRET_RX = re.compile(r"AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|sk-[A-Za-z0-9_-]{32,}|"
                       r"sk-ant-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                       r"AIza[0-9A-Za-z_-]{35}|hf_[A-Za-z0-9]{30,}")


def auto_push(root, name, cfg):
    """After every finished phase: push the build's current branch to GitHub (never force, never main->main
    overwrite). No remote yet -> create a PRIVATE repo with gh if it's installed. Refuses if anything that
    looks like a key or a .env file is tracked."""
    if not cfg.get("auto_push", False) or not os.path.isdir(os.path.join(root, ".git")):
        return
    g = lambda *a, t=120: subprocess.run(["git", *a], cwd=root, capture_output=True, text=True, timeout=t)
    try:
        files = [f for f in g("ls-files").stdout.splitlines() if f]
        # real env files are blocked outright; templates (.env.example/.sample/.template) are fine unless
        # their CONTENT matches a key pattern (checked below with every other file)
        bad = [f for f in files if re.search(r"(^|/)\.env($|\.)|id_rsa|\.pem$|credentials\.json$", f)
               and not re.search(r"\.(example|sample|template|dist)$", f)]
        for f in files[:4000]:
            fp = os.path.join(root, f)
            try:
                if os.path.getsize(fp) < 2_000_000 and SECRET_RX.search(open(fp, errors="ignore").read()):
                    bad.append(f)
            except OSError:
                pass
        if bad:
            notify(f"{name}: NOT pushed, these tracked files look like secrets: {', '.join(bad[:5])}. "
                   "Remove them from git (and rotate the key) before it can push.", name, event=True)
            return
        if not g("remote").stdout.strip():
            if not shutil.which("gh"):
                return
            owner = cfg.get("github_owner", "")
            r = subprocess.run(["gh", "repo", "create", f"{owner + '/' if owner else ''}{name}", "--private",
                                "--source", ".", "--remote", "origin"], cwd=root, capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                st = load_st(root)
                if not st.get("push_warned"):
                    st["push_warned"] = True; save_st(root, st)
                    notify(f"{name}: couldn't create a GitHub repo ({(r.stderr or r.stdout).strip()[-120:]}). "
                           "Builds keep going; set the remote yourself.", name)
                return
        br = g("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
        r = g("push", "-u", "origin", br, t=300)
        st = load_st(root)
        if r.returncode == 0:
            st["last_push"] = time.strftime("%Y-%m-%d %H:%M") + f" ({br})"
            st.pop("push_warned", None)
        elif not st.get("push_warned"):
            st["push_warned"] = True
            notify(f"{name}: push of '{br}' failed ({(r.stderr or '').strip()[-140:]}). Work is safe locally.", name)
        save_st(root, st)
    except Exception as e:
        print(f"auto_push: {e}")


KEEPALIVE_TAG = "# cadre-build-keepalive"


def ensure_keepalive():
    """Cron: every 10 min (and at boot) restart any build whose worker died. No AI."""
    try:
        r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
        lines = r.stdout.splitlines() if r.returncode == 0 else []
    except FileNotFoundError:
        return False
    if any(KEEPALIVE_TAG in l for l in lines):
        return True
    me = os.path.abspath(__file__)
    lines += [f"*/10 * * * * cd {os.path.dirname(me)} && {sys.executable} {me} _supervise >/dev/null 2>&1 {KEEPALIVE_TAG}",
              f"@reboot sleep 90 && cd {os.path.dirname(me)} && {sys.executable} {me} _supervise >/dev/null 2>&1 {KEEPALIVE_TAG}"]
    try:
        subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True)
        return True
    except Exception:
        return False


def supervise(cfg):
    base = PROJECTS
    for n in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        try:
            check_worker(os.path.join(base, n), n)
        except Exception:
            pass


def main():
    a = sys.argv[1:]
    cfg = load_config()
    if a[:1] == ["_run"]:
        run(a[1]); return
    if a[:1] == ["_supervise"]:
        supervise(cfg); return
    ensure_keepalive()   # any projects command installs the 10-minute restart check if it's missing
    if a[:1] == ["projects"]:
        base = PROJECTS
        rows = []
        for n in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            st = check_worker(os.path.join(base, n), n)
            if st:
                i = min(st.get("phase", 0), max(len(st.get("phases", [])) - 1, 0))
                if st["state"] == "waiting-on-you":
                    i = max(i - 1, 0)
                ph = st["phases"][i] if st.get("phases") else {}
                done_n = sum(1 for p in st.get("phases", []) if p["state"] == "done")
                cur = "" if st["state"] == "done" else f" | now: {ph.get('title', 'planning')[:30]} ({ph.get('engine', 'claude')})"
                rows.append(f"{n}: {st['state']} | {done_n}/{len(st.get('phases', []))} phases done{cur} | "
                            f"${st.get('cost', 0):.2f} | {st['updated']}")
        print("\n".join(rows) or "No projects yet. Start one: create <name> \"<goal>\"")
        return
    if a[:1] == ["pstatus"] and len(a) > 1:
        st = check_worker(proj_root(cfg, a[1]), a[1])
        if not st:
            print(f"No project '{a[1]}'."); return
        bud_str = f"${float(st['budget']):.0f}" if st.get("budget") is not None else "MISSING"
        print(f"{a[1]}: {st['state']} | ${st.get('cost', 0):.2f} of {bud_str} | {st.get('summary', st['goal'])[:150]}")
        worker = "alive" if st.get("pid") and alive(st["pid"]) else "not running"
        print(f"Last file change: {last_activity(proj_root(cfg, a[1]))} | worker: {worker} | status saved: {st.get('updated')}")
        for i, p in enumerate(st.get("phases", [])):
            print(f"{i + 1}. {p['title'][:45]} | {p['engine']} | {p['state']} | ${p.get('cost', 0):.2f}")
        if st.get("note") and st["state"] == "building":
            print("Note: " + st["note"][:200])
        if st.get("error"):
            print(st["error"][:200])
        print(f"Plan: {os.path.join(proj_root(cfg, a[1]), 'PLAN.md')}")
        return
    if a[:1] == ["pgo"] and len(a) > 1:
        root = proj_root(cfg, a[1])
        st = load_st(root)
        if not st:
            print(f"No project '{a[1]}'."); return
        if len(a) > 2:
            try:
                st["budget"] = float(a[2].lstrip("$+"))
            except ValueError:
                print("Budget must be a number, e.g. pgo site 25"); return
            save_st(root, st)
            if st["budget"] > HIGH_CAP_ALERT_USD:
                st["high_cap_alerted"] = st["budget"]
                save_st(root, st)
                notify(f"{a[1]}: project budget cap set to ${st['budget']:.2f} (above ${HIGH_CAP_ALERT_USD:.0f}).", a[1], event=True)
        if st["state"] in ("paused", "waiting-on-you", "failed"):
            if st.get("budget") is None or float(st["budget"]) <= 0:
                print(f"{a[1]} has no budget cap set. Set one to resume: pgo {a[1]} <total budget>"); return
            if left(st, cfg) < 0.5 and any(p["engine"] == "claude" and p["state"] != "done" for p in st.get("phases", [])):
                save_st(root, st)
                print(f"{a[1]} has used ${st['cost']:.2f} of its ${float(st['budget']):.0f}. "
                      f"Raise it to resume: pgo {a[1]} <new total>"); return
            if st["state"] == "failed" and not st.get("phases"):
                st["state"] = "planning"
            else:
                st["state"] = "building"
                if st["phases"] and st["phases"][min(st["phase"], len(st["phases"]) - 1)]["state"] == "failed":
                    pass  # retry the failed phase
            for p in st.get("phases", []):
                if p["state"] == "waiting-on-you":
                    p["state"] = "done"  # you sent the Lovable build
                if p["state"] == "failed":   # fresh set of automatic retries after you've looked at it
                    p["state"], p["hard_fails"], p["check_fails"], p["transient"] = "queued", 0, 0, 0
            st.pop("error", None)
            save_st(root, st)
            start_bg(a[1])
            print(f"Resumed {a[1]}.")
        else:
            if len(a) > 2:
                print(f"Updated {a[1]} budget cap to ${st['budget']:.0f} (currently {st['state']}).")
            else:
                print(f"{a[1]} is {st['state']}; nothing to resume.")
        return
    if a[:1] == ["pnote"] and len(a) > 2:
        # add guidance to the current phase and restart it (keeps work on disk, fresh retries)
        root = proj_root(cfg, a[1])
        st = load_st(root)
        if not st or not st.get("phases"):
            print(f"No build named {a[1]}."); return
        stop_worker(root, st)
        st = load_st(root)
        i = min(st.get("phase", 0), len(st["phases"]) - 1)
        ph = st["phases"][i]
        ph["prompt"] += "\n\nGUIDANCE FROM THE OWNER: " + " ".join(a[2:])
        ph["state"], ph["hard_fails"], ph["check_fails"], ph["partway"], ph["transient"] = "queued", 0, 0, 0, 0
        st["state"] = "building"
        st.pop("error", None)
        save_st(root, st)
        with open(os.path.join(root, "BUILDLOG.md"), "a") as f:
            f.write(f"\n### Guidance added {time.strftime('%Y-%m-%d %H:%M')} (phase {i + 1})\n{' '.join(a[2:])}\n")
        start_bg(a[1])
        print(f"{a[1]}: added your guidance to phase {i + 1} and restarted it. Work on disk is kept.")
        return
    if a[:1] == ["pstop"] and len(a) > 1:
        root = proj_root(cfg, a[1])
        st = load_st(root)
        if not st:
            print(f"No project '{a[1]}'."); return
        stop_worker(root, st)
        st = load_st(root)
        for p in st.get("phases", []):
            if p["state"] == "running":
                p["state"], p["attempts"] = "queued", p.get("attempts", 0) + 1
        if st["state"] in ("planning", "building"):
            st["state"], st["error"] = "paused", f"Stopped by you. Resume with: pgo {a[1]}"
        save_st(root, st)
        print(f"Stopped {a[1]} at ${st.get('cost', 0):.2f}. Files and commits so far are kept. Resume: pgo {a[1]}")
        return
    if a[:1] == ["create"] and len(a) >= 3:
        name = re.sub(r"[^A-Za-z0-9_-]", "-", a[1]).strip("-")
        goal = " ".join(a[2:])
        root = proj_root(cfg, name)
        if load_st(root) and load_st(root)["state"] in ("planning", "building"):
            print(f"{name} is already running. Check: pstatus {name}"); return
        if not claude_bin():
            print("Claude Code isn't installed on this computer, so there's no architect."); sys.exit(1)
        os.makedirs(os.path.join(root, ".build"), exist_ok=True)
        if not os.path.exists(os.path.join(root, ".git")) and shutil.which("git"):
            subprocess.run(["git", "init", "-q"], cwd=root)
        with open(os.path.join(root, "CLAUDE.md"), "w") as f:
            f.write(f"# Goal\n\n{goal}\n\nWrite down why, for every design choice.\n")
        init_bud = float(cfg.get("project_budget_usd", DEFAULT_PROJECT_CAP))
        init_st = {"goal": goal, "state": "planning", "phase": 0, "phases": [], "cost": 0.0,
                   "budget": init_bud, "started": time.strftime("%Y-%m-%d %H:%M")}
        if init_bud > HIGH_CAP_ALERT_USD:
            init_st["high_cap_alerted"] = init_bud
            notify(f"{name}: project budget cap is ${init_bud:.2f} (above ${HIGH_CAP_ALERT_USD:.0f}).", name, event=True)
        save_st(root, init_st)
        start_bg(name)
        print(f"Started {name}: Claude is planning the architecture and picking engines. "
              f"You'll get a push when the plan is ready. Check: pstatus {name}")
        return
    print(__doc__.strip())


if __name__ == "__main__":
    main()
