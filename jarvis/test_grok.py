"""Jarvis pass-through against a local fake webhook. Real tokens and the real URL are never used."""
import dataclasses
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cami import grok
from cami.style import lint_say

TOKEN = "test-token-xyz-123"


class Fake:
    """Queue of (status, body, content_type, delay) responses; records every request."""

    def __init__(self):
        self.requests, self.responses = [], []

    def queue(self, status=200, body=b'{"reply": "All good."}', ctype="application/json", delay=0.0):
        self.responses.append((status, body, ctype, delay))


@pytest.fixture
def fake(monkeypatch):
    state = Fake()

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            state.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
            status, out, ctype, delay = state.responses.pop(0) if state.responses else (200, b"{}", "application/json", 0)
            time.sleep(delay)
            try:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            except OSError:
                pass  # client gave up (timeout test)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("GROK_WEBHOOK_URL", f"http://127.0.0.1:{srv.server_address[1]}/hook")
    yield state
    srv.shutdown()
    srv.server_close()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.delenv("GROK_WEBHOOK_TOKEN", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(grok, "SECRETS_PATH", str(tmp_path / "secrets.env"))
    return tmp_path


def fields(r):
    return json.dumps(dataclasses.asdict(r), ensure_ascii=False)


def check(r):
    assert lint_say(r.say) == [], (r.say, lint_say(r.say))
    assert TOKEN not in fields(r)


def test_exact_text_forwarded(fake, monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    text = "  Jarvis,   how are the trading bots doing?!  é 中文 🚀 $2.50 \t\n"
    fake.queue()
    r = grok.ask_jarvis(text)
    check(r)
    assert len(fake.requests) == 1
    req = fake.requests[0]
    assert req["path"] == "/hook"
    sent = json.loads(req["body"])
    assert sent == {"text": text, "source": "cami"}
    assert req["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert req["headers"]["Content-Type"] == "application/json"
    assert r.action == {"grok": "ok"} and r.say == "All good."


def test_token_order(monkeypatch, isolated):
    token = lambda: grok.setting("GROK_WEBHOOK_TOKEN")
    assert token() is None
    (isolated / "secrets.env").write_text("# c\n\nexport GROK_WEBHOOK_TOKEN='from-file'\n")
    assert token() == "from-file"
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", "grok")
    assert token() == "grok"


def test_secrets_file_used_in_request(fake, isolated):
    (isolated / "secrets.env").write_text(f'export GROK_WEBHOOK_TOKEN="{TOKEN}"\n')
    check(grok.ask_jarvis("Jarvis, hi"))
    assert fake.requests[0]["headers"]["Authorization"] == f"Bearer {TOKEN}"


def test_missing_token_no_request(fake):
    r = grok.ask_jarvis("Jarvis, hi")
    check(r)
    assert "isn't connected" in r.say and "secrets.env" in r.show
    assert fake.requests == []


@pytest.mark.parametrize("status,kind", [(401, "auth"), (403, "auth"), (404, "other")])
def test_client_errors(fake, monkeypatch, status, kind):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    fake.queue(status, b"nope")
    r = grok.ask_jarvis("x")
    check(r)
    assert r.action == {"grok": "error", "kind": kind}
    assert len(fake.requests) == 1


def test_retry_once_on_5xx(fake, monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    fake.queue(500, b"boom")
    fake.queue(200, b'{"text": "Recovered."}')
    r = grok.ask_jarvis("x")
    check(r)
    assert r.say == "Recovered." and len(fake.requests) == 2


def test_5xx_twice_is_server(fake, monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    fake.queue(500, b"boom")
    fake.queue(502, b"boom")
    fake.queue(200)
    r = grok.ask_jarvis("x")
    check(r)
    assert r.action == {"grok": "error", "kind": "server"} and len(fake.requests) == 2


def test_timeout(fake, monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    fake.queue(delay=1.0)
    r = grok.ask_jarvis("x", timeout=0.3)
    check(r)
    assert r.action == {"grok": "error", "kind": "timeout"} and len(fake.requests) == 1


def test_network_error(monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    monkeypatch.setenv("GROK_WEBHOOK_URL", "http://127.0.0.1:1/hook")  # nothing listens on port 1
    r = grok.ask_jarvis("x", timeout=2)
    check(r)
    assert r.action == {"grok": "error", "kind": "network"}


@pytest.mark.parametrize("body,want", [
    (b'{"reply": "R"}', "R"),
    (b'{"reply": "", "text": "T"}', "T"),
    (b'{"message": "M"}', "M"),
    (b'{"result": {"output": "nested"}}', "nested"),
    (b'"just a string"', "just a string"),
    (b"plain text body", "plain text body"),
    (b'{"ok": true}', grok.ACK),
    (b'{"id": "abc", "status": "queued"}', grok.ACK),
    (b"", grok.ACK),
])
def test_parse_reply(body, want):
    assert grok.parse_reply(body, "application/json") == want


def test_ack_keeps_raw_body(fake, monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    fake.queue(200, b'{"id": "run-42", "status": "queued"}')
    r = grok.ask_jarvis("x")
    check(r)
    assert r.say == grok.ACK and "run-42" in r.show


def test_long_reply_trimmed(fake, monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    long = ("**Trading bots** are up 2.5% today on github.com data. The BTC bot made $12.40. "
            "The ETH bot is flat. The SOL bot paused overnight. Nothing needs you.\n- detail one\n- detail two")
    fake.queue(200, json.dumps({"reply": long}).encode(), "application/json")
    r = grok.ask_jarvis("Jarvis, how are the trading bots doing?")
    check(r)
    assert r.say == "Trading bots are up 2.5% today on github.com data. The BTC bot made $12.40. The ETH bot is flat."
    assert r.show == long


def test_jargon_reply_falls_back(fake, monkeypatch):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    fake.queue(200, b'{"reply": "The api endpoint returned json."}')
    r = grok.ask_jarvis("x")
    check(r)
    assert r.say == "Jarvis answered, it's on screen."


def test_token_never_leaks(fake, monkeypatch, caplog, capsys):
    monkeypatch.setenv("GROK_WEBHOOK_TOKEN", TOKEN)
    caplog.set_level(logging.DEBUG)
    fake.queue(200, json.dumps({"reply": f"Echo {TOKEN}."}).encode())
    fake.queue(401, TOKEN.encode())
    fake.queue(500, TOKEN.encode())
    fake.queue(500, TOKEN.encode())
    for _ in range(3):
        check(grok.ask_jarvis("x"))
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err + caplog.text
