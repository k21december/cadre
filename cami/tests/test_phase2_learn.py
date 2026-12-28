"""Learning: a solved research request becomes a tested skill the router then uses without the runner."""
import json

import pytest

from cami import learn, router, tasks, tools
from cami.reply import Reply
from cami.style import lint_say

ASK = "teach me LBOs in 5 minutes"
ANSWER = Reply(say="An LBO is buying a company mostly with borrowed money, then paying the debt down from its cash.",
               show="Full LBO lesson ...")


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(learn, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(learn, "TESTS_DIR", tmp_path / "tests" / "skills")
    monkeypatch.setattr(router, "SKILLS", tmp_path / "skills" / "registry.json")
    monkeypatch.setattr(tasks, "default", tasks.Registry(tmp_path / "rt"))
    monkeypatch.setattr(tools, "RUN", lambda *a, **k: pytest.fail("real bot runner called"))


def test_learn_creates_tested_skill_and_router_uses_it(tmp_path):
    assert router.route(ASK).action == {"runner": ASK}          # new kind: no fast path yet
    added = learn.learn(ASK, ANSWER)
    assert added and lint_say(added.say) == [] and "lbos" in added.say
    reg = json.loads((tmp_path / "skills" / "registry.json").read_text())
    assert reg["skills"][0]["file"] == "teach_lbos.py"
    assert (tmp_path / "tests" / "skills" / "test_teach_lbos.py").exists()
    r = router.handle(ASK, run_task=lambda *a, **k: pytest.fail("runner called"),
                      decide=lambda *a, **k: pytest.fail("policy called for a skill"))
    assert r.say == ANSWER.say and r.action == {"skill": "teach_lbos"}
    assert router.route("open canvas").action == {"open": "https://canvas.example.edu"}


def test_failing_skill_test_is_not_registered(tmp_path):
    bad = lambda text, ans, slug: ("def match(t): return True\ndef run(t, tools=None): return None\n",
                                   "def test_x():\n    assert False\n")
    assert learn.learn(ASK, ANSWER, generator=bad) is None
    assert not (tmp_path / "skills" / "registry.json").exists()
    assert not (tmp_path / "skills" / "teach_lbos.py").exists()
    assert router.route(ASK).action == {"runner": ASK}


def test_known_intent_is_not_learned():
    assert learn.learn("open canvas", ANSWER) is None


def test_handle_learns_after_successful_research_run():
    class Decision:
        action, reply = "run", None

    def fake_run(text, cap_usd, on_progress, kind):
        tid = tasks.default.create(text, "runner")
        tasks.default.finish(tid, "done")
        return Reply(say=ANSWER.say, show=ANSWER.show, task_id=tid)
    r = router.handle(ASK, run_task=fake_run, decide=lambda *a, **k: Decision())
    assert "shortcut" in r.say and lint_say(r.say) == []
    again = router.handle(ASK, run_task=lambda *a, **k: pytest.fail("runner called twice"))
    assert again.action == {"skill": "teach_lbos"}
