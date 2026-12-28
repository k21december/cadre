import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "dume"), str(ROOT / "jarvis")]
import bus as bus_module  # noqa: E402
import dume  # noqa: E402


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(dume, "ENV", tmp_path / "none.env")
    for key in (*dume.KEYS, "NVIDIA_API_KEY"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body))
            if self.path.startswith("/redirect"):
                self.send_response(307)
                self.send_header("Location", "/v1/chat/completions")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"content": "<think>x</think>routine"}}]}).encode())

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()


def configure(monkeypatch, base, key=""):
    monkeypatch.setenv("DUME_BASE_URL", base)
    monkeypatch.setenv("DUME_MODEL", "test-model")
    monkeypatch.setenv("DUME_API_KEY", key)


def test_offline_is_labelled():
    assert dume.ask("the build failed").startswith("OFFLINE")


def test_endpoint(monkeypatch, server):
    url, seen = server
    configure(monkeypatch, url + "/v1", "test-key")
    assert dume.ask("label this") == "routine"
    assert seen[0][:2] == ("/v1/chat/completions", "Bearer test-key")


def test_redirect_is_refused(monkeypatch, server):
    url, seen = server
    configure(monkeypatch, url + "/redirect", "test-key")
    assert dume.main(["label this"]) == 1
    assert len(seen) == 1


def test_plain_http_is_refused_off_localhost(monkeypatch):
    configure(monkeypatch, "http://example.com/v1")
    with pytest.raises(ValueError):
        dume.settings()


def test_nvidia_key_goes_to_nvidia_only(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-test")
    assert dume.settings()["base"] == dume.NVIDIA_URL
    monkeypatch.setenv("DUME_BASE_URL", "https://example.com/v1")
    monkeypatch.setenv("DUME_MODEL", "m")
    assert dume.settings()["key"] == ""


def test_bus_records_offline(monkeypatch, tmp_path):
    monkeypatch.setattr(bus_module.subprocess, "run", lambda *a, **k: bus_module.subprocess.CompletedProcess(a, 0, dume.offline("x"), ""))
    bus = bus_module.Bus(tmp_path)
    bus.add("dume", "sort these")
    assert bus.run()[0]["status"] == "offline"


def test_priority_order_and_build_gate(monkeypatch, tmp_path):
    bus = bus_module.Bus(tmp_path)
    ran = []

    def fake(cmd, **kwargs):
        ran.append(cmd[-1])
        if cmd[-1] == "urgent lookup":
            bus.add("klaus", "arrived mid-run", priority="high")
        return bus_module.subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(bus_module.subprocess, "run", fake)
    bus.add("edith", "low build", priority="low")
    bus.add("klaus", "urgent lookup", priority="high")
    bus.run(start_builds=True)
    assert ran == ["urgent lookup"]  # the build waits for the new high-priority task
    bus.run(start_builds=True)
    assert ran[1:] == ["arrived mid-run", "low build"]
