"""POST /api/act: the HUD voice session's one tool. Fake handle + fake publisher: no claude, no network."""
import http.client
import json
import threading

import pytest

from cami import api
from cami.reply import Reply
from cami.tasks import Registry

PW = "correct horse battery"


class Fake:
    def __init__(self):
        self.calls, self.published, self.done = [], [], threading.Event()

    def handle(self, text, on_progress=None):
        self.calls.append(text)
        on_progress("Reading your rover logs.")
        return Reply(say="The IMU drifts because the gyro bias isn't calibrated.")

    def publish(self, r):
        self.published.append(r)
        if len(self.published) == 2:
            self.done.set()


@pytest.fixture
def env(tmp_path):
    pass_file = tmp_path / "home" / "api.pass"
    api.set_password(PW, pass_file)
    fake = Fake()
    s = api.Server("127.0.0.1", 0, Registry(tmp_path / "rt"), pass_file, handle=fake.handle, publish=fake.publish)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s, fake
    s.shutdown()
    s.server_close()


def call(s, path, raw=None, headers=None, method="POST"):
    c = http.client.HTTPConnection("127.0.0.1", s.server_address[1], timeout=10)
    c.request(method, path, body=raw, headers=headers or {})
    r = c.getresponse()
    data = json.loads(r.read())
    c.close()
    return r.status, data


def auth(s):
    _, d = call(s, "/api/login", json.dumps({"password": PW}))
    return {"Authorization": "Bearer " + d["token"]}


def act(s, text, h):
    return call(s, "/api/act", json.dumps({"text": text}), h)


def test_needs_auth(env):
    s, fake = env
    assert call(s, "/api/act", json.dumps({"text": "open canvas"})) == (401, {"error": "sign in first"})
    assert call(s, "/api/act", json.dumps({"text": "x"}), {"Authorization": "Bearer nope"})[0] == 401
    assert fake.calls == []


@pytest.mark.parametrize("raw", [None, b"", b"{not json", b"[1]", b'{"text": 5}', b'{"text": "   "}',
                                 b"{}", json.dumps({"text": "a" * 501}).encode(),
                                 json.dumps({"text": "a", "pad": "x" * 5000}).encode()])
def test_bad_bodies(env, raw):
    s, fake = env
    code, d = call(s, "/api/act", raw, auth(s))
    assert code == 400 and isinstance(d["error"], str)
    assert fake.calls == [] and fake.published == []


def test_fast_path_sync(env):
    s, fake = env
    code, d = act(s, "  open canvas ", auth(s))
    assert code == 200 and d["cami"] == 1
    assert d["say"] == "Opening Canvas." and d["action"] == {"open": "https://canvas.example.edu"}
    assert fake.calls == [] and fake.published == []


def test_runner_job_says_on_it_then_publishes_later(env):
    s, fake = env
    code, d = act(s, "figure out why my rover IMU drifts", auth(s))
    assert code == 200 and d["say"] == "On it. I'll tell you when it's done." and not d["needs_approval"]
    assert fake.done.wait(5)
    assert fake.calls == ["figure out why my rover IMU drifts"]
    assert [r.say for r in fake.published] == ["Reading your rover logs.",
                                               "The IMU drifts because the gyro bias isn't calibrated."]


@pytest.mark.parametrize("text", ["submit my report", "send the email to Bob", "approve item 42"])
def test_sensitive_waits_for_tap(env, text):
    s, fake = env
    code, d = act(s, text, auth(s))
    assert code == 200 and d["needs_approval"] is True and not d["action"]
    assert fake.calls == [] and fake.published == []
