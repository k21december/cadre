"""Jarvis (Grok) pass-through: forward the owner's exact words to your Grok routine's webhook.

GROK_WEBHOOK_URL and GROK_WEBHOOK_TOKEN come from the environment, then from
SECRETS_PATH (~/.config/jarvis/secrets.env, KEY=VALUE lines) so standalone daemons
that don't inherit the env still work. The token is never put in a reply, log or exception text.

Reply shape is unknown: an automation webhook may only acknowledge ({"ok": true}, an id or a
status). parse_reply takes the first non-empty of reply/text/message/output/result/response
(one level into a nested dict), a bare JSON string, or the plain text body. If none is found it
returns ACK and ask_jarvis keeps the raw body in Reply.show so nothing is lost.
"""
import json
import os
import re
import socket
import urllib.error
import urllib.request

from dataclasses import asdict, dataclass


@dataclass
class Reply:
    say: str                       # shown or spoken to the user: 1-3 plain sentences
    show: str = ""                 # optional longer text rendered on screen
    action: dict | None = None     # e.g. {"open": url}, {"open_app": name}, {"grok": text}, {"runner": text}
    task_id: str | None = None
    needs_approval: bool = False   # True = nothing ran; waits for the owner's tap

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


# Lint for short replies: warm, short, no lists, no markdown, no jargon.
MAX_SENTENCES, MAX_WORDS = 3, 60
JARGON = {"api", "json", "regex", "subprocess", "stdout", "stderr", "pid", "pgid", "endpoint",
          "webhook", "payload", "cli", "repo", "p25", "p75", "percentile", "null", "traceback"}
_LIST = re.compile(r"^\s*([-*\u2022]|\d+[.)])\s+", re.M)
_MD = re.compile(r"(\*\*|__|`|^#+\s|\[[^\]]+\]\([^)]+\))", re.M)


def _sentences(text: str) -> list[str]:
    # Mask decimals and URLs/domains so "$2.50" or "github.com" don't count as sentence ends.
    masked = re.sub(r"(\S)\.(\S)", r"\1\2", text)
    return [s for s in re.split(r"[.!?]+(?:\s|$)", masked) if s.strip()]


def lint_say(text: str) -> list[str]:
    problems = []
    if not text.strip():
        problems.append("empty")
    if len(_sentences(text)) > MAX_SENTENCES:
        problems.append(f"more than {MAX_SENTENCES} sentences")
    if _LIST.search(text):
        problems.append("bullet or numbered list")
    if _MD.search(text):
        problems.append("markdown")
    if len(text.split()) > MAX_WORDS:
        problems.append(f"over {MAX_WORDS} words")
    words = {w.lower() for w in re.findall(r"[A-Za-z0-9]+", text)}
    bad = sorted(words & JARGON)
    if bad:
        problems.append("jargon: " + ", ".join(bad))
    return problems

SECRETS_PATH = os.path.expanduser("~/.config/jarvis/secrets.env")
FIELDS = ("reply", "text", "message", "output", "result", "response")
ACK = "Jarvis got it and is working on it."
SETUP = ("Jarvis isn't connected: add GROK_WEBHOOK_URL=<url> and GROK_WEBHOOK_TOKEN=<token> to "
         "~/.config/jarvis/secrets.env (chmod 600), or export them in the environment.")

ERROR_SAYS = {
    "auth": "Jarvis turned me away, so the token probably needs refreshing.",
    "timeout": "Jarvis didn't answer in time. We can try again in a bit.",
    "server": "Jarvis is having trouble on its side right now. I tried twice, so let's try again later.",
    "network": "I couldn't reach Jarvis from here. The connection might be down.",
    "other": "Jarvis didn't accept that request. The details are on screen.",
}


def _read_secrets(path: str) -> dict:
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export "):]
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                out[k.strip()] = v
    except OSError:
        pass
    return out


def setting(key: str) -> str | None:
    return os.environ.get(key) or _read_secrets(SECRETS_PATH).get(key) or None


def _pick(obj: dict, depth: int = 0) -> str | None:
    for k in FIELDS:
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, dict) and depth == 0:
            found = _pick(v, 1)
            if found:
                return found
    return None


def parse_reply(body: bytes, content_type: str | None = None) -> str:
    text = body.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
    except ValueError:
        return text.strip() or ACK
    if isinstance(data, str):
        return data.strip() or ACK
    if isinstance(data, dict):
        return _pick(data) or ACK
    return ACK  # numbers, lists, null: treat as an acknowledgment


def _split_sentences(text: str) -> list[str]:
    # Split only at punctuation followed by whitespace, so 2.5 and github.com stay whole.
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def _plain(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s*(#+|[-*\u2022]|\d+[.)])\s+", "", text, flags=re.M)
    text = re.sub(r"\*\*|__|`", "", text)
    return " ".join(text.split())


def _to_say(text: str) -> str:
    sents = _split_sentences(_plain(text))
    for n in (3, 2, 1):
        say = " ".join(sents[:n])
        if say and not lint_say(say):
            return say
    return "Jarvis answered, it's on screen."


def _error(kind: str, detail: str, tok: str) -> Reply:
    return Reply(say=ERROR_SAYS[kind], show=f"Jarvis error ({kind}): {detail}".replace(tok, "[redacted]"),
                 action={"grok": "error", "kind": kind})


def ask_jarvis(exact_text: str, timeout: float = 30.0, board_task: str | None = None) -> Reply:
    tok, url = setting("GROK_WEBHOOK_TOKEN"), setting("GROK_WEBHOOK_URL")
    if not tok or not url:
        return Reply(say="Jarvis isn't connected on this machine yet, so I couldn't ask. "
                         "The one-line setup step is in the readme.",
                     show=SETUP, action={"grok": "error", "kind": "not_connected"})
    body = {"text": exact_text, "source": "cadre"}
    if board_task:  # where Jarvis posts its result (Bearer BOARD_TOKEN, set up on Jarvis's side; never sent here)
        host = os.environ.get("CADRE_CALLBACK_HOST", "callback.example.com")
        body.update(board_task=board_task, callback=f"https://{host}/api/board/{board_task}/result")
    data = json.dumps(body).encode("utf-8")
    for attempt in (1, 2):
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {tok}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body, ctype = resp.read(), resp.headers.get("Content-Type", "")
            break
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt == 1:
                continue
            kind = "auth" if e.code in (401, 403) else "server" if e.code >= 500 else "other"
            return _error(kind, f"HTTP {e.code}", tok)
        except (TimeoutError, socket.timeout):
            return _error("timeout", f"no answer within {timeout:g} s", tok)
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                return _error("timeout", f"no answer within {timeout:g} s", tok)
            return _error("network", str(e.reason), tok)
    text = parse_reply(body, ctype).replace(tok, "[redacted]")  # in case the server echoes it
    raw = body.decode("utf-8", errors="replace")
    show = text if text != ACK else f"{ACK}\n\nRaw response: {raw}"
    return Reply(say=_to_say(text), show=show.replace(tok, "[redacted]"), action={"grok": "ok"})
