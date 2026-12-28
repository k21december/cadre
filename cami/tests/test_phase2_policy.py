import pytest

from cami import policy
from cami.style import lint_say


def fake(high):
    return lambda text: {"low": 1, "high": high, "cap": 35.0, "over_cap": False, "say": "", "basis": "test"}


@pytest.fixture(autouse=True)
def facts(tmp_path, monkeypatch):
    d = tmp_path / "DECISIONS.md"
    d.write_text("# Rules\n- Sponsorship of events: No.\n- Office hours start 9 AM.\n- Favorite snack: Parle-G.\n")
    p = tmp_path / "profile.json"
    p.write_text('{"phone": "SECRETVALUE", "plan": "SECRETPLAN"}')
    monkeypatch.setattr(policy, "FACT_FILES", [d, tmp_path / "missing.md"])
    monkeypatch.setattr(policy, "PROFILE", p)


def said(dec):
    assert dec.reply is not None
    assert lint_say(dec.reply.say) == [], dec.reply.say
    return dec.reply.say


def test_over_cap_asks_with_per_task_cap():
    d = policy.decide("run the airplane build with 4 parallel agents", cap_usd=5, estimate_fn=fake(12))
    assert (d.action, d.reason) == ("ask", "over_cap") and d.reply.needs_approval
    s = said(d)
    assert "$12" in s and "$5" in s
    assert policy.decide("run the airplane build with 4 parallel agents", cap_usd=5,
                         estimate_fn=fake(3)).action == "run"


def test_non_estimable_text_skips_estimator():
    def boom(text):
        raise AssertionError("should not estimate")
    assert policy.decide("teach me LBOs in 5 minutes", estimate_fn=boom).action == "run"


@pytest.mark.parametrize("text", ["send the email to Bob", "push the branch",
                                  "delete the old drafts", "buy the board"])
def test_world_changing_asks_approval(text):
    d = policy.decide(text, estimate_fn=fake(0))
    assert (d.action, d.reason) == ("ask", "approval") and d.reply.needs_approval
    said(d)


def test_read_about_send_queue_runs():
    d = policy.decide("what's going on with send queue", estimate_fn=fake(0))
    assert d.reason != "approval" and d.action == "run"


def test_known_fact_does_not_ask():
    d = policy.decide("fill the event sponsorship question", estimate_fn=fake(0), needs=["sponsorship"])
    assert d.action == "run" and "Sponsorship" in d.fact


def test_unknown_fact_asks_one_question():
    d = policy.decide("fill the form", estimate_fn=fake(0), needs=["favorite pizza topping"])
    assert (d.action, d.reason) == ("ask", "missing_info")
    assert said(d).count("?") == 1 and not d.reply.needs_approval


def test_vague_build_asks_one_question_then_plans():
    d = policy.decide("build an airplane", estimate_fn=fake(100))
    assert (d.action, d.reason) == ("ask", "vague")
    assert said(d).count("?") == 1 and "airplane" in d.reply.say
    r = policy.plan_after_answer("build an airplane", "a small foam RC glider, about 1 meter")
    assert lint_say(r.say) == [], r.say
    assert "airplane" in r.say and "cost" in r.say and r.show.count("\n") >= 2


def test_detailed_build_is_not_vague():
    d = policy.decide("draft a schematic for a 2-channel motor driver", estimate_fn=fake(1))
    assert d.reason != "vague"


@pytest.mark.parametrize("text", ["solve the captcha on the form", "log in to Canvas",
                                  "it wants a verification code"])
def test_login_asks_takeover(text):
    d = policy.decide(text, estimate_fn=fake(0))
    assert (d.action, d.reason) == ("ask", "login")
    assert "take over" in said(d)


def test_profile_keys_only():
    f = policy.find_fact("phone number")
    assert f == "profile.json has phone" and "SECRETVALUE" not in f
    d = policy.decide("fill the form", estimate_fn=fake(0), needs=["phone"])
    assert d.action == "run" and "SECRETVALUE" not in d.fact


def test_weak_match_is_none():
    assert policy.find_fact("the and of") is None
    assert policy.find_fact("start") is None  # one short keyword is not enough
