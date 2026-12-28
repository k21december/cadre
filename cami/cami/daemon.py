"""Always-on listener: reads the HUD's ntfy topic (same one karen/council.py listens on), answers only `cami ...` messages.

Karen's listener ignores anything not starting with approve/approve_item/skip_item/answer/ask, and this
ignores anything not starting with "cami ", so the two never answer the same message.
CLI: python -m cami.daemon run
"""
import json
import os
import sys
import threading
import time
import urllib.request
from dataclasses import asdict
from pathlib import Path

from . import CONFIG, RUNTIME, router
from .reply import Reply


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} cami-daemon: {msg}", file=sys.stderr, flush=True)


def load_config() -> dict:
    try:
        return json.loads(Path(os.environ.get("CAMI_BOTS_CONFIG", CONFIG)).read_text())
    except Exception:
        return {}


def cami_text(raw_msg: str, pin: str) -> str | None:
    """Same PIN rule as council.listen, then keep only 'cami <text>'. Returns <text> or None."""
    msg = (raw_msg or "").strip()
    if pin:
        if not msg.endswith(" #" + pin):
            return None
        msg = msg[: -len(" #" + pin)].strip()
    if not msg.lower().startswith("cami "):
        return None
    return msg[5:].strip() or None


def payload(r: Reply) -> dict:
    return {"cami": 1, **asdict(r)}


def process(text: str, publish, handle=None) -> threading.Thread | None:
    """Fast path replies at once; runner/grok jobs say 'On it.' then stream progress from a worker thread."""
    handle = handle or router.handle
    try:
        r = router.route(text)
    except Exception as e:
        log(f"route failed: {type(e).__name__}")
        publish(Reply(say="Sorry, something went wrong on my side. Try that again in a moment."))
        return None
    if not {"runner", "grok", "browser", "karen"} & set(r.action or {}):
        publish(r)
        return None
    publish(Reply(say="On it."))

    def work():
        try:
            # A progress line can be a full Reply (e.g. Edith's board task id for the Ask page's live status card).
            final = handle(text, on_progress=lambda line: publish(line if isinstance(line, Reply) else Reply(say=str(line))))
        except Exception as e:
            log(f"task failed: {type(e).__name__}")
            final = Reply(say="Sorry, that one failed partway. You can ask me to try it again.")
        publish(final)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


def http_publish(base: str, topic: str):
    def publish(r: Reply) -> None:
        try:
            req = urllib.request.Request(f"{base}/{topic}-reply", data=json.dumps(payload(r)).encode(), method="POST")
            urllib.request.urlopen(req, timeout=15).close()
        except Exception as e:
            log(f"publish failed: {type(e).__name__}")
    return publish


def run(handle=None, publish=None, stop: threading.Event | None = None,
        backoff_start: float = 1.0, backoff_max: float = 60.0) -> None:
    """Listen forever (or until `stop` is set). publish=None posts to {base}/{topic}-reply."""
    base = (os.environ.get("CAMI_NTFY_BASE") or os.environ.get("CAMI_NTFY_URL") or "https://ntfy.sh").rstrip("/")
    stop, delay = stop or threading.Event(), backoff_start
    while not stop.is_set():
        topic = load_config().get("approve_topic")
        if not topic:                       # Karen creates it; we only ever read it
            log("no topic yet")
        else:
            try:
                with urllib.request.urlopen(f"{base}/{topic}/json", timeout=120) as resp:
                    log("connected")
                    delay = backoff_start
                    pub = publish or http_publish(base, topic)
                    for raw in resp:
                        if stop.is_set():
                            return
                        try:
                            ev = json.loads(raw.decode())
                        except Exception:
                            continue
                        if ev.get("event") != "message":
                            continue
                        text = cami_text(ev.get("message") or "", str(load_config().get("council_pin") or ""))
                        if text is None:
                            continue
                        log(f"cami: {text[:60]}")
                        process(text, pub, handle)
                log("stream closed")
            except Exception as e:
                log(f"connection error: {type(e).__name__}")
        log(f"reconnecting in {delay:g}s")
        stop.wait(delay)
        delay = min(delay * 2, backoff_max)


def main(argv: list[str]) -> int:
    if argv[:1] != ["run"]:
        print("usage: python -m cami.daemon run", file=sys.stderr)
        return 2
    rt = Path(os.environ.get("CAMI_RUNTIME_DIR") or RUNTIME)
    rt.mkdir(parents=True, exist_ok=True)
    (rt / "daemon.pid").write_text(str(os.getpid()))
    log("started")
    run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
