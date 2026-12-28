#!/usr/bin/env python3
"""A local file-backed task bus for Jarvis.

STATUS: functional

Jarvis (or any orchestrator) appends tasks to tasks.jsonl. Running the bus sends
each task to Klaus, Edith or DumE and records the outcome in events.jsonl. Email,
spending, deletion, publishing and unknown actions are held for the owner and
are never executed by this bus. Tainted origins (web/email/external) are blocked
by Karen's kernel gate.

    python3 jarvis/bus.py add klaus "What is 17 * 23?"
    python3 jarvis/bus.py add edith "Build a unit converter CLI with tests" --project unit-converter
    python3 jarvis/bus.py add dume "Label this: the nightly build failed"
    python3 jarvis/bus.py run
    python3 jarvis/bus.py list

Files live in .cadre/ at the repo root, or in CADRE_BUS_DIR.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from telemetry.otel import Tracer  # noqa: E402

WORKERS = ("edith", "klaus", "dume")
PRIORITIES = ("high", "normal", "low")
HELD_ACTIONS = ("email", "spend", "delete", "publish")


def _token_lib() -> dict:
    """Imported on first use, so `add` and `list` stay dependency free."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from jarvis.router import execute_tier0, route
    from karen.verifier import verify_output
    from runtime.direct_agent import COMPACT_SYSTEM_PROMPT, default_tools
    from runtime.providers import ClaudeCodeProvider
    from runtime.tokenomics import Cache, est_tokens, fingerprint, is_volatile, naive_tokens
    return {"route": route, "execute_tier0": execute_tier0, "verify_output": verify_output,
            "system": COMPACT_SYSTEM_PROMPT, "default_tools": default_tools, "Claude": ClaudeCodeProvider,
            "Cache": Cache, "est_tokens": est_tokens, "fingerprint": fingerprint,
            "is_volatile": is_volatile, "naive_tokens": naive_tokens}


def load_karen():
    spec = importlib.util.spec_from_file_location("cadre_karen_gate", ROOT / "karen" / "karen_gate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gate(action: dict, example_rules: bool = False) -> tuple[str, str]:
    """Check an action before a worker runs. Risky actions wait for the owner; tainted side-effects block."""
    kind = action.get("kind")
    origin = action.get("origin")
    karen = load_karen()
    rules = json.loads((ROOT / "karen" / "rules.example.json").read_text()) if example_rules else karen.rules()
    if origin is not None and karen.is_tainted(origin):
        decision, why = karen.decide_v2(action, r=rules, origin=origin)
        if decision != "approve":
            return decision, why
    if kind == "work":
        return "approve", "worker task; the worker's own policy still applies"
    decision, why = karen.decide(action, rules)
    if decision == "block":
        return decision, why
    if kind in HELD_ACTIONS:
        return "ask", f"{kind} requires the owner's approval"
    return decision, why


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{n}: invalid JSON") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{path.name}:{n}: expected a JSON object")
        rows.append(row)
    return rows


class Bus:
    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory or os.environ.get("CADRE_BUS_DIR") or ROOT / ".cadre")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tasks = self.dir / "tasks.jsonl"
        self.events = self.dir / "events.jsonl"

    @contextlib.contextmanager
    def lock(self, name: str = "write.lock"):
        with open(self.dir / name, "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def tracer(self, task: dict) -> Tracer:
        """One trace per task: queueing, the gate verdict and the worker all share its trace_id."""
        path = os.environ.get("CADRE_TRACE_FILE") or self.dir / "traces.jsonl"
        return Tracer(trace_file=path, trace_id=task.get("trace_id"), service_name="cadre-bus")

    def _append(self, path: Path, row: dict):
        with self.lock():
            with open(path, "a") as f:
                f.write(json.dumps(row) + "\n")

    def add(self, worker: str, goal: str, action: str = "work", project: str | None = None,
            priority: str = "normal", origin: str = "user") -> dict:
        if worker not in WORKERS:
            raise ValueError(f"unknown worker: {worker}")
        if not goal.strip():
            raise ValueError("goal is empty")
        if priority not in PRIORITIES:
            raise ValueError(f"unknown priority: {priority}")
        task = {"id": uuid.uuid4().hex[:8], "from": "jarvis", "worker": worker,
                "goal": goal, "action": action, "priority": priority, "origin": origin,
                "trace_id": uuid.uuid4().hex}
        if project:
            task["project"] = project
        with self.tracer(task).span("bus.enqueue", self._span_attrs(task)):
            self._append(self.tasks, task)
            self.event(task, "queued")
        return task

    @staticmethod
    def _span_attrs(task: dict) -> dict:
        return {"bus.task_id": task.get("id"), "bus.worker": task.get("worker"),
                "bus.goal": str(task.get("goal", ""))[:500], "bus.action": task.get("action", "work"),
                "bus.origin": task.get("origin", "user")}

    def event(self, task: dict, status: str, **details) -> dict:
        row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "task": task.get("id"), "worker": task.get("worker"), "status": status, **details}
        self._append(self.events, row)
        return row

    def state(self) -> list[dict]:
        latest = {e.get("task"): e for e in read_jsonl(self.events)}
        out = []
        for task in read_jsonl(self.tasks):
            e = latest.get(task.get("id"), {})
            out.append({**task, "status": e.get("status", "queued"),
                        "result": e.get("result", e.get("why", ""))})
        return out

    def approve(self, task_id: str, note: str = "approved by owner") -> dict:
        """Approve a task currently in waiting-approval state (never overrides blocked/tainted tasks)."""
        match = next((t for t in self.state() if t.get("id") == task_id), None)
        if match is None:
            raise ValueError(f"task not found: {task_id}")
        if match["status"] != "waiting-approval":
            raise ValueError(f"task {task_id} is '{match['status']}', not 'waiting-approval'")
        return self.event(match, "approved", why=note)

    def deny(self, task_id: str, note: str = "denied by owner") -> dict:
        """Deny a task currently in waiting-approval state."""
        match = next((t for t in self.state() if t.get("id") == task_id), None)
        if match is None:
            raise ValueError(f"task not found: {task_id}")
        if match["status"] != "waiting-approval":
            raise ValueError(f"task {task_id} is '{match['status']}', not 'waiting-approval'")
        return self.event(match, "denied", why=note)

    def _dispatch(self, task: dict, tracer: Tracer, planner: str, start_builds: bool,
                  example_rules: bool) -> dict | None:
        """Gate and run one queued task. None means it stays queued."""
        tid, worker, goal = task["id"], task["worker"], task["goal"]
        action = task.get("action", "work")
        gate_payload = {"kind": action}
        if "origin" in task:
            gate_payload["origin"] = task["origin"]
        decision, why = gate(gate_payload, example_rules=example_rules)
        verdict = {"karen.gate_name": "bus", "karen.origin": task.get("origin", "user"),
                   "karen.kind": action, "karen.action": gate_payload}
        if decision == "approve" and worker == "edith" and load_karen().is_tainted(task.get("origin", "user")):
            decision, why = "block", "tainted origin cannot start a paid build"
            # Bus policy on top of the action gate, so replay has no action to re-check.
            del verdict["karen.action"]
        with tracer.span("karen.gate", {**verdict, "karen.decision": decision, "karen.why": why}):
            pass
        if decision != "approve":
            status = "blocked" if decision == "block" else "waiting-approval"
            return self.event(task, status, why=why)

        if worker == "edith" and not start_builds:
            # Leave it queued: builds use a paid model and must be started explicitly.
            print(f"  {tid} -> edith: queued; rerun with --start-builds to start this paid build")
            return None

        if worker == "edith" and task.get("priority", "normal") != "high" and self.high_waiting():
            print(f"  {tid} -> edith: queued; paid builds wait while high-priority work is waiting")
            return None

        if worker == "dume":
            cheap = self.without_model(task, goal, tracer)
            if cheap:
                return cheap
            cmd = [sys.executable, str(ROOT / "dume" / "dume.py"), "--", goal]
            cwd = ROOT
        elif worker == "klaus":
            cmd = [sys.executable, "-m", "klaus.cli", "run", "--planner", planner, "--", goal]
            cwd = ROOT / "klaus"
        else:
            project = task.get("project") or f"build-{tid}"
            if not isinstance(project, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", project):
                return self.event(task, "failed", why="invalid project name")
            cmd = [sys.executable, str(ROOT / "edith" / "pipeline.py"), "create", project, goal]
            cwd = ROOT

        self.event(task, "running")
        env = {**os.environ, "CADRE_TRACE_FILE": str(tracer.trace_file),
               "CADRE_TRACE_ID": tracer.trace_id, "CADRE_PARENT_SPAN": tracer.current_span.span_id}
        proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, env=env)
        output = proc.stdout.strip()
        if proc.returncode != 0 or not output:
            why = proc.stderr.strip() or output or f"worker exited with code {proc.returncode} and no output"
            return self.event(task, "failed", why=why)
        if worker == "edith":
            return self.event(task, "started", result=output)
        if worker == "dume" and output.startswith("OFFLINE:"):
            return self.event(task, "offline", result=output, tokens_used=0, tier=1)
        if worker == "dume":
            return self.finish_dume(task, goal, output, may_pay=start_builds)
        return self.event(task, "done", result=output,
                          check="worker exited successfully and returned output")

    def high_waiting(self) -> bool:
        """Is a high-priority task still queued? Read fresh: tasks can arrive during a run."""
        return any(t["status"] == "queued" and t.get("priority") == "high" for t in self.state())

    def without_model(self, task: dict, goal: str, tracer: Tracer | None = None) -> dict | None:
        """Finish a DumE task with a script or an unchanged cached answer: 0 model tokens."""
        lib = _token_lib()
        decision = lib["route"](goal, origin=task.get("origin", "user"), tracer=tracer)
        if decision.tier == 0 and decision.handler:
            try:
                out = lib["execute_tier0"](decision, goal, workdir=ROOT, tracer=tracer)
            except (OSError, ValueError, SyntaxError, ZeroDivisionError, OverflowError):
                return None
            hit = False
        else:
            entry = lib["Cache"](self.dir / "cache").get(self._cache_key(goal))
            if not entry or lib["is_volatile"](goal):
                return None
            out, hit = entry["output"], True
        return self.event(task, "done", result=out, tier=0, tokens_used=0, tokens_saved=self._baseline(goal, out),
                          cache_hit=hit, check="unchanged cached result" if hit else "deterministic script")

    def finish_dume(self, task: dict, goal: str, output: str, may_pay: bool) -> dict:
        """Verify DumE's answer; go to Claude only if it fails and paid work was allowed."""
        lib = _token_lib()
        used = lib["est_tokens"](lib["system"]) + lib["est_tokens"](goal) + lib["est_tokens"](output)
        passed, why = lib["verify_output"](goal, output)
        tier, escalated = 1, False
        if not passed and may_pay and lib["Claude"].signed_in():
            try:
                reply = lib["Claude"]("sonnet").chat([{"role": "system", "content": lib["system"]},
                                                      {"role": "user", "content": goal}])
                output, used, tier, escalated = reply.content, used + reply.usage.total_tokens, 2, True
                passed, why = lib["verify_output"](goal, output)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                why = f"{why}; escalation failed: {exc}"
        if passed and not escalated and not lib["is_volatile"](goal):
            lib["Cache"](self.dir / "cache").put(self._cache_key(goal), output)
        saved = max(0, self._baseline(goal, output) - used)
        return self.event(task, "done" if passed else "unverified", result=output, tier=tier, tokens_used=used,
                          tokens_saved=saved, cache_hit=False, escalated=escalated, check=why)

    @staticmethod
    def _cache_key(goal: str) -> str:
        env = [os.environ.get(k, "") for k in ("DUME_BASE_URL", "DUME_MODEL")]
        saved = ROOT / "dume" / ".env"
        return _token_lib()["Cache"].key("bus-dume", goal, env, _token_lib()["fingerprint"](saved))

    @staticmethod
    def _baseline(goal: str, output: str) -> int:
        lib = _token_lib()
        return lib["naive_tokens"](lib["system"], goal, lib["default_tools"](ROOT).schemas(), [], output)

    def run(self, planner: str = "demo", start_builds: bool = False, example_rules: bool = False) -> list[dict]:
        with self.lock("run.lock"):
            results = []
            seen = set()
            rank = {p: n for n, p in enumerate(PRIORITIES)}
            for task in sorted(self.state(), key=lambda t: rank.get(str(t.get("priority", "normal")), 1)):
                tid = task.get("id")
                if not isinstance(tid, str) or tid in seen:
                    raise ValueError(f"missing or duplicate task id: {tid!r}")
                seen.add(tid)
                if task["status"] != "queued":
                    continue
                worker, goal = task.get("worker"), task.get("goal")
                if worker not in WORKERS or not isinstance(goal, str) or not goal.strip():
                    results.append(self.event(task, "failed", why="invalid worker or goal"))
                    continue

                tracer = self.tracer(task)
                with tracer.span("bus.task", self._span_attrs(task)) as span:
                    row = self._dispatch(task, tracer, planner, start_builds, example_rules)
                    if row is None:
                        span.set_attribute("bus.status", "queued")
                        continue
                    span.set_attribute("bus.status", row["status"])
                    if row["status"] == "failed":
                        span.status, span.error = "error", str(row.get("why", ""))[:300]
                    results.append(row)
            return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="Append a task for a worker.")
    add.add_argument("worker", choices=WORKERS)
    add.add_argument("goal")
    add.add_argument("--action", default="work", choices=("work", *HELD_ACTIONS))
    add.add_argument("--project", help="Project name for an Edith build.")
    add.add_argument("--priority", default="normal", choices=PRIORITIES)
    add.add_argument("--origin", default="user", help="Origin for Karen taint tracking (user|web|email|external).")
    run = sub.add_parser("run", help="Run queued tasks.")
    run.add_argument("--planner", choices=("demo", "openai"), default="demo")
    run.add_argument("--start-builds", action="store_true",
                     help="Start queued Edith builds with Claude Code (paid).")
    sub.add_parser("list", help="Show tasks and their latest status.")
    args = parser.parse_args()

    bus = Bus()
    if args.command == "add":
        print(json.dumps(bus.add(args.worker, args.goal, args.action, args.project, args.priority, args.origin)))
    elif args.command == "run":
        results = bus.run(planner=args.planner, start_builds=args.start_builds)
        for r in results:
            print(f"{r['task']} [{r['worker']}] {r['status']}: {r.get('result', r.get('why', ''))}")
        return 1 if any(r["status"] == "failed" for r in results) else 0
    else:
        for t in bus.state():
            print(f"{t.get('id')} [{t.get('worker')}] {t['status']}: {t.get('goal')}"
                  + (f" -> {t['result']}" if t["result"] else ""))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
