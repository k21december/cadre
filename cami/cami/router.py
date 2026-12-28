"""route(text) -> Reply. Rules only, no AI. Order matters and is the design:
1 sensitive guard, 2 Jarvis/Grok, 3 fast path, 4 learned skills, 5 vague-and-big, 6 runner.
route() only decides (cheap, no AI, testable); handle() carries the decision out: Grok, policy gate, runner, learning."""
import importlib.util
import json
import re

from . import ROOT, board, estimate, nicknames, tasks, tools
from .reply import Reply
from .sensitive import is_sensitive, sensitive_word
from .style import lint_say

SKILLS = ROOT / "skills" / "registry.json"

_JARVIS = re.compile(r"^\s*(hey\s+|ok\s+)?jarvis\b|\bask\s+jarvis\b|\btrading\s+bots?\b|\btraders?\b|\bgrok\b"
                     r"|\bx\s+search\b|\bsearch\s+(on\s+)?(x|twitter)\b|\bon\s+twitter\b", re.I)
_OPEN = re.compile(r"^\s*(?:please\s+|can you\s+)?(?:open|launch|go to|pull up)\s+(?:up\s+)?(.+?)[.!?]*$", re.I)
_PROJECT = re.compile(r"(?:what'?s|what is)\s+(?:going on|happening|up|the status)\s+(?:with|on)\s+(.+?)[.?!]*$"
                      r"|^\s*how'?s\s+(.+?)\s+going[.?!]*$|^\s*status\s+of\s+(.+?)[.?!]*$", re.I)
_THREAD = re.compile(r"\bthread\s+(?:for\s+)?#?([\w-]+)\s*[.?!]*$", re.I)
_WORKING = re.compile(r"what\s+are\s+you\s+(?:working\s+on|doing)|what'?s\s+running", re.I)
_EVERYONE = re.compile(r"what'?s\s+(?:every(?:one|body)|all\s+the\s+bots)\s+(?:doing|up\s+to)|"
                       r"^\s*what(?:'?s|\s+is)\s+(?:going\s+on|happening)\s*[?.!]*$|who'?s\s+doing\s+what", re.I)
_COST = re.compile(r"\bhow\s+much\b.*\b(cost|spend|be)\b|\bhow\s+much\s+(to|for|would)\b|\bcost\s+estimate\b", re.I)
_STATUS = re.compile(r"^\s*(?:overall\s+)?status\s*[.?!]*$|^\s*how\s+is\s+everything", re.I)
# A bare 'build/make/design an X' with no detail is too big to start blind.
# Plain questions go to Karen (council.py ask: cheap, status-aware); build/fix/debug work still goes to the runner.
_QUESTION = re.compile(r"\?\s*$|^\s*(what|how|why|when|who|which|is|are|do|does|did|can|should|any)\b", re.I)
_WORK = re.compile(r"\b(build|fix|debug|repair|install|deploy|refactor|implement|write\s+code|patch|set\s*up)\b", re.I)
_VAGUE = re.compile(r"^\s*(?:build|make|design|create)\s+(?:me\s+)?(?:an?\s+|the\s+)?([a-z][\w-]*(?:\s[a-z][\w-]*)?)\s*[.!]*$", re.I)


def _approval_question(text: str) -> Reply:
    word = sensitive_word(text) or "do"
    return Reply(say=f"That would {word} something for real, so I'll wait for your tap. Want me to go ahead?",
                 show=text, needs_approval=True)


def _open(target: str) -> Reply:
    r = nicknames.resolve(target, context=target)
    if r["kind"] == "site":
        learned = " I'll remember that one." if r.get("learned") else ""
        return Reply(say=f"Opening {r['name']}.{learned}", action={"open": r["url"]})
    if r["kind"] == "app":
        return Reply(say=f"Opening {r['name']}.", action={"open_app": r["app"]})
    if r["kind"] == "ambiguous":
        a, b = r["candidates"][:2]
        return Reply(say=f"Did you mean {a} or {b}?", show=", ".join(r["candidates"]))
    return Reply(say=f"I'm not sure what {target} is. Can you give me the website?")


def _load_skill(entry: dict):
    """Import a learned skill file by path (skills live next to registry.json, not on sys.path)."""
    path = SKILLS.parent / entry["file"]
    spec = importlib.util.spec_from_file_location(f"cami_skill_{entry['name']}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _skill(text: str) -> Reply | None:
    """Learned fast-path skills. Phase 1 entries: {name, pattern}; phase 2 (cami/learn.py): {name, file}."""
    try:
        skills = json.loads(SKILLS.read_text()).get("skills", [])
    except (OSError, ValueError):
        return None
    for s in skills:
        if "file" in s:
            try:
                mod = _load_skill(s)
                if mod.match(text):
                    r = mod.run(text, tools)
                    r.action = {"skill": s["name"]}
                    return r
            except Exception:  # a broken skill must never break routing; the runner still answers
                continue
        elif re.search(s["pattern"], text, re.I):
            return Reply(say=f"On it, using {s['name']}.", action={"skill": s["name"]})
    return None


def route(text: str, runner=None) -> Reply:
    """runner: injectable bot-CLI runner (tests pass tools.Recorder); default runs for real."""
    text, run = text.strip(), runner or tools.RUN
    if is_sensitive(text):                                     # 1 never executed directly
        if sensitive_word(text) == "approve":
            return tools.approve(text)                         # Cami queues it; the owner taps
        return _approval_question(text)
    if _JARVIS.search(text):                                   # 2 exact words go to Grok (phase 2 sends them)
        return Reply(say="Asking Jarvis now.", action={"grok": text})
    if m := _OPEN.match(text):                                 # 3 fast path
        return _open(m.group(1))
    if m := _PROJECT.search(text):
        return tools.project_status(next(g for g in m.groups() if g))
    if _STATUS.match(text):
        return tools.task_status(runner=run)
    if m := _THREAD.search(text):
        return tools.thread(m.group(1), runner=run)
    if _EVERYONE.search(text):                               # the bot-to-bot board, plain code
        lines = board.mod().summary()
        busy = [l for l in lines if not l.endswith(": idle")]
        say = " ".join(l.split(" (")[0] + "." for l in busy[:2]) or "Everyone's idle right now."
        return Reply(say=say, show="\n".join(lines))
    if _WORKING.search(text):
        return Reply(say=tasks.default.summary_say())
    if _COST.search(text):
        e = estimate.estimate_text(text)
        return Reply(say=e["say"], show=f"Range ${e['low']}-${e['high']}, cap ${e['cap']:g}, basis: {e['basis']}",
                     needs_approval=e["over_cap"])
    if r := _skill(text):                                      # 4 learned skills
        return r
    if m := _VAGUE.match(text):                                # 5 one narrowing question
        thing = m.group(1)
        return Reply(say=f"Happy to plan that. What should the {thing} do, and how big or how much should it cost?")
    if _QUESTION.search(text) and not _WORK.search(text):      # 6 a plain question: Karen answers cheaply
        return Reply(say="Let me check.", action={"karen": text})
    return Reply(say="On it.", action={"runner": text})        # 7 claude -p in phase 2


def handle(text: str, runner=None, on_progress=None, cap_usd: float = 5.0,
           ask_jarvis=None, run_task=None, decide=None, learn=None, edith_run=None) -> Reply:
    """Decide with route(), then act. Every engine is injectable so tests never spend money."""
    from . import grok, learn as learn_mod, policy, runner as runner_mod  # lazy: learn imports router
    ask_jarvis, run_task = ask_jarvis or grok.ask_jarvis, run_task or runner_mod.run_task
    decide, learn = decide or policy.decide, learn or learn_mod.learn
    r = route(text, runner=runner)
    action = r.action or {}
    if "grok" in action:
        return _to_jarvis(action["grok"], ask_jarvis, ask_jarvis is grok.ask_jarvis)
    if "karen" in action:
        return tools.karen_ask(action["karen"], runner=runner or tools.RUN)
    if "runner" not in action:
        return r
    d = decide(text, cap_usd=cap_usd)
    if d.action != "run":
        return d.reply                              # a question for the owner; nothing ran
    kind = runner_mod.guess_kind(text)
    if kind == "estimate":
        e = estimate.estimate_text(text)
        return Reply(say=e["say"], needs_approval=e["over_cap"])
    if kind in EDITH_KINDS:
        from . import edith
        run_edith = None if edith_run is False else (edith_run or edith.run)   # False = only queue it on the board
        return to_edith(text, kind, cap_usd=cap_usd, on_progress=on_progress, run_task=run_edith)
    b = board.mod()
    bt = b.create(text, "cami", status="running", inputs={"kind": kind}, what=f"Cami started a {kind} job")
    reply = run_task(text, cap_usd=cap_usd, on_progress=on_progress, kind=kind)
    task = tasks.default.get(reply.task_id) if reply.task_id else None
    b.update(bt["id"], "cami", reply.say, status="done" if task and task["status"] == "done" else "failed",
             cost_usd=round(float((task or {}).get("cost") or 0), 4))
    # Only research answers are safe to replay later; a debug or build answer goes stale.
    if kind == "research" and task and task["status"] == "done":
        added = learn(text, reply, has_intent=lambda t: False)
        if added:
            reply.show = f"{reply.show}\n\n{added.say}".strip()
            if not lint_say(f"{reply.say} {added.say}"):
                reply.say = f"{reply.say} {added.say}"
    return reply


EDITH_KINDS = ("debug", "build")   # build/fix/system work is Edith's (Claude Code on the box)
_RUN_UUID = re.compile(r'"runUuid"\s*:\s*"([^"]+)"')


def _to_jarvis(text: str, ask_jarvis, real: bool) -> Reply:
    """Every instruction to Jarvis is a board task and goes through Karen's gate first."""
    b = board.mod()
    bt = b.create(text, "jarvis", inputs={"text": text}, what="Cami got a request for Jarvis")
    g = board.gate({"kind": "jarvis", "text": text}, task_id=bt["id"])
    if g["decision"] != "approve":
        b.update(bt["id"], "karen", status="waiting-you" if g["decision"] == "ask" else "blocked")
        return Reply(say="That one could trade or change a bot, so I'll wait for your OK before I pass it to Jarvis.",
                     show=f"Karen: {g['decision']} ({g['why']})", needs_approval=True, action={"board": bt["id"]})
    # The real sender also gets the board id so Jarvis can post its result back; test fakes take just the text.
    r = ask_jarvis(text, board_task=bt["id"]) if real else ask_jarvis(text)
    ok = (r.action or {}).get("grok") == "ok"
    run = _RUN_UUID.search(r.show or "")
    b.update(bt["id"], "jarvis", f"webhook accepted{' run ' + run[1] if run else ''}" if ok else r.say,
             status="running" if ok else "failed", inputs={"text": text, "runUuid": run[1] if run else None})
    r.action = {**(r.action or {}), "board": bt["id"]}
    return r


def to_edith(text: str, kind: str, cap_usd: float = 5.0, on_progress=None, run_task=None) -> Reply:
    """Build/fix/system work goes on the board for Edith, then runs as her claude -p job (cami/edith.py)."""
    b = board.mod()
    bt = b.create(text, "edith", inputs={"kind": kind, "cap_usd": cap_usd}, what=f"Cami handed a {kind} job to Edith")
    if run_task is None:
        return Reply(say="I've queued that for Edith. You can watch it on the board.", show=f"Board task {bt['id']}",
                     action={"board": bt["id"]})
    if on_progress:
        on_progress(Reply(say="Edith is on it. You can watch her progress here.", action={"board": bt["id"]}))
    return run_task(bt["id"], text, kind=kind, cap_usd=cap_usd, on_progress=on_progress)
