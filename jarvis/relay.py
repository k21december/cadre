"""Jarvis forwards the owner's iMessage texts here (POST /api/relay, Bearer BOARD_TOKEN). Short text-friendly answers,
every message logged on the task board. Relayed text can ASK for things but never START anything: a job, a browser
task or a Jarvis send is parked on the board for the owner to OK in the HUD (a forwarded text is untrusted input).
Nothing is sent to Grok from here; the reply goes back in the HTTP response."""
import re

from . import board, router, tools

MAX_IN, MAX_OUT = 500, 280
HELD = "Got it. That needs a job, so I put it on the board. OK it in the HUD and I'll start."


def short(say: str, show: str = "") -> str:
    """Plain text for a text message: no markdown, at most two sentences, at most MAX_OUT characters."""
    t = " ".join(f"{say} {show if len(say) < 40 else ''}".split())
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)          # [label](url) -> label
    t = re.sub(r"[`*_#>|]+", "", t).strip()
    s = " ".join(re.split(r"(?<=[.!?])\s+", t)[:2])
    return s if len(s) <= MAX_OUT else s[:MAX_OUT - 1].rstrip() + "…"


def handle(text, source="imessage") -> dict:
    text = " ".join(str(text or "").split())[:MAX_IN]
    if not text:
        return {"reply": "I didn't get any text.", "task": None}
    b = board.mod()
    t = b.create(f"{source}: {text[:60]}", "cami", inputs={"source": source, "text": text}, status="running",
                 who="jarvis", what=f"relayed {source} text")
    try:
        r = router.route(text)
        act = r.action or {}
        if {"runner", "grok", "browser", "board"} & set(act):
            if "runner" in act and re.search(r"\?\s*$|^(what|how|why|when|who|which|is|are|do|does|did|can)\b", text, re.I) \
                    and not re.search(r"\b(build|fix|debug|create|make)\b", text, re.I):
                r = tools.karen_ask(text) if hasattr(tools, "karen_ask") else r   # cheap read-only answer
                reply, status = short(r.say, r.show), "done"
            else:
                reply, status = HELD, "waiting-you"
        else:
            reply, status = short(r.say, r.show), "done"
    except Exception as e:
        reply, status = "Sorry, I couldn't answer that one.", "failed"
        b.update(t["id"], "cami", f"error: {type(e).__name__}")
    b.update(t["id"], "cami", f"replied: {reply[:200]}", status=status, result=reply)
    return {"reply": reply, "task": t["id"]}


def selftest():
    assert short("**Done.** See [the board](http://x). More. Even more.") == "Done. See the board."
    assert len(short("a" * 900)) <= MAX_OUT
    import tempfile
    from pathlib import Path

    from . import tasks
    real = tasks.default
    with tempfile.TemporaryDirectory() as d:
        tasks.default = tasks.Registry(Path(d))
        try:
            held = handle("have Edith fix the noVNC connection")
            assert held["reply"] == HELD and board.mod().get(held["task"])["status"] == "waiting-you"
            ok = handle("open spotify")
            assert board.mod().get(ok["task"])["status"] == "done" and len(ok["reply"]) <= MAX_OUT
            assert handle("   ")["task"] is None
        finally:
            tasks.default = real
    print("relay selftest ok")


if __name__ == "__main__":
    selftest()
