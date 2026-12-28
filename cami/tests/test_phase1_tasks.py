import json
import multiprocessing
import subprocess

from cami.style import lint_say
from cami.tasks import Registry


def test_create_update_finish_history(tmp_path):
    r = Registry(tmp_path)
    a = r.create("teach me LBOs", "claude")
    r.update(a, step="searching", cost=0.123456, log_line="hello")
    t = r.get(a)
    assert t["step"] == "searching" and t["cost"] == 0.1235 and t["log"] == ["hello"]
    for i in range(30):
        r.update(a, log_line=str(i))
    assert len(r.get(a)["log"]) == 20 and r.get(a)["log"][-1] == "29"
    b = r.create("second", "fast")
    assert [t["id"] for t in r.list_running()] == [a, b]
    r.finish(a)
    r.finish(b, "failed")
    assert r.list_running() == []
    assert [t["id"] for t in r.history()] == [b, a]
    assert r.history(1)[0]["status"] == "failed"


def test_stop_kills_process_group(tmp_path):
    r = Registry(tmp_path)
    p = subprocess.Popen(["sleep", "60"], start_new_session=True)
    tid = r.create("sleep", "shell", pid=p.pid)
    assert r.get(tid)["pgid"] == p.pid
    assert r.stop(tid)["status"] == "stopped"
    assert p.wait(timeout=5) != 0
    r2 = r.create("gone", "shell", pid=None)
    assert r.stop(r2)["status"] == "stopped"  # no pgid: just marked


def test_persistence_and_events(tmp_path):
    r = Registry(tmp_path)
    tid = r.create("persist me", "fast")
    r.update(tid, step="x")
    r.finish(tid)
    assert Registry(tmp_path).get(tid)["status"] == "done"
    events = [json.loads(l)["event"] for l in (tmp_path / "tasks.jsonl").read_text().splitlines()]
    assert events == ["create", "update", "done"]


def _worker(root, n):
    r = Registry(root)
    for i in range(n):
        tid = r.create(f"job {i}", "fast")
        r.update(tid, cost=i)


def test_concurrent_writes_lose_nothing(tmp_path):
    procs = [multiprocessing.Process(target=_worker, args=(tmp_path, 20)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
        assert p.exitcode == 0
    assert len(Registry(tmp_path).list_running()) == 40
    assert len((tmp_path / "tasks.jsonl").read_text().splitlines()) == 80


def test_summary_say_passes_lint(tmp_path):
    r = Registry(tmp_path)
    says = [r.summary_say()]
    tid = r.create("draft a schematic for a two channel motor driver with current sensing and fault pins", "claude")
    r.update(tid, step="placing parts", cost=1.5)
    says.append(r.summary_say())
    r.create("teach me LBOs in five minutes", "claude")
    r.create("check rover v2", "fast")
    says.append(r.summary_say())
    assert says[0] == "I'm not working on anything right now."
    assert "$1.50" in says[1] and "3 things" in says[2]
    for s in says:
        assert lint_say(s) == [], (s, lint_say(s))
