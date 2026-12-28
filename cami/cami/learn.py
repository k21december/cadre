"""Learning: after the runner solves a new kind of request, save a tiny fast-path skill.

A skill is skills/<slug>.py with match(text)->bool and run(text, tools)->Reply, plus
tests/skills/test_<slug>.py. It is registered in skills/registry.json only if its own
test passes, so a broken skill can never reach the router.

Default generator is a template (no AI, free): the skill matches the request's key words
and replays the saved answer. A caller may pass generator= (e.g. one that asks the runner
for a smarter script); its output goes through the same test gate.
"""
import json
import re
import subprocess
import sys

from cami import ROOT
from cami.reply import Reply

SKILLS_DIR = ROOT / "skills"
TESTS_DIR = ROOT / "tests" / "skills"
_STOP = set("a an the me my i you to for of on in and or with about please can could would will "
            "what whats how is are do does it this that give tell show quick quickly minutes minute "
            "in 5 five ten 10 some".split())


def keywords(text: str) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9-]+", text.lower())
    return list(dict.fromkeys(w for w in words if w not in _STOP))[:4]


def slugify(words: list[str]) -> str:
    return "_".join(re.sub(r"\W", "", w) for w in words)[:40] or "skill"


def template(text: str, answer: Reply, slug: str) -> tuple[str, str]:
    """Return (skill source, test source). Values are embedded with repr, never formatted raw."""
    kw = keywords(text)
    skill = f'''"""Learned skill: replays a saved answer for requests like {text!r}."""
import re

from cami.reply import Reply

KEYWORDS = {kw!r}
SAY = {answer.say!r}
SHOW = {answer.show!r}


def match(text):
    words = set(re.findall(r"[a-z][a-z0-9-]+", text.lower()))
    return all(k in words for k in KEYWORDS)


def run(text, tools=None):
    return Reply(say=SAY, show=SHOW)
'''
    test = f'''from cami.style import lint_say
from skills import {slug} as s


def test_matches_original_and_not_others():
    assert s.match({text!r})
    assert not s.match("open canvas")


def test_reply_is_speakable():
    r = s.run({text!r})
    assert r.say and lint_say(r.say) == []
'''
    return skill, test


def _registry_path():
    return SKILLS_DIR / "registry.json"


def _load() -> dict:
    try:
        return json.loads(_registry_path().read_text())
    except (OSError, ValueError):
        return {"skills": []}


def learn(text: str, answer: Reply, generator=template, has_intent=None) -> Reply | None:
    """Save a skill for text. Returns a one-sentence Reply saying what was added, or None if skipped.
    has_intent(text)->bool: True when the fast path already handles it (default: router decides)."""
    if has_intent is None:
        from cami.router import route
        has_intent = lambda t: (route(t).action or {}).get("runner") is None  # noqa: E731
    kw = keywords(text)
    if not kw or has_intent(text):
        return None
    slug = slugify(kw)
    if any(s.get("name") == slug for s in _load()["skills"]):
        return None
    skill_src, test_src = generator(text, answer, slug)
    skill_path, test_path = SKILLS_DIR / f"{slug}.py", TESTS_DIR / f"test_{slug}.py"
    SKILLS_DIR.mkdir(exist_ok=True)
    TESTS_DIR.mkdir(parents=True, exist_ok=True)
    (SKILLS_DIR / "__init__.py").touch()
    skill_path.write_text(skill_src)
    test_path.write_text(test_src)
    # Its own test gates registration; PYTHONPATH=skills' parent so 'skills.<slug>' imports.
    env_root = str(SKILLS_DIR.parent)
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test_path)],
                       cwd=env_root, capture_output=True, text=True, timeout=120,
                       env={"PYTHONPATH": f"{env_root}:{ROOT}", "PATH": "/usr/bin:/bin"})
    if p.returncode != 0:
        skill_path.unlink()
        test_path.unlink()
        return None
    reg = _load()
    reg["skills"].append({"name": slug, "file": f"{slug}.py", "keywords": kw})
    _registry_path().write_text(json.dumps(reg, indent=1))
    return Reply(say=f"I added a shortcut for {' '.join(kw)}, so next time I'll answer that right away.",
                 action={"learned": slug})
