"""Karen without the network or Claude: the gate, the review queue, the listener's commands and the board."""
import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import karen_gate  # noqa: E402


@pytest.fixture
def karen(tmp_path, monkeypatch):
    monkeypatch.setenv("KAREN_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CADRE_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("CADRE_PROJECTS", raising=False)
    monkeypatch.delenv("CADRE_CONFIG", raising=False)
    import board
    import council
    import now
    for m in (now, board, council):
        importlib.reload(m)
    monkeypatch.setattr(council, "RULES", str(tmp_path / "RULES.md"))
    monkeypatch.setattr(council, "push", lambda *a, **k: None)
    monkeypatch.setattr(council, "claude", lambda *a, **k: pytest.fail("Claude called without a fake"))
    return council


def says(monkeypatch, council, *verdicts):
    left = list(verdicts)
    monkeypatch.setattr(council, "claude", lambda *a, **k: left.pop(0))


@pytest.mark.parametrize("action,want", [
    ({"kind": "email", "local_time": "2027-02-02T09:30:00-05:00"}, "approve"),                      # a Tuesday
    ({"kind": "email", "local_time": "2027-02-01T09:30:00-05:00"}, "block"),                        # a Monday
    ({"kind": "email", "local_time": "2027-02-02T11:00:00-05:00"}, "block"),
    ({"kind": "email", "local_time": "2027-02-02T10:00:00-05:00", "sent_today": 10}, "block"),
    ({"kind": "email", "to": "a@example-competitor.com", "local_time": "2027-02-02T09:30:00-05:00"}, "block"),
    ({"kind": "email"}, "ask"),
    ({"kind": "jarvis", "text": "how did the trading bots do this week?"}, "approve"),
    ({"kind": "jarvis", "text": "Jarvis, sell my open positions"}, "ask"),
    ({"kind": "jarvis", "text": "turn off the trading bot"}, "ask"),
    ({"kind": "spend", "usd": 3}, "approve"), ({"kind": "spend", "usd": 6}, "ask"),
    ({"kind": "push", "leaks": 0}, "approve"), ({"kind": "push"}, "block"), ({"kind": "launch"}, "ask")])
def test_gate(action, want):
    example = json.loads((Path(__file__).parent / "rules.example.json").read_text())
    assert karen_gate.decide(action, example)[0] == want


def test_draft_is_fixed_then_approved_by_the_owner(karen, monkeypatch):
    karen.submit("report-1", "email", "Weekly report", "We grew 900%.")
    says(monkeypatch, karen, {"decision": "fix", "why": "no source for 900%", "fixed": "We grew."},
         {"decision": "approve", "why": "clean"})
    assert karen.review_items() == 1 and karen.jload(karen.READY, []) == []       # her fix is reviewed again first
    assert karen.review_items() == 1
    assert "Ready to approve (1)" in karen.status()
    assert karen.approve("report-1").startswith("Approved 1")
    out = json.loads((Path(karen.APPROVED) / "report-1.json").read_text())
    assert out["body"] == "We grew." and karen.jload(karen.READY, []) == []


def test_question_holds_the_item_until_answered(karen, monkeypatch):
    karen.submit("post-1", "post", "Launch post", "Out on Friday")
    says(monkeypatch, karen, {"decision": "ask", "why": "date", "question": "Is Friday right?"}, {"decision": "skip", "why": "no"})
    karen.review_items()
    assert karen.review_items() == 0                                              # waiting on the owner, no second call
    assert "RULES.md" in karen.answer("q1", "No, Monday")
    assert "A: No, Monday" in Path(karen.RULES).read_text() and karen.open_needs() == []
    assert karen.review_items() == 1 and not list(Path(karen.INBOX).iterdir())


def test_unusable_verdict_keeps_the_draft(karen, monkeypatch):
    karen.submit("x", "email", "X", "body")
    says(monkeypatch, karen, None)
    assert karen.review_items() == 0 and (Path(karen.INBOX) / "x.json").exists()
    with pytest.raises(ValueError):
        karen.submit("../escape", "email", "X", "body")


def test_listener_commands_need_the_pin(karen):
    karen.jsave(karen.READY, [{"id": "a", "kind": "push", "label": "A"}, {"id": "b", "kind": "push", "label": "B"}])
    assert karen.command("approve_item a", pin="1234") is None
    assert karen.command("approve_item a #1234", pin="1234") == "Approved 1: A"
    assert karen.command("skip_item b") == "Skipped b."
    assert karen.command("klaus open spotify") is None and karen.command("approve all") == "Nothing to approve."


def test_paused_build_is_asked_about_once(karen, monkeypatch, tmp_path):
    p = tmp_path / "projects" / "site" / ".build" / "pipeline.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"state": "paused", "error": "needs a login", "phase": 0, "phases": [{"title": "Deploy"}]}))
    says(monkeypatch, karen, {"action": "ask", "why": "login", "question": "Can you sign in?"})
    st = {}
    assert karen.review_builds(st) == 1 and karen.review_builds(st) == 0
    snap = karen.snapshot()
    assert snap["builds"][0]["name"] == "site" and snap["now"]["needs"][0]["what"] == "site: Can you sign in?"


def test_board_and_now(karen):
    import board
    import now
    t = board.create("fix the build", "edith", status="running")
    board.update(t["id"], "edith", "found it", status="done", cost_usd=0.2)
    assert board.get(t["id"])["status"] == "done" and any(l.startswith("Edith: fix the build") for l in board.summary())
    assert board.update("b000000", "edith", "late") is None
    now.put("karen", "Reviewing")
    now.task("docs", "running", "write the README")
    s = now.snapshot()
    assert {"generated_at", "agents", "needs", "tasks", "box"} == set(s) and s["tasks"][0]["next"] == "write the README"
    assert {a["id"]: a["state"] for a in s["agents"]}["karen"] == "running"
