"""Phase 4 daemon: a fake local ntfy, never the real one; handle() is injected so nothing spends money."""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from cami import daemon
from cami.reply import Reply

ROOT = Path(__file__).resolve().parent.parent
PIN, TOPIC = "7q9z", "test-ok-abc"
COUNCIL_FORMS = ["approve all", "approve_item r1", "skip_item r1", "answer q1 yes", "ask hi"]


class FakeNtfy:
    """Each GET /<topic>/json pops the next list of messages, sends them, then closes (a drop).
    When the list runs out, the connection is held open quietly, like a live ntfy stream."""

    def __init__(self, connections):
        self.connections, self.posts, self.gets, self.done = list(connections), [], 0, threading.Event()
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.gets += 1
                self.send_response(200)
                self.end_headers()
                if not fake.connections:
                    fake.done.wait(30)
                    return
                for m in fake.connections.pop(0):
                    self.wfile.write((json.dumps({"event": "message", "message": m}) + "\n").encode())
                self.wfile.flush()

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.posts.append((self.path, json.loads(body)))
                self.send_response(200)
                self.end_headers()

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.done.set()
        self.srv.shutdown()


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"approve_topic": TOPIC, "council_pin": PIN}))
    monkeypatch.setenv("CAMI_BOTS_CONFIG", str(p))
    return p


def run_daemon(monkeypatch, connections, n_posts, handle=None):
    fake = FakeNtfy(connections)
    monkeypatch.setenv("CAMI_NTFY_BASE", fake.base)
    stop = threading.Event()
    threading.Thread(target=daemon.run, kwargs=dict(handle=handle, stop=stop, backoff_start=0.05),
                     daemon=True).start()
    end = time.time() + 15
    while len(fake.posts) < n_posts and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.3)                                   # room for any unexpected extra publish
    stop.set()
    fake.close()
    return fake


def council_branch(cmd):
    """Copy of karen/council.py command()'s first words, returning which branch fires."""
    for p in ("approve ", "approve_item ", "skip_item ", "answer ", "ask "):
        if cmd.startswith(p):
            return p.strip()
    return None


def test_council_and_cami_never_both_answer():
    assert council_branch("cami open canvas") is None
    for form in COUNCIL_FORMS:
        assert council_branch(form) is not None, form
        assert daemon.cami_text(f"{form} #{PIN}", PIN) is None, form
    assert daemon.cami_text(f"cami open canvas #{PIN}", PIN) == "open canvas"
    assert daemon.cami_text(f"Cami open canvas #{PIN}", PIN) == "open canvas"


def test_ignores_council_forms(cfg, monkeypatch):
    # the trailing cami message is a sentinel: it proves every council form before it was read and skipped
    msgs = [f"{f} #{PIN}" for f in COUNCIL_FORMS] + [f"cami open canvas #{PIN}"]
    fake = run_daemon(monkeypatch, [msgs], 1)
    assert [p[1]["say"] for p in fake.posts] == ["Opening Canvas."]


def test_pin_required(cfg, monkeypatch):
    msgs = ["cami open canvas", "cami open canvas #9999", f"cami open canvas #{PIN}"]
    fake = run_daemon(monkeypatch, [msgs], 1)
    assert len(fake.posts) == 1


def test_reply_shape(cfg, monkeypatch):
    fake = run_daemon(monkeypatch, [[f"cami open canvas #{PIN}"]], 1)
    path, body = fake.posts[0]
    assert path == f"/{TOPIC}-reply"
    assert set(body) == {"cami", "say", "show", "action", "task_id", "needs_approval"}
    assert body["cami"] == 1 and body["action"] == {"open": "https://canvas.example.edu"}


def test_runner_path_order(cfg, monkeypatch):
    def handle(text, on_progress=None):
        assert text == "explain why the sky is blue"
        on_progress("Reading a couple of sources now.")
        return Reply(say="Sunlight scatters off air, and blue scatters most.", task_id="t1")

    fake = run_daemon(monkeypatch, [[f"cami explain why the sky is blue #{PIN}"]], 3, handle=handle)
    assert [p[1]["say"] for p in fake.posts] == ["On it.", "Reading a couple of sources now.",
                                                 "Sunlight scatters off air, and blue scatters most."]
    assert fake.posts[-1][1]["task_id"] == "t1"


def test_reconnects_after_drop(cfg, monkeypatch):
    fake = run_daemon(monkeypatch, [[], [f"cami open canvas #{PIN}"]], 1)
    assert fake.gets >= 2 and len(fake.posts) == 1


def test_no_topic_yet_never_creates_it(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    p.write_text("{}")
    monkeypatch.setenv("CAMI_BOTS_CONFIG", str(p))
    stop = threading.Event()
    t = threading.Thread(target=daemon.run, kwargs=dict(stop=stop, backoff_start=0.05), daemon=True)
    t.start()
    time.sleep(0.3)
    stop.set()
    t.join(5)
    assert p.read_text() == "{}"


def test_script_under_empty_env(cfg, tmp_path):
    rt = tmp_path / "rt"
    env = ["env", "-i", f"HOME={os.environ['HOME']}", "PATH=/usr/bin:/bin", "CAMI_NTFY_BASE=http://127.0.0.1:9",
           f"CAMI_BOTS_CONFIG={cfg}", f"CAMI_RUNTIME_DIR={rt}"]
    sh = str(ROOT / "scripts" / "cami-daemon.sh")

    def call(cmd):
        return subprocess.run(env + [sh, cmd], capture_output=True, text=True, timeout=30)

    try:
        assert call("start").returncode == 0
        s = call("status")
        assert s.returncode == 0 and "running" in s.stdout
        time.sleep(1)
    finally:
        assert call("stop").returncode == 0
    s = call("status")
    assert s.returncode == 3 and "stopped" in s.stdout
    log = (rt / "logs" / "daemon.log").read_text()
    assert "started" in log and "reconnecting" in log
    assert TOPIC not in log and PIN not in log
