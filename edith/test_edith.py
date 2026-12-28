"""The build supervisor with a fake engine, and the shell scripts with fake services. No Claude, no network, no cost."""
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))


@pytest.fixture
def pipe(tmp_path, monkeypatch):
    monkeypatch.setenv("CADRE_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("CADRE_PROJECTS", raising=False)
    monkeypatch.delenv("CADRE_CONFIG", raising=False)
    import pipeline
    importlib.reload(pipeline)
    monkeypatch.setattr(pipeline, "claude_bin", lambda: "/bin/true")
    monkeypatch.setattr(pipeline, "wait_bg", lambda *a, **k: True)
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)
    root = tmp_path / "projects" / "site"
    (root / ".build").mkdir(parents=True)
    pipeline.save_st(str(root), {"goal": "a site", "state": "planning", "phase": 0, "phases": [], "cost": 0.0, "budget": 10.0})
    return pipeline, root


def plan(root, check):
    (root / "plan.json").write_text(json.dumps({"summary": "s", "phases": [
        {"title": "Build it", "engine": "claude", "prompt": "write out.txt", "done_when": "out.txt says ok", "check": check}]}))
    return "PLANNED: one phase", 0.5, True


def test_failed_check_is_fixed_then_done(pipe, monkeypatch):
    """An engine saying DONE is not proof: the phase only passes when its check does."""
    p, root = pipe
    prompts = []

    def engine(name, prompt, r, cfg, purpose="phase", **k):
        if purpose == "architecture plan":
            return plan(root, "grep -q ok out.txt")
        if purpose == "lessons retro":
            return "- Run the check early.", 0.1, True
        prompts.append(prompt)
        (root / "out.txt").write_text("ok" if len(prompts) == 2 else "nope")
        return "DONE: wrote it", 1.0, True
    monkeypatch.setattr(p, "run_engine", engine)
    p.run("site")
    st = p.load_st(str(root))
    assert st["state"] == "done" and st["phases"][0]["check_fails"] == 1
    assert "FAILED after the last attempt" in prompts[1] and "don't weaken the check" in prompts[1]
    assert st["cost"] == pytest.approx(2.6)
    assert [r.split(",")[4] for r in (root.parent / ".stats.csv").read_text().splitlines()[1:]] == ["check-failed", "done"]
    assert "Run the check early" in (root.parent / "LESSONS.md").read_text()


def test_budget_stops_the_build(pipe, monkeypatch):
    p, root = pipe

    def engine(name, prompt, r, cfg, purpose="phase", **k):
        return plan(root, "false") if purpose == "architecture plan" else ("DONE", 4.7, True)
    monkeypatch.setattr(p, "run_engine", engine)
    p.run("site")
    st = p.load_st(str(root))
    assert st["state"] == "paused" and "budget used" in st["error"] and st["cost"] <= 10.0


def test_failures_are_sorted_by_kind(pipe):
    p, _ = pipe
    assert p.classify("Claude AI usage limit reached", False) == "usage"
    assert p.classify("connection reset", False) == "transient"
    assert p.classify("[stopped: error_max_budget_usd] half done", False) == "partway"
    assert p.classify("NameError: x", False) == "error"


def test_dead_worker_restarts_but_a_crash_loop_parks(pipe, monkeypatch):
    p, root = pipe
    started = []
    monkeypatch.setattr(p, "start_bg", started.append)
    monkeypatch.setattr(p, "alive", lambda pid: False)
    st = p.load_st(str(root))
    p.save_st(str(root), {**st, "pid": 999999, "state": "building", "phases": [{"title": "x", "state": "running"}]})
    for _ in range(6):
        p.supervise({})
    assert started == ["site"] * 5 and p.load_st(str(root))["state"] == "paused"


def test_services_keepalive_starts_what_is_down(tmp_path):
    flag = tmp_path / "up"
    conf = tmp_path / "s.conf"
    conf.write_text(f"# comment\nthing | test -e {flag} | touch {flag}\nbroken | false | true\n")
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "CADRE_SERVICES_CONF": str(conf), "START_WAIT": "0"}
    r = subprocess.run([str(HERE / "services-keepalive.sh")], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 1 and r.stdout.strip() == "1/2 services running" and flag.exists()
    assert "ERROR broken failed to start" in (tmp_path / ".cache/cadre/services-keepalive.log").read_text()


def test_push_hook_blocks_a_key(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    (tmp_path / "a.txt").write_text("hello\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "a"], check=True)
    hook = lambda cmd: subprocess.run([str(HERE / "hooks" / "secret-scan.sh")], input=json.dumps({"tool_input": {"command": cmd}}),
                                      env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)}, text=True, capture_output=True)
    assert hook("git push").returncode == 0
    fake = "AKIA" + "A" * 16
    (tmp_path / "a.txt").write_text(f"key = {fake}\n")
    blocked = hook("git push")
    assert blocked.returncode == 2 and fake not in blocked.stderr and hook("ls").returncode == 0
