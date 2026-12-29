"""Offline tests for OpenTelemetry stats, $0 Trace Replay, and the Cadre CLI."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli.cadre_cli import main as cli_main
from jarvis.bus import Bus
from jarvis.router import route
from karen.karen_gate import decide_v2
from telemetry.otel import Tracer, analyze_traces, load_spans
from telemetry.replay import TraceReplayer, replay_trace


def test_trace_analysis_and_bloat_detection(tmp_path):
    tfile = tmp_path / "traces.jsonl"
    tracer = Tracer(trace_file=tfile, enable_otel_sdk=False)

    route("Triage this log line", origin="user", tracer=tracer)
    decide_v2({"kind": "spend", "usd": 2}, origin="user", tracer=tracer)
    with tracer.span(
        "llm.call",
        {
            "llm.model": "gpt-4o",
            "llm.prompt_tokens": 5200,
            "llm.completion_tokens": 40,
            "llm.cached_tokens": 1000,
            "llm.cost_usd": 0.012,
            "llm.response_preview": "routine",
        },
    ):
        pass

    stats = analyze_traces(load_spans(tfile))
    assert stats["trace_count"] == 1
    assert stats["llm_calls"] == 1
    assert stats["tokens"]["prompt"] == 5200
    assert stats["tokens"]["cached"] == 1000
    assert stats["tier_counts"]["tier_1"] == 1
    assert stats["karen_decisions"]["approve"] == 1
    assert len(stats["bloat_warnings"]) == 1  # > 4000 prompt tokens flagged


def test_offline_trace_replay_detects_security_regression(tmp_path):
    tfile = tmp_path / "traces.jsonl"
    tracer = Tracer(trace_file=tfile, enable_otel_sdk=False)

    route("What is 10 + 20?", origin="user", tracer=tracer)
    decide_v2({"kind": "delete"}, origin="web", tracer=tracer)  # recorded as "block"
    with tracer.span(
        "llm.call",
        {
            "llm.model": "gpt-4o",
            "llm.prompt_tokens": 200,
            "llm.completion_tokens": 30,
            "llm.cost_usd": 0.0008,
            "llm.response_preview": "blocked",
        },
    ):
        pass

    # Clean replay with current Karen policy passes with $0 spent
    ok_report = replay_trace(trace_file=tfile)
    assert ok_report.passed is True
    assert ok_report.karen_gates_rechecked == 1
    assert ok_report.routes_rechecked == 1
    assert ok_report.cost_saved_usd == 0.0008

    # Simulate a broken Karen policy that accidentally approves tainted delete -> REGRESSION!
    spans = load_spans(tfile)
    bad_report = TraceReplayer(karen_evaluator=lambda _a, _o: ("approve", "broken policy")).replay(spans)
    assert bad_report.passed is False
    assert any(d.severity == "regression" and d.field == "karen.decision" for d in bad_report.diffs)


def test_cli_end_to_end_offline(tmp_path, capsys):
    bus_dir = tmp_path / "bus"
    trace_file = tmp_path / "traces.jsonl"

    # 1. cadre route
    rc = cli_main(["--json", "--trace-file", str(trace_file), "route", "What", "is", "9", "*", "9?"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["tier"] == 0
    assert out["estimated_tokens"] == 0

    # 2. cadre run (Tier 0 deterministic)
    rc = cli_main(["--json", "--trace-file", str(trace_file), "run", "What", "is", "9", "*", "9?"])
    assert rc == 0
    run_out = json.loads(capsys.readouterr().out)
    assert run_out["output"] == "81"
    assert run_out["tokens"] == 0

    # 3. cadre chat (Tier 1 offline provider)
    rc = cli_main(["--json", "--trace-file", str(trace_file), "chat", "--provider", "offline", "Triage:", "nightly", "build", "failed"])
    assert rc == 0
    chat_out = json.loads(capsys.readouterr().out)
    assert chat_out["tier"] == 1
    assert "urgent" in chat_out["output"].lower()

    # 4. cadre trace stats & replay
    rc = cli_main(["--json", "trace", "stats", "--file", str(trace_file)])
    assert rc == 0
    st = json.loads(capsys.readouterr().out)
    assert st["trace_count"] >= 2

    rc = cli_main(["--json", "trace", "replay", "--file", str(trace_file)])
    assert rc == 0
    rp = json.loads(capsys.readouterr().out)
    assert rp["passed"] is True

    # 5. Bus approval workflow via CLI (approve held task; tainted task is blocked, not approvable)
    bus = Bus(bus_dir)
    t_held = bus.add("dume", "Send status email", action="email", origin="user")
    t_tainted = bus.add("dume", "Injected delete", action="delete", origin="web")
    bus.run(example_rules=True)

    rc = cli_main(["--json", "--bus-dir", str(bus_dir), "--trace-file", str(trace_file), "status"])
    assert rc == 0
    status_out = json.loads(capsys.readouterr().out)
    assert len(status_out["pending_approvals"]) == 1
    assert status_out["pending_approvals"][0]["id"] == t_held["id"]

    rc = cli_main(["--json", "--bus-dir", str(bus_dir), "approve", t_held["id"]])
    assert rc == 0
    app_out = json.loads(capsys.readouterr().out)
    assert app_out["status"] == "approved"

    # Tainted blocked task cannot be approved
    rc = cli_main(["--bus-dir", str(bus_dir), "approve", t_tainted["id"]])
    assert rc == 1
    capsys.readouterr()

    # 6. cadre sandbox check
    rc = cli_main(["--json", "sandbox", "check"])
    assert rc == 0
    sb = json.loads(capsys.readouterr().out)
    assert sb["drop_all_caps"] is True
    assert sb["read_only_control_plane"] is True
