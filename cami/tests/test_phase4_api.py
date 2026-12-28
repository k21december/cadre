import http.client
import json
import os
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cami import api
from cami.tasks import Registry

PW = "correct horse battery"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def srv(tmp_path):
    pass_file = tmp_path / "home" / "api.pass"
    api.set_password(PW, pass_file)
    s = api.Server("127.0.0.1", 0, Registry(tmp_path / "rt"), pass_file)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def call(s, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", s.server_address[1], timeout=10)
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
    r = c.getresponse()
    data = r.read()
    c.close()
    try:
        data = json.loads(data)
    except ValueError:
        data = data.decode()
    return r, data


def login(s):
    r, d = call(s, "POST", "/api/login", {"password": PW})
    assert r.status == 200 and d["ok"]
    return r, d["token"]


def bearer(s):
    return {"Authorization": "Bearer " + login(s)[1]}


PROTECTED = [("GET", "/api/tasks"), ("GET", "/api/tasks/stream"), ("POST", "/api/tasks/abc/stop"),
             ("POST", "/api/browser/takeover"), ("POST", "/api/browser/handback"), ("POST", "/api/approve/abc")]


def test_auth_required_and_login(srv, tmp_path):
    for method, path in PROTECTED:
        r, d = call(srv, method, path)
        assert r.status == 401 and d == {"error": "sign in first"}, path
        r, _ = call(srv, method, path, headers={"Authorization": "Bearer nope", "Cookie": "cami_session=nope"})
        assert r.status == 401, path
    r, token = login(srv)
    cookie = r.getheader("Set-Cookie")
    assert f"cami_session={token}" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert call(srv, "GET", "/api/tasks", headers={"Cookie": f"cami_session={token}"})[0].status == 200
    assert call(srv, "GET", "/api/tasks", headers={"Authorization": f"Bearer {token}"})[0].status == 200
    pf = srv.pass_file
    assert stat.S_IMODE(pf.stat().st_mode) == 0o600 and stat.S_IMODE(pf.parent.stat().st_mode) == 0o700
    assert PW not in pf.read_text() and PW.encode().hex() not in pf.read_text()


def test_rate_limit(srv):
    for _ in range(5):
        assert call(srv, "POST", "/api/login", {"password": "wrong"})[0].status == 401
    r, d = call(srv, "POST", "/api/login", {"password": "wrong"})
    assert r.status == 429
    assert call(srv, "POST", "/api/login", {"password": PW})[0].status == 429  # rest of the window


def test_stop_kills_process_group(srv):
    child = subprocess.Popen(["sleep", "300"], start_new_session=True)
    tid = srv.registry.create("sleepy job", "shell", pid=child.pid)
    r, d = call(srv, "POST", f"/api/tasks/{tid}/stop", headers=bearer(srv))
    assert r.status == 200 and d["task"]["status"] == "stopped" and "pgid" not in d["task"]
    assert child.wait(timeout=5) != 0
    assert call(srv, "POST", "/api/tasks/nosuch/stop", headers=bearer(srv))[0].status == 404


def test_tasks_shape(srv):
    reg = srv.registry
    a = reg.create("teach me LBOs", "claude", pid=os.getpid())
    b = reg.create("old one", "fast")
    reg.finish(b)
    r, d = call(srv, "GET", "/api/tasks", headers=bearer(srv))
    assert [t["id"] for t in d["running"]] == [a] and [t["id"] for t in d["history"]] == [b]
    assert "pid" not in d["running"][0] and d["browser"] is None and d["live_url"].startswith("http://127.0.0.1:")


def test_stream_emits_on_change(srv):
    tid = srv.registry.create("watch me", "claude")
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
    c.request("GET", "/api/tasks/stream", headers=bearer(srv))
    r = c.getresponse()
    assert r.status == 200 and r.getheader("Content-Type").startswith("text/event-stream")

    def event():
        lines = []
        while (line := r.fp.readline().decode().rstrip("\n")) != "" or not lines:
            if line and not line.startswith(":"):
                lines.append(line)
        assert lines[0] == "event: tasks"
        return json.loads(lines[1][len("data: "):])

    assert event()["running"][0]["step"] == "starting"
    srv.registry.update(tid, step="reading the filings")
    t0 = time.monotonic()
    assert event()["running"][0]["step"] == "reading the filings"
    assert time.monotonic() - t0 < 3
    c.close()


def test_takeover_handback(srv):
    h = bearer(srv)
    assert call(srv, "POST", "/api/browser/takeover", headers=h)[0].status == 409
    assert call(srv, "POST", "/api/browser/handback", headers=h)[1] == {"error": "Nothing is using the browser right now."}
    tid = srv.registry.create("open canvas", "browser")
    srv.registry.claim_browser(tid)
    r, d = call(srv, "POST", "/api/browser/takeover", headers=h)
    assert r.status == 200 and srv.registry.get(tid)["mode"] == "human"
    assert call(srv, "GET", "/api/tasks", headers=h)[1]["browser"] == {"task_id": tid, "goal": "open canvas", "mode": "human"}
    call(srv, "POST", "/api/browser/handback", headers=h)
    assert srv.registry.get(tid)["mode"] == "cami"


def test_approve(srv):
    tid = srv.registry.create("send the form", "browser")
    assert call(srv, "POST", f"/api/approve/{tid}", headers=bearer(srv))[0].status == 409  # nothing pending
    srv.registry.ask_approval(tid, "Click Submit form")
    assert call(srv, "POST", f"/api/approve/{tid}")[0].status == 401
    r, d = call(srv, "POST", f"/api/approve/{tid}", headers=bearer(srv))
    assert r.status == 200 and d["task"]["approval"] == "approved"
    assert call(srv, "POST", f"/api/approve/{tid}", headers=bearer(srv))[0].status == 409


def test_cookie_post_needs_same_origin(srv):
    tid = srv.registry.create("x", "fast")
    srv.registry.ask_approval(tid, "send")
    ck = {"Cookie": f"cami_session={login(srv)[1]}"}
    r, _ = call(srv, "POST", f"/api/approve/{tid}", headers={**ck, "Origin": "http://evil.example"})
    assert r.status == 403 and srv.registry.get(tid)["approval"] == "pending"
    r, _ = call(srv, "POST", f"/api/approve/{tid}", headers={**ck, "Origin": srv.origin})
    assert r.status == 200


def test_pages(srv):
    r, body = call(srv, "GET", "/m")
    assert r.status == 200 and 'id="login"' in body and 'type="password"' in body
    assert "frame-ancestors 'none'" in r.getheader("Content-Security-Policy") and "NONCE" not in body
    tid = srv.registry.create("<script>alert(1)</script>", "browser")
    srv.registry.claim_browser(tid)
    r, body = call(srv, "GET", "/live", headers=bearer(srv))
    assert r.status == 200 and "&lt;script&gt;alert(1)&lt;/script&gt;" in body and "<script>" not in body
    assert f"Browser owned by task {tid}" in body
    r, body = call(srv, "GET", "/live")
    assert "Browser owned" not in body and "vnc.html" in body
    assert call(srv, "GET", "/nope")[0].status == 404


def test_refuses_public_host(tmp_path):
    for host in ("0.0.0.0", "::"):
        with pytest.raises(SystemExit):
            api.Server(host, 0, Registry(tmp_path), tmp_path / "p")


def test_serve_never_binds_publicly(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "HOME": str(tmp_path), "CAMI_HOME": str(tmp_path / ".cami"), "CAMI_API_PORT": str(port)}
    p = subprocess.Popen([sys.executable, "-m", "cami.api", "serve"], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    try:
        addrs = []
        for _ in range(50):
            out = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True, timeout=5).stdout
            addrs = [cols[3].rsplit(":", 1)[0] for cols in map(str.split, out.splitlines())
                     if cols[3].rsplit(":", 1)[1] == str(port)]
            if addrs:
                break
            time.sleep(0.1)
        assert addrs, "server never started"
        assert all(a == "127.0.0.1" or a.startswith("100.") for a in addrs), addrs
        # no password file in this fresh CAMI_HOME: every API call is refused
        c = http.client.HTTPConnection(addrs[0], port, timeout=5)   # the Tailscale IP when Tailscale is up
        c.request("POST", "/api/login", body=json.dumps({"password": PW}))
        assert c.getresponse().status == 401
    finally:
        p.kill()
        p.wait(timeout=5)
