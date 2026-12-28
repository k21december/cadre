"""When Cami asks the owner, and when she just runs. Plain code, no AI.

Order (first hit wins):
  1. approval     anything that submits/sends/pushes/deletes/buys (shared list in sensitive.py)
  2. login        captcha, login, password, 2FA: only the owner can do it, so the owner takes over
  3. vague        a bare "build an airplane": one narrowing question; pricing it now would be noise
  4. over_cap     estimable work whose high estimate beats the per-task cap
  5. missing_info a fact the task needs that isn't in the owner's files
  6. run
"""
import json
import re
from dataclasses import dataclass

from cami import KAREN, WORKSPACE, estimate
from cami.reply import Reply
from cami.sensitive import is_sensitive

FACT_FILES = [KAREN / "RULES.md", WORKSPACE / "GOALS.md"]   # your own files; both are optional
PROFILE = WORKSPACE / "profile.json"

_STOP = set("""a an the and or of to in on for with at by from is are was were be been am do does did
i me my you your he his she her it its we our they their this that these those what whats which who
how when where why can could would should will shall may might must have has had not no yes now
please tell about there here any some just""".split())
_LOGIN = re.compile(r"\b(captcha|log ?in|sign ?in|password|2fa|verification code)\b", re.I)
_ESTIMABLE = re.compile(r"\b(build|pipeline|agents?|phases?|cost)\b", re.I)
_VAGUE = re.compile(r"^\s*(?:please\s+)?(?:can you\s+)?(build|make|design|create)\s+(?:me\s+)?"
                    r"(?:an?|the|some)\s+([a-z]+(?:\s+[a-z]+)?)\s*[.!?]?\s*$", re.I)


@dataclass
class Decision:
    action: str               # run | ask | plan
    reason: str               # ok | approval | over_cap | missing_info | login | vague
    reply: Reply | None = None
    fact: str | None = None


def _words(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 1 and w not in _STOP]


def _same(a, b):
    # "grad" ~ "graduation", "graduation" ~ "graduating"; but not "intern" ~ "interest".
    short, long_ = sorted((a, b), key=len)
    if short == long_ or (len(short) >= 4 and long_.startswith(short)):
        return True
    n = 0
    while n < len(short) and short[n] == long_[n]:
        n += 1
    return n >= 6


def _score(keys, tokens, whole=False):
    hits = [k for k in keys if any(_same(k, t) for t in tokens)]
    # >=2 shared keywords; or a one-word question with a long (rare) word like "sponsorship"
    # ("favorite pizza topping" must not match "Favorite snack" on one word);
    # or (profile keys) every word of the key matched, so "phone" finds key "phone".
    rare = len(keys) == 1 and len(hits) == 1 and len(hits[0]) >= 7
    covered = whole and tokens and all(any(_same(k, t) for k in keys) for t in tokens)
    return len(hits) if len(hits) >= 2 or rare or covered else 0


def find_fact(question_words: str) -> str | None:
    keys = set(_words(question_words))
    best, best_score = None, 0
    for path in FACT_FILES:
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            s = _score(keys, set(_words(line)))
            if s > best_score:
                best, best_score = line.strip(" -*#\t"), s
    try:
        profile = json.loads(PROFILE.read_text())
    except (OSError, ValueError):
        profile = {}
    for key in profile if isinstance(profile, dict) else ():
        s = _score(keys, set(_words(key.replace("_", " "))), whole=True)
        if s > best_score:
            best, best_score = f"profile.json has {key}", s  # keys only, never values
    return best


def _money(e):
    lo, hi = e["low"], e["high"]
    return f"under ${hi}" if lo == 0 else f"about ${lo} to ${hi}"


def decide(text, cap_usd=5.0, kind=None, estimate_fn=estimate.estimate_text, needs=None) -> Decision:
    if is_sensitive(text):
        return Decision("ask", "approval", Reply(
            "That would send something for real, so I'll wait for your tap. Want me to go ahead?",
            needs_approval=True))
    if _LOGIN.search(text):
        return Decision("ask", "login", Reply(
            "That part needs a login or a check only you can do. "
            "I'll pause there so you can take over, then I'll pick it back up."))
    m = _VAGUE.match(text)
    if m:
        return Decision("ask", "vague", Reply(
            f"Fun one. What kind of {m.group(2).lower()} do you have in mind, and how big?"))
    if kind == "build" or _ESTIMABLE.search(text):
        e = estimate_fn(text)
        if e["high"] > cap_usd:  # per-task cap, not the estimator's own cap
            return Decision("ask", "over_cap", Reply(
                f"That looks like {_money(e)}, which is over your ${cap_usd:g} cap for this. "
                "Want me to start anyway?", show=e.get("basis", ""), needs_approval=True))
    found = []
    for need in needs or ():
        fact = find_fact(need)
        if fact is None:
            return Decision("ask", "missing_info", Reply(
                f"Quick question before I start. What should I use for your {need}?"))
        found.append(fact)
    return Decision("run", "ok", fact="; ".join(found) or None)


def plan_after_answer(original, answer) -> Reply:
    m = _VAGUE.match(original)
    thing = m.group(2).lower() if m else "this"
    scope = " ".join(re.sub(r"[^\w\s$,'-]", " ", answer).split()[:12])
    return Reply(
        f"Got it, I'll plan the {thing} as {scope}. I'll estimate the cost first and check with you if it's over the cap.",
        show=f"1. Scope: {scope}\n2. Split into phases\n3. Estimate cost from past runs\n"
             "4. Ask if over cap, then start",
        action={"plan": original, "scope": answer})
