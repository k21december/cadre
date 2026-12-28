"""Cami's link to the shared bot-to-bot task board (karen/board.py) and Karen's gate.

The board lives in karen/data. When tests swap tasks.default for a tmp Registry, the board follows it
into the same tmp folder, so a test can never write to the real board.
"""
import importlib
import sys

from . import KAREN, tasks

_REAL = tasks.default


def mod():
    if str(KAREN) not in sys.path:
        sys.path.insert(0, str(KAREN))
    b = importlib.import_module("board")
    d = tasks.default.root if tasks.default is not _REAL else None
    base = str(d) if d else b.DATA
    b.BOARD, b.LOG, b.LOCK = f"{base}/board.json", f"{base}/board.jsonl", f"{base}/board.lock"
    return b


def now():
    """karen/now.py: what every agent is doing, what waits on the owner, box health (the HUD's Now page)."""
    mod()
    return importlib.import_module("now")


def gate(action: dict, task_id: str | None = None) -> dict:
    mod()  # same board redirect for the gate's event log
    return importlib.import_module("karen_gate").karen_gate(action, task_id=task_id)


def selftest():
    """python -m cami.board: board routing, Karen's gate and the API callback, all in a tmp folder, no network."""
    import json
    import os
    import tempfile
    import threading
    import urllib.request
    from pathlib import Path

    from . import api, router
    from .reply import Reply
    real = tasks.default
    with tempfile.TemporaryDirectory() as d:
        tasks.default = tasks.Registry(Path(d))
        try:
            b = mod()
            assert b.BOARD.startswith(d)
            r = router.handle("have Edith fix the noVNC connection", run_task=lambda *a, **k: 1 / 0, edith_run=False)
            t = b.get(r.action["board"])
            assert (t["owner"], t["status"]) == ("edith", "queued"), t
            fake = lambda text, board_task=None: Reply(say="ok", show='Raw response: {"success":true,"runUuid":"u-1"}',
                                                       action={"grok": "ok"})
            r = router._to_jarvis("ask Jarvis how the traders did this week", fake, True)
            t = b.get(r.action["board"])
            assert (t["owner"], t["status"], t["inputs"]["runUuid"]) == ("jarvis", "running", "u-1"), t
            assert any(e["who"] == "karen" and e["what"].startswith("approve") for e in t["events"])
            r = router._to_jarvis("Jarvis, sell my open positions", lambda *a, **k: 1 / 0, True)
            assert r.needs_approval and b.get(r.action["board"])["status"] == "waiting-you"
            assert any(l.startswith("Edith: have Edith fix") for l in b.summary())
            assert "Edith" in router.route("what's everyone doing?").say
            # API: the board token can post a result; anything else is refused.
            os.environ["BOARD_TOKEN"] = "selftest-token"
            srv = api.Server("127.0.0.1", 0, tasks.default, Path(d) / "pass")
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{srv.server_address[1]}/api/board/{r.action['board']}/result"

            def post(tok):
                req = urllib.request.Request(url, data=json.dumps({"result": "held", "status": "failed"}).encode(),
                                             method="POST", headers={"Authorization": f"Bearer {tok}",
                                                                     "Content-Type": "application/json"})
                try:
                    return urllib.request.urlopen(req, timeout=5).status
                except urllib.error.HTTPError as e:
                    return e.code
            assert post("wrong") == 401 and post("selftest-token") == 200
            assert b.get(r.action["board"])["status"] == "failed"
            # /api/now: same sign-in as the board, and the shape the HUD reads.
            api.set_password("selftest", Path(d) / "pass")
            base = url.split("/api/")[0]
            try:
                urllib.request.urlopen(base + "/api/now", timeout=5)
                raise AssertionError("/api/now answered without sign-in")
            except urllib.error.HTTPError as e:
                assert e.code == 401, e.code
            login = urllib.request.Request(base + "/api/login", data=json.dumps({"password": "selftest"}).encode())
            tok = json.load(urllib.request.urlopen(login, timeout=5))["token"]
            r = urllib.request.Request(base + "/api/now", headers={"Authorization": f"Bearer {tok}"})
            assert {"generated_at", "agents", "needs", "tasks", "box"} == set(json.load(urllib.request.urlopen(r, timeout=5)))
            srv.shutdown()
        finally:
            os.environ.pop("BOARD_TOKEN", None)
            tasks.default = real
    print("cami.board selftest ok")


if __name__ == "__main__":
    selftest()
