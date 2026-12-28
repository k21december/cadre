import json
from pathlib import Path

from cami import tools
from cami.style import lint_say
from cami.tools import Recorder

FIX = Path(__file__).parent / "fixtures" / "projects"
C = tools.COUNCIL


def ok(r):
    assert lint_say(r.say) == [], (r.say, lint_say(r.say))
    return r


def test_project_status_fixture():
    r = ok(tools.project_status("rover v2", FIX))
    assert "Autonomous rover is building, phase 3 of 4, about $12 spent so far" in r.say
    assert "Dec 10" in r.say
    assert "line six" in r.show and "line one" not in r.show and "Status: phase 3" in r.show


def test_project_status_matching():
    assert tools.match_project("my filing intel project", FIX).name == "filing-intel"
    assert tools.match_project("the rover", FIX).name == "autonomous-rover"
    assert tools.match_project("toaster", FIX) is None
    r = ok(tools.project_status("toaster", FIX))
    assert "couldn't find" in r.say


def test_project_status_newer_status_json(tmp_path):
    d = tmp_path / "autonomous-rover" / ".build"
    d.mkdir(parents=True)
    (d / "pipeline.json").write_text(json.dumps({"state": "done", "phase": 2, "phases": [{}, {}], "updated": "2026-12-01 10:00"}))
    (d / "status.json").write_text(json.dumps({"state": "running", "task": "v2 phase 5", "started": "2026-12-20 08:00"}))
    r = ok(tools.project_status("rover", tmp_path))
    assert "latest task on it is running, from Dec 20" in r.say and "v2 phase 5" in r.show


def test_approve_never_runs():
    r = ok(tools.approve("weekly report"))
    assert r.needs_approval


def test_status_and_thread():
    rec = Recorder((0, "Ready to approve (1):\n- Weekly report\nNeeds you (0):\nIn progress: none"))
    r = ok(tools.status(runner=rec))
    assert "1 ready" in r.say and "Weekly report" in r.show
    ok(tools.thread("pr-42", runner=rec))
    assert rec.calls == [C + ["status"], C + ["thread", "pr-42"]]


def test_failure_reply():
    r = ok(tools.status(runner=Recorder((1, "boom"))))
    assert "didn't go through" in r.say and r.show == "boom"
