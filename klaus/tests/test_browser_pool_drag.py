"""Shared browser pool, post-click settle and drag, on local fixture pages.

The browser tests skip when Playwright's Chromium is not installed.
"""

from __future__ import annotations

import threading
import time

import pytest

from klaus.workers.browser import BrowserWorker
from klaus.workers.browser_pool import tabs
from tests.test_browser import _ref, needs_chromium

pytestmark = needs_chromium

PAGES = {
    "index.html": "<h1>Home</h1><p id=out></p>"
                  "<button onclick=\"localStorage.setItem('me', Math.random())\">Save</button>",
    "poll.html": "<h1>Polling</h1><p id=out>idle</p><p id=tick></p>"
                 "<button onclick=\"setTimeout(()=>fetch('/index.html').then("
                 "()=>out.textContent='clicked'),0)\">Go</button>"
                 "<script>setInterval(()=>fetch('/index.html').then("
                 "()=>tick.textContent=Date.now()),200)</script>",
    "drag.html": """
<style>div,button,input{width:120px;height:60px;margin:10px} .z{border:1px solid}</style>
<div id=card draggable=true ondragstart="event.dataTransfer.setData('text','card')">Card</div>
<div id=bin class=z ondragover="event.preventDefault()"
 ondrop="event.preventDefault();log.textContent='dropped '+event.dataTransfer.getData('text')">
Done column</div>
<canvas id=board width=200 height=100></canvas><p id=log></p>
<div id=cart class=z>Checkout</div>
<form action=/index.html><button id=send>Send</button></form>
<form><input id=pw type=password></form>
<div class=twin>a</div><div class=twin>b</div>
<script>let a;board.onmousedown=e=>a=[e.offsetX,e.offsetY];
board.onmouseup=e=>log.textContent='moved '+a+' to '+[e.offsetX,e.offsetY]</script>""",
}


@pytest.fixture
def make(tmp_path):
    site = tmp_path / "app.test"
    site.mkdir()
    for name, body in PAGES.items():
        (site / name).write_text(f"<html><body>{body}</body></html>")
    workers = []

    def _make(path="index.html"):
        worker = BrowserWorker(["app.test"], tmp_path)
        workers.append(worker)
        worker.run("open", url=f"https://app.test/{path}")
        return worker

    yield _make
    for worker in workers:
        worker.close()
    assert tabs.tab_count == 0


def test_tabs_share_one_browser_but_not_storage(make):
    first, second = make(), make()
    assert len(tabs._browsers) == 1 and tabs.tab_count == 2
    first.run("click", ref=_ref(first.run("read"), "Save"))
    assert first._page.evaluate("localStorage.getItem('me')")
    assert second._page.evaluate("localStorage.getItem('me')") is None
    first.close()
    assert "Home" in second.run("read")          # closing one tab leaves the rest
    second.close()
    assert tabs._loop is None                    # last tab out stops the browser
    assert "Home" in make().run("read")          # and it starts again


def test_sessions_run_from_their_own_threads(make):
    workers = [make() for _ in range(6)]
    views: list[str] = []
    threads = [threading.Thread(target=lambda w=w: views.append(w.run("read"))) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(views) == 6 and all("Home" in v for v in views)


def test_dead_browser_is_replaced(make):
    worker = make()
    tabs._run(next(iter(tabs._browsers.values())).close())
    assert "Home" in worker.run("open", url="https://app.test/index.html")
    assert tabs.tab_count == 1


def test_click_on_polling_page_does_not_wait_for_network_idle(make):
    worker = make()
    worker._page.goto("https://app.test/poll.html")
    ref = _ref(worker.run("read"), "Go")
    start = time.monotonic()
    view = worker.run("click", ref=ref)
    assert time.monotonic() - start < 1.5        # networkidle took 3 s here
    assert "clicked" in view                     # but the click's own request was awaited


def test_followed_link_in_a_playbook_does_not_wait_for_network_idle(make):
    worker = make()
    start = time.monotonic()
    view = worker.run("open", url="https://app.test/poll.html", clicked=True)
    assert time.monotonic() - start < 1.5 and "Polling" in view


def test_drag_by_selector_and_by_coordinates(make):
    worker = make("drag.html")
    assert "dropped card" in worker.run("drag", source="#card", target="#bin")
    box = worker._page.query_selector("#board").bounding_box()
    view = worker.run("drag", x=box["x"] + 10, y=box["y"] + 20,
                      to_x=box["x"] + 150, to_y=box["y"] + 70)
    assert "moved 10,20 to 150,70" in view


def test_drag_keeps_the_click_and_type_refusals(make):
    worker = make("drag.html")
    with pytest.raises(PermissionError, match=r"blocked \(purchase\)"):
        worker.run("drag", source="#card", target="#cart")
    with pytest.raises(PermissionError, match="submits a form"):
        worker.run("drag", source="#send", target="#send")
    box = worker._page.query_selector("#send").bounding_box()
    x, y = box["x"] + 5, box["y"] + 5
    with pytest.raises(PermissionError, match="submits a form"):
        worker.run("drag", x=x, y=y, to_x=x + 2, to_y=y)    # a tiny drag is a click
    with pytest.raises(PermissionError, match=r"blocked \(login\)"):
        worker.run("drag", source="#card", target="#pw")
    with pytest.raises(LookupError, match="matches 2"):
        worker.run("drag", source=".twin", target="#bin")
    with pytest.raises(ValueError):
        worker.run("drag", source="#card")
    with pytest.raises(ValueError, match="outside"):
        worker.run("drag", x=1, y=1, to_x=5000, to_y=5)
    assert worker.submissions == []
    assert "URL: https://app.test/drag.html" in worker.run("read")
