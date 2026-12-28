#!/usr/bin/env python3
"""Offline Cadre demo: task bus, Klaus demo planner, Karen's gate and mock evaluations.

STATUS: functional
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def section(title: str):
    print(f"\n== {title} ==", flush=True)


def require(condition: bool, message: str):
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="cadre-demo-") as raw:
        tmp = Path(raw)
        # Isolate the demo from local state, credentials and external services.
        for key in ("OPENAI_API_KEY", "DISCORD_TOKEN", "NTFY_TOPIC", "OTEL_EXPORTER_OTLP_ENDPOINT",
                    "KLAUS_EXTRA_WORKERS", "KLAUS_WORKSPACE_FILE", "KLAUS_RUNTIME"):
            os.environ[key] = ""
        os.environ.update({
            "KLAUS_PLANNER": "demo",
            "KLAUS_STATE_DIR": str(tmp / "state"),
            "KLAUS_TRACE_DIR": str(tmp / "traces"),
            "KLAUS_TRACING": "1",
            "KAREN_DATA": str(tmp / "karen"),
            "KAREN_RULES": str(ROOT / "karen" / "rules.example.json"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        sys.path[:0] = [str(ROOT / "jarvis"), str(ROOT / "klaus")]
        from bus import Bus, load_karen

        section("1/4  Task bus")
        bus = Bus(tmp / "bus")
        calc = bus.add("klaus", "What is 17 * 23?")
        held = [
            bus.add("klaus", "Send the weekly report", action="email"),
            bus.add("klaus", "Buy a domain", action="spend"),
            bus.add("edith", "Delete the old project files", action="delete"),
            bus.add("edith", "Publish the release", action="publish"),
        ]
        for t in [calc, *held]:
            print(f"  tasks.jsonl  {t['worker']:<6} {t['action']:<8} {t['goal']}")

        section("2/4  Klaus demo planner (no API key)")
        results = {r["task"]: r for r in bus.run(planner="demo", example_rules=True)}
        answer = results.get(calc["id"], {})
        require(answer.get("status") == "done" and "391" in answer.get("result", ""),
                f"Klaus demo failed: {answer}")
        print(f"  {answer['result']}")
        print("  events.jsonl  done")

        section("3/4  Karen safety gate")
        for t in held:
            r = results.get(t["id"], {})
            require(r.get("status") == "waiting-approval", f"{t['action']} was not held: {r}")
            print(f"  HELD     {t['action']:<8} waiting for your approval; nothing executed")

        karen = load_karen()
        rules = json.loads((ROOT / "karen" / "rules.example.json").read_text())
        checks = [
            ("read-only question", {"kind": "jarvis", "text": "What is the project status?"}, "approve"),
            ("over-budget spend", {"kind": "spend", "usd": 100}, "ask"),
            ("blocked recipient", {"kind": "email", "to": "person@example-competitor.com"}, "block"),
            ("unknown action", {"kind": "unknown"}, "ask"),
        ]
        for label, action, expected in checks:
            decision, why = karen.decide(action, rules)
            require(decision == expected, f"Karen: {label}: expected {expected}, got {decision}")
            print(f"  {decision.upper():<8} {label}: {why}")

        from klaus.core.policy import policy_for
        require(not policy_for(False)("email", "send"), "Klaus allowed a non-owner email action")
        print("  DENIED   Klaus tool policy: non-owner email.send")

        section("4/4  Mock-tool evaluation and trace replay")
        from evals import runner

        from klaus.core import tracing
        from klaus.core.planner import DemoPlanner

        tasks = runner.load_tasks("mock", "st0[1-5]*")
        require(len(tasks) == 5, f"expected 5 sample evaluation tasks, found {len(tasks)}")
        trace_dir = tmp / "eval-traces"
        report = runner.run_eval(tasks, DemoPlanner(), budget_usd=1.0, trace_dir=trace_dir)
        for row in report["tasks"]:
            print(f"  {'PASS' if row['success'] else 'FAIL'}     {row['id']}")
        passed = sum(bool(row["success"]) for row in report["tasks"])
        require(passed == len(tasks), f"evaluation: {passed}/{len(tasks)} passed")
        print(f"  {passed}/{len(tasks)} sample tasks passed; {len(runner.load_tasks('mock'))} mock tasks available")

        traces = sorted(trace_dir.glob("*.jsonl"))
        require(bool(traces), "no OpenTelemetry trace was recorded")
        spans = tracing.read_trace(traces[0])
        require(bool(spans), "OpenTelemetry trace is empty")
        print(f"  OpenTelemetry: recorded {len(traces)} traces; sample replay has {len(spans)} spans")

        print("\nCadre is ready. No API keys were used, and demo files were cleaned up.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"\nCadre demo failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
