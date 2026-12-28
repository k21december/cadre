"""Router: end-to-end rules on the spoken test phrases. No network; bot CLIs only hit a Recorder."""
import json
import shutil
from pathlib import Path

import pytest

from cami import estimate, nicknames, router, tasks, tools
from cami.style import lint_say

FIX = Path(__file__).parent / "fixtures" / "projects"


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    """Runtime files go to tmp; the real default runner is replaced so a slip can't execute anything."""
    monkeypatch.setattr(nicknames, "RUNTIME_PATH", tmp_path / "nicknames.json")
    monkeypatch.setattr(tasks, "default", tasks.Registry(tmp_path))
    monkeypatch.setattr(router, "SKILLS", tmp_path / "registry.json")

    def boom(*a, **k):
        raise AssertionError("real runner called")
    monkeypatch.setattr(tools, "RUN", boom)


@pytest.fixture
def logs(monkeypatch):
    """Price from the fixture logs: estimate() binds its default paths once, so patch the defaults."""
    d = FIX.parent / "estimate"
    monkeypatch.setattr(estimate.estimate, "__defaults__", (None, 1, 35.0, d / "stats.csv", d / "usage.jsonl"))


@pytest.fixture
def rec():
    return tools.Recorder()


def route(text, rec):
    r = router.route(text, runner=rec)
    assert lint_say(r.say) == [], (text, r.say, lint_say(r.say))
    json.loads(r.to_json())
    return r


def test_open_filing_intel_github(rec, monkeypatch):
    monkeypatch.setattr(nicknames, "PROJECTS_DIR", FIX)
    r = route("open my filing-intel GitHub", rec)
    assert r.action == {"open": "https://github.com/your-name/filing-intel"}
    assert rec.calls == []


def test_open_canvas(rec):
    assert route("open Canvas", rec).action == {"open": "https://canvas.example.edu"}


def test_open_vs_code_is_app(rec):
    r = route("open VS Code", rec)
    assert r.action["open_app"] and "open" not in r.action


def test_unknown_site_learned_and_persisted(rec):
    r = route("open Figma", rec)
    assert r.action == {"open": "https://figma.com"}
    saved = json.loads(nicknames.RUNTIME_PATH.read_text())
    assert "https://figma.com" in json.dumps(saved)
    assert route("open figma", rec).action == {"open": "https://figma.com"}


def test_ambiguous_name_asks_one_question(rec):
    nicknames.learn("Docs One", "https://one.example.com")
    nicknames.learn("Docs Two", "https://two.example.com")
    r = route("open Docs", rec)
    assert r.action is None and r.say.endswith("?") and r.say.count("?") == 1


def test_rover_v2_fixture(rec, monkeypatch, tmp_path):
    proj = tmp_path / "projects"
    shutil.copytree(FIX, proj)
    monkeypatch.setattr(tools, "PROJECTS", proj)
    real = tools.project_status
    monkeypatch.setattr(tools, "project_status", lambda name: real(name, projects_dir=proj))
    r = route("what's going on with rover v2", rec)
    assert "rover" in r.say.lower() and not r.needs_approval and rec.calls == []


def test_airplane_cost_from_logs(rec, logs):
    r = route("how much would running the airplane build with 4 parallel agents cost, and would it go over?", rec)
    assert r.say.startswith("About $") and "cap" in r.say
    assert r.needs_approval == ("over" in r.say)
    assert rec.calls == []


def test_single_task_estimate_routes(rec, logs):
    r = route("how much would it cost to research LBO models", rec)
    assert r.say.startswith(("About $", "Under $"))


@pytest.mark.parametrize("text", ["Jarvis, how are the trading bots doing?", "ask Jarvis about BTC",
                                  "how are my trading bots doing", "run the Grok routine",
                                  "search X for rover posts"])
def test_jarvis_goes_to_grok_with_exact_words(rec, text):
    r = route(text, rec)
    assert r.action == {"grok": text} and rec.calls == []


@pytest.mark.parametrize("text", ["build an airplane", "make a drone", "Build me a robot."])
def test_vague_big_asks_one_question(rec, text):
    r = route(text, rec)
    assert r.action is None and r.say.count("?") == 1


@pytest.mark.parametrize("text", ["send the email to X", "delete the rover folder", "submit my report",
                                  "push the repo", "buy a new board", "approve the weekly report",
                                  "Jarvis, send a post to X", "show thread 4 and delete it"])
def test_sensitive_needs_approval_and_runs_nothing(rec, text):
    r = route(text, rec)
    assert r.needs_approval and r.action is None and rec.calls == []


@pytest.mark.parametrize("text", ["what's going on with the email bot", "show thread 42",
                                  "how much would it cost to send 10 emails"])
def test_reads_pass_the_guard(rec, logs, text):
    assert not route(text, rec).needs_approval or "cap" in route(text, rec).say


def test_bot_clis_only_hit_recorder(rec):
    route("show thread 42", rec)
    route("status", rec)
    flat = [" ".join(c) for c in rec.calls]
    assert any("council.py thread 42" in c for c in flat) and any("now.py show" in c for c in flat)
    assert not any("approve" in c for c in flat)


def test_what_are_you_working_on(rec):
    assert "not working" in route("what are you working on?", rec).say
    tasks.default.create("research LBO basics", "runner")
    assert "LBO" in route("what are you working on?", rec).say


def test_learned_skill_hook(rec):
    router.SKILLS.write_text(json.dumps({"skills": [{"name": "weather", "pattern": r"\bweather\b", "argv": []}]}))
    assert route("what's the weather like", rec).action == {"skill": "weather"}


@pytest.mark.parametrize("text", ["teach me LBOs in 5 minutes", "draft a schematic for a 2-channel motor driver"])
def test_everything_else_goes_to_runner(rec, text):
    r = route(text, rec)
    assert r.say == "On it." and r.action == {"runner": text}
