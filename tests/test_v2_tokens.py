"""Token minimisation: cache, slicing, caps, escalation, console and the benchmark."""
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli.console import run_console
from jarvis.bus import Bus
from karen.verifier import verify_output
from runtime.bench import format_report, run_benchmark
from runtime.direct_agent import DirectAgent, default_tools, match_tools
from runtime.pipeline import run_task
from runtime.providers import ClaudeCodeProvider, LLMResponse, MockProvider, TokenUsage, detect_backends
from runtime.tokenomics import (Cache, compact_output, est_tokens, referenced_files, run_cached_script,
                                slice_text)
from telemetry.otel import Tracer, analyze_traces, load_spans


def reply(text, tokens=10):
    return LLMResponse(content=text, model="mock", provider="mock",
                       usage=TokenUsage(prompt_tokens=tokens, completion_tokens=tokens))


@pytest.fixture
def run(tmp_path):
    def _run(goal, provider, **kw):
        return run_task(goal, provider=provider, workspace=tmp_path, cache=Cache(tmp_path / "c"),
                        tracer=Tracer(trace_file=tmp_path / "t.jsonl"), **kw)
    return _run


def test_repeat_costs_zero_until_the_file_changes(tmp_path, run):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    model = MockProvider([reply("returns one"), reply("returns two")])
    assert run("explain a.py", model)["tokens"] == 20
    again = run("explain a.py", model)
    assert (again["tokens"], again["cache_hit"], again["output"]) == (0, True, "returns one")
    (tmp_path / "a.py").write_text("def f():\n    return 2\n")
    assert run("explain a.py", model)["output"] == "returns two"
    stats = analyze_traces(load_spans(tmp_path / "t.jsonl"))["savings"]
    assert stats["tasks"] == 3 and stats["cache_hits"] == 1 and stats["tokens_saved"] > 0


def test_time_sensitive_requests_are_not_cached(run):
    model = MockProvider([reply("first"), reply("second")])
    run("summarize the latest news", model)
    assert run("summarize the latest news", model)["output"] == "second"


def test_escalates_only_when_the_check_fails(run):
    claude = MockProvider([reply('{"ok": true}')], model="claude")
    good = run("label this as json: fine", MockProvider([reply('{"label": 1}')]), escalation=claude)
    assert not good["escalated"] and claude.calls == []
    bad = run("label this as json: broken", MockProvider([reply("sorry")]), escalation=claude)
    assert bad["escalated"] and bad["tier"] == 2 and bad["status"] == "done" and bad["tokens"] == 40
    stuck = run("label this as json: stuck", MockProvider([reply("sorry")]))
    assert stuck["status"] == "unverified"


def test_verifier():
    assert not verify_output("q", "")[0]
    assert not verify_output("q", "I don't know.")[0]
    assert not verify_output("q", "```python\ndef (:\n```")[0]
    assert verify_output("q", "The answer is 4.")[0]


def test_slicing_and_compaction():
    code = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(50))
    assert slice_text(code, symbol="f7") == "22:def f7():\n23:    return 7"
    assert slice_text(code, start=1, end=2) == "1:def f0():\n2:    return 0"
    log = "".join(f"step {i} ok\n" for i in range(2000)) + "ERROR: disk full\n" + "bye\n" * 500
    small = compact_output(log, 200)
    assert est_tokens(small) <= 200 and "ERROR: disk full" in small
    assert compact_output("short") == "short"


def test_private_files_are_never_attached(tmp_path):
    (tmp_path / "secrets.env").write_text("TOKEN=abc")
    (tmp_path / "config.json").write_text("{}")
    assert referenced_files("read secrets.env and config.json", tmp_path) == []


def test_one_to_three_schemas_in_a_stable_order(tmp_path):
    schemas = default_tools(tmp_path).schemas()
    for goal in ("hello", "read main.py and list files then check git changes and sum 1 + 2"):
        names = [s["name"] for s in match_tools(goal, schemas)]
        assert 1 <= len(names) <= 3 and names == sorted(names)


def test_hard_token_cap_stops_before_the_call(tmp_path):
    model = MockProvider([reply("never")])
    agent = DirectAgent(provider=model, tools=default_tools(tmp_path), max_task_tokens=100,
                        tracer=Tracer(trace_file=tmp_path / "t.jsonl"))
    assert agent.run("word " * 500).status == "budget-exceeded"
    assert model.calls == []


def test_script_cache_follows_input_contents(tmp_path):
    (tmp_path / "in.txt").write_text("one")
    cmd = [sys.executable, "-c", "print(open('in.txt').read())"]
    cache = Cache(tmp_path / "c")
    go = lambda: run_cached_script(cmd, ["in.txt"], cwd=tmp_path, cache=cache)
    assert not go()["cache_hit"] and go()["cache_hit"]
    (tmp_path / "in.txt").write_text("two")
    assert go()["output"] == "two"


def test_bus_records_tokens_saved(tmp_path):
    bus = Bus(tmp_path)
    bus.add("dume", "What is 6 * 7?")
    done = bus.run()[0]
    assert (done["status"], done["result"], done["tokens_used"]) == ("done", "42", 0)
    assert done["tokens_saved"] > 0


def test_console_shows_tier_and_savings(tmp_path, capsys, run):
    bus = Bus(tmp_path / "bus")
    run_console(bus, lambda goal: run(goal, None), {"cheap": None, "claude": False},
                stream=io.StringIO("6 * 7\n/stats\n/quit\n"))
    out = capsys.readouterr().out
    assert "42" in out and "tier 0 script | used 0 tok | saved ~" in out
    assert bus.state()[0]["status"] == "done"


def test_claude_code_detection_and_locked_down_call(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    fake.write_text(f"#!{sys.executable}\nimport json, sys\n"
                    "if sys.argv[1] == 'auth':\n    print(json.dumps({'loggedIn': True}))\n"
                    "else:\n    print(json.dumps({'result': json.dumps(sys.argv[1:]), "
                    "'usage': {'input_tokens': 5, 'output_tokens': 2}}))\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert ClaudeCodeProvider.signed_in()
    assert detect_backends(env={}, probe_local=False) == {"cheap": None, "claude": True}
    assert detect_backends(env={"CADRE_PROVIDER": "offline"})["claude"] is False
    res = ClaudeCodeProvider("haiku").chat([{"role": "user", "content": "hi"}])
    argv = json.loads(res.content)
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert res.usage.total_tokens == 7


def test_benchmark_saves_tokens_against_naive():
    report = run_benchmark()
    print(format_report(report))
    assert report["saved_percent"] >= 60
    assert sum(r["cadre"] == 0 for r in report["rows"]) >= 5
