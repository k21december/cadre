"""Drag steps in learned workflows: always gated, replayed without a model. Offline."""
from __future__ import annotations

from runtime import learned
from telemetry.otel import Tracer
from tests.test_v2_learned import Scripted

HOME = "https://board.test/"
PROMPT = "move the card to done on the board"
BY_SELECTOR = {"source": "#card", "target": "#done"}
BY_POINT = {"x": 10, "y": 20, "to_x": 150, "to_y": 70}


class Board:
    def __init__(self):
        self.here, self.dragged = "", []

    def open(self, url):
        self.here = url

    def url(self):
        return self.here

    def elements(self):
        return []

    def text(self, ref=None):
        return "Board updated" if self.dragged else "Board"

    def drag(self, **spec):
        self.dragged.append(spec)


def run(tmp_path, spec, approve):
    driver, store = Board(), learned.Store(tmp_path / "learned")
    result = learned.learn(
        PROMPT, driver=driver,
        provider=Scripted(("drag", spec), ("finish", {"answer": "ok", "proof": "Board updated"})),
        domains=["board.test"], start_url=HOME, store=store, approve=approve,
        tracer=Tracer(trace_file=tmp_path / "t.jsonl"))
    return result, driver, store


def replay(tmp_path, store, name, approve):
    driver = Board()
    result = learned.replay(store.load(name), driver=driver, approve=approve,
                            tracer=Tracer(trace_file=tmp_path / "t.jsonl"))
    return result, driver


def test_drag_is_learned_and_needs_a_yes_every_run(tmp_path):
    for i, spec in enumerate((BY_SELECTOR, BY_POINT)):
        first, driver, store = run(tmp_path / str(i), spec, lambda _: True)
        assert first.status == "done", first.output
        assert driver.dragged == [spec]
        again, driver = replay(tmp_path / str(i), store, first.workflow, lambda _: True)
        assert (again.status, again.tokens, driver.dragged) == ("done", 0, [spec]), again.output
        for approve in (None, lambda _: False):
            held, driver = replay(tmp_path / str(i), store, first.workflow, approve)
            assert held.status == "waiting-approval" and driver.dragged == []


def test_refused_drag_never_happens(tmp_path):
    result, driver, _ = run(tmp_path, BY_SELECTOR, None)
    assert result.status == "waiting-approval" and driver.dragged == []
