"""Bus spans, trace inspect/diff/export, the response cache, context slicing and workflow packs."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from cli.cadre_cli import main as cli_main
from jarvis.bus import Bus
from runtime.cache import ResponseCache
from runtime.context import compact_messages, slice_text
from runtime.direct_agent import DirectAgent, ToolRegistry
from runtime.packs import PACKS, run_pack
from runtime.providers import LLMResponse, MockProvider, TokenUsage
from telemetry.inspect import diff_traces, find_trace, to_otlp, tree_lines
from telemetry.otel import Tracer, load_spans
from telemetry.replay import replay_trace


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    for key in ("CADRE_TRACE_FILE", "CADRE_TRACE_ID", "CADRE_PARENT_SPAN", "CADRE_BUS_DIR",
                "DUME_BASE_URL", "NVIDIA_API_KEY"):
        monkeypatch.delenv(key, raising=False)


def _answer(text="ok"):
    return LLMResponse(content=text, model="mock-model", provider="mock",
                       usage=TokenUsage(prompt_tokens=10, completion_tokens=2), cost_usd=0.0)


def test_bus_task_is_one_trace_with_gate_and_replays(tmp_path):
    bus = Bus(tmp_path)
    task = bus.add("dume", "Label this: build failed")
    held = bus.add("dume", "send it", action="email")
    bus.run()
    spans = load_spans(tmp_path / "traces.jsonl", trace_id=task["trace_id"])
    assert [s["name"] for s in spans] == ["bus.enqueue", "karen.gate", "bus.task"]
    assert spans[1]["parent_span_id"] == spans[2]["span_id"]
    report = replay_trace(tmp_path / "traces.jsonl", trace_id=held["trace_id"])
    assert report.passed and report.karen_gates_rechecked == 1 and not report.diffs


@pytest.mark.parametrize("origin", ["web", "email", "external"])
def test_tainted_origin_cannot_start_a_paid_build(tmp_path, origin):
    bus = Bus(tmp_path)
    bus.add("edith", "Build a tool", origin=origin)
    assert bus.run(start_builds=True)[0]["status"] == "blocked"


def test_cache_answers_identical_request_without_a_model_call(tmp_path):
    cache = ResponseCache(tmp_path / "cache")
    provider = MockProvider([_answer("first")])
    for _ in range(2):
        tracer = Tracer(trace_file=tmp_path / "t.jsonl", enable_otel_sdk=False)
        result = DirectAgent(provider, ToolRegistry([]), tracer=tracer, cache=cache).run("same question")
    assert result.output == "first" and result.total_tokens == 0 and len(provider.calls) == 1


def test_slicing_and_compaction_stay_within_budget():
    text = "\n".join(f"line {i}" for i in range(2000)) + "\nERROR here\n" + "x\n" * 2000
    out = slice_text(text, 1000, ("ERROR",))
    assert len(out) <= 1000 and "ERROR here" in out and "line 0" in out and "omitted" in out
    messages = [{"role": "tool", "content": "a" * 9000}, {"role": "tool", "content": "b" * 9000}]
    compacted = compact_messages(messages)
    assert len(compacted[0]["content"]) < 400 and compacted[1]["content"] == "b" * 9000
    assert len(messages[0]["content"]) == 9000


@pytest.mark.parametrize("name", sorted(PACKS))
def test_every_pack_runs_offline_on_its_sample_and_replays(tmp_path, name):
    tracer = Tracer(trace_file=tmp_path / "t.jsonl", enable_otel_sdk=False)
    result = run_pack(name, tracer=tracer, today=date(2026, 12, 28))
    assert result["report"] and result["tokens"] == 0
    assert replay_trace(tmp_path / "t.jsonl").passed


def test_pack_safety(tmp_path):
    def run(name):
        return run_pack(name, tracer=Tracer(trace_file=tmp_path / "t.jsonl", enable_otel_sdk=False))

    assert [v["decision"] for v in run("posting-check")["karen"]] == ["block"]
    assert "possible secret" in run("pr-review")["report"]


def test_secret_lines_never_reach_the_model(tmp_path):
    provider = MockProvider([_answer("review")])
    run_pack("pr-review", tracer=Tracer(trace_file=tmp_path / "t.jsonl", enable_otel_sdk=False),
             provider_factory=lambda tier: provider)
    sent = json.dumps(provider.calls[0]["messages"])
    assert "sk-example" not in sent and "def find" in sent


def test_inspect_diff_and_otlp(tmp_path, capsys):
    tfile = str(tmp_path / "t.jsonl")
    for name in ("study", "applications"):
        assert cli_main(["--trace-file", tfile, "workflows", "run", name, "--provider", "offline"]) == 0
    spans = load_spans(tfile)
    first, last = find_trace(spans, spans[0]["trace_id"]), find_trace(spans, None)
    assert tree_lines(first)[0].startswith("workflow.run")
    assert diff_traces(first, first) == [] and diff_traces(first, last)
    exported = to_otlp(first)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert {s["traceId"] for s in exported} == {first[0]["trace_id"]}
    for argv in (["trace", "list"], ["trace", "show"], ["trace", "export"], []):
        assert cli_main(["--trace-file", tfile, *argv] if not argv else [*argv, "--file", tfile]) == 0
    assert "./cadre workflows run applications" in capsys.readouterr().out


def test_dume_tokens_land_on_the_bus_task_trace(tmp_path, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"choices": [{"message": {"content": "urgent"}}],
                               "usage": {"prompt_tokens": 31, "completion_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("DUME_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
        monkeypatch.setenv("DUME_MODEL", "fake-model")
        monkeypatch.setenv("DUME_API_KEY", "")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        bus = Bus(tmp_path)
        task = bus.add("dume", "Label this")
        assert bus.run()[0]["status"] == "done"
    finally:
        server.shutdown()
        server.server_close()
    spans = load_spans(tmp_path / "traces.jsonl", trace_id=task["trace_id"])
    call = next(s for s in spans if s["name"] == "llm.call")
    assert call["attributes"]["llm.prompt_tokens"] == 31
    assert call["parent_span_id"] == next(s for s in spans if s["name"] == "bus.task")["span_id"]
