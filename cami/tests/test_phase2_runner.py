"""Runner tests against tests/fixtures/fake_claude (no real claude call, no money)."""
import json
import os
import threading
import time
from pathlib import Path

import pytest

from cami import runner
from cami.style import lint_say
from cami.tasks import Registry

FAKE = Path(__file__).parent / "fixtures" / "fake_claude"
USAGE_KEYS = {"time", "source", "project", "purpose", "engine", "ok", "cost_usd", "input_tokens",
              "output_tokens", "cache_read_tokens", "cache_write_tokens", "turns", "seconds", "models"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").symlink_to(FAKE)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(tmp_path / "argv.json"))
    reg = Registry(tmp_path / "rt")
    says = []

    def run(mode, text="teach me LBOs in 5 minutes", **kw):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
        kw.setdefault("on_progress", says.append)
        return runner.run_task(text, registry=reg, usage_path=tmp_path / "usage.jsonl",
                               cwd=str(tmp_path), **kw)
    return run, reg, says, tmp_path


def group_gone(pgid, wait=5.0):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_replay_fixture_cost_say_argv_usage(env):
    run, reg, says, tmp = env
    r = run("replay")
    t = reg.get(r.task_id)
    assert t["status"] == "done" and t["cost"] == pytest.approx(0.259768, abs=1e-4)
    assert r.say == "All done, the answer was ok." and "SAY:" not in r.show and "Here is the answer." in r.show
    rec = json.loads((tmp / "argv.json").read_text())
    a = rec["argv"]
    assert rec["cwd"] == str(tmp)
    assert a[a.index("--output-format") + 1] == "stream-json" and "--verbose" in a
    assert a[a.index("--max-budget-usd") + 1] == "5.00"
    assert "--dangerously-skip-permissions" not in a and "--permission-mode" not in a
    row = json.loads((tmp / "usage.jsonl").read_text().splitlines()[-1])
    assert set(row) == USAGE_KEYS and row["source"] == "cami" and row["ok"] is True
    assert row["cache_write_tokens"] == 32460 and row["models"] == ["claude-model"]
    assert row["purpose"].startswith("research: teach me LBOs")


def test_live_estimate_matches_fixture_bill():
    # The price table must reproduce the captured run's own bill from its token usage.
    line = next(l for l in (FAKE.parent / "stream_ok.jsonl").read_text().splitlines()
                if '"type":"assistant"' in l.replace(" ", ""))
    est = runner._usage_cost(json.loads(line)["message"]["usage"])
    assert 0.259768 <= est < 0.259768 * 1.1


def test_tool_steps_land_in_registry(env):
    run, reg, says, tmp = env
    r = run("tools")
    t = reg.get(r.task_id)
    log = " ".join(t["log"])
    assert "WebSearch what is an LBO" in log and "Read GOALS.md" in log
    assert t["tool"] == "Read" and t["cost"] == pytest.approx(0.02)
    assert r.say.startswith("An LBO is")


def test_cap_kill_takes_whole_group(env):
    run, reg, says, tmp = env
    r = run("runaway", cap_usd=0.05)
    t = reg.get(r.task_id)
    assert t["status"] == "stopped" and t["cost"] >= 0.05
    assert group_gone(t["pgid"])
    assert r.say.startswith("I stopped at the $0.05 cap")
    assert any(s.startswith("Heads up, I've used about $0.04 of the $0.05 cap") for s in says)
    row = json.loads((tmp / "usage.jsonl").read_text().splitlines()[-1])
    assert row["ok"] is False


def test_stop_button_from_another_thread(env):
    run, reg, says, tmp = env

    def press_stop():
        for _ in range(100):
            running = reg.list_running()
            if running and running[0]["step"].startswith("WebFetch"):
                reg.stop(running[0]["id"])
                return
            time.sleep(0.05)
    th = threading.Thread(target=press_stop)
    th.start()
    r = run("slow", progress_every=0.1)
    th.join()
    t = reg.get(r.task_id)
    assert t["status"] == "stopped" and r.say == "Stopped, as you asked."
    assert group_gone(t["pgid"])
    assert len(t["step"]) < 80  # long url trimmed


def test_progress_updates_during_silence(env):
    run, reg, says, tmp = env
    holder = {}

    def stop_later():
        time.sleep(0.6)
        holder["t"] = reg.list_running()[0]
        reg.stop(holder["t"]["id"])
    th = threading.Thread(target=stop_later)
    th.start()
    run("slow", progress_every=0.1)
    th.join()
    assert "Still on it, reading a web page now." in says


def test_timeout_kills_group(env):
    run, reg, says, tmp = env
    r = run("slow", timeout_s=0.5)
    t = reg.get(r.task_id)
    assert t["status"] == "stopped" and group_gone(t["pgid"])
    assert r.say == runner.TIMEOUT_SAY


def test_say_extraction_and_fallbacks():
    assert runner.split_say("a\nSAY: first\nb\nSAY: Last one.") == ("Last one.", "a\nSAY: first\nb")
    assert runner.split_say("no say here") == (None, "no say here")
    assert runner._clean_say(None, runner.FALLBACK_SAY) == runner.FALLBACK_SAY
    long = "It worked. Two. Three. Four and five."
    assert runner._clean_say(long, runner.FALLBACK_SAY) == "It worked."
    assert runner._clean_say("- a list item", runner.FALLBACK_SAY) == runner.FALLBACK_SAY


def test_all_fixed_says_pass_lint():
    fixed = [runner.FALLBACK_SAY, runner.FAIL_SAY, runner.STOPPED_SAY, runner.TIMEOUT_SAY,
             "I stopped at the $5 cap, about $5.10 spent. Want me to keep going with a bigger cap?",
             "Heads up, I've used about $4.00 of the $5 cap.", runner.progress_say(None)]
    fixed += [runner.progress_say(t) for t in ("WebSearch", "WebFetch", "Read", "Bash", "Edit",
                                               "mcp__kicad-sch__place_component", "Agent")]
    for s in fixed:
        assert lint_say(s) == [], (s, lint_say(s))


def test_prompt_and_kinds():
    p = runner.build_prompt("teach me LBOs in 5 minutes")
    for path in ("CLAUDE.md", "GOALS.md", "karen/RULES.md", "SAY:"):
        assert path in p
    assert "kicad-cli sch erc" in runner.build_prompt("x", "pcb")
    assert "edith/pipeline.py create" in runner.build_prompt("x", "build")
    cases = {"draft a schematic for a 2-channel motor driver": "pcb",
             "teach me LBOs in 5 minutes": "research",
             "build me a flight sim": "build",
             "debug why the rover check is failing": "debug",
             "how much would the airplane build cost": "estimate"}
    for text, kind in cases.items():
        assert runner.guess_kind(text) == kind, text
