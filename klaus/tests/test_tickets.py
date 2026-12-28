"""The example tickets worker: search, draft, and a send that is gated twice."""

from __future__ import annotations

import json

import pytest

from klaus.core.schema import scopes_of
from klaus.workers.tickets import worker


@pytest.fixture
def queue(tmp_path, monkeypatch):
    path = tmp_path / "tickets.json"
    path.write_text(json.dumps([
        {"id": "t-1", "subject": "Refund", "customer": "Initech", "body": "charged twice"},
        {"id": "t-2", "subject": "Login", "customer": "Globex", "body": "locked out"},
    ]))
    monkeypatch.setenv("KLAUS_TICKETS_FILE", str(path))
    return path


def test_search_matches_every_word(queue) -> None:
    assert [t["id"] for t in json.loads(worker.run("search", query="REFUND twice"))] == ["t-1"]
    assert json.loads(worker.run("search", query="refund locked")) == []


@pytest.mark.parametrize("kwargs", [{}, {"confirm": False}, {"confirm": "false"}])
def test_send_without_confirm_changes_nothing(queue, kwargs) -> None:
    before = queue.read_text()
    assert "not sent" in worker.run("send_reply", ticket_id="t-1", text="Done", **kwargs)
    assert "not sent" in worker.run("draft_reply", ticket_id="t-1", text="Done")
    assert queue.read_text() == before


def test_confirmed_send_is_stored_and_needs_approval_scopes(queue) -> None:
    assert worker.run("send_reply", ticket_id="t-1", text="Done", confirm=True).startswith("Sent.")
    assert json.loads(queue.read_text())[0]["replies"] == ["Done"]
    assert scopes_of(worker.schemas()["send_reply"]) == {"write", "external"}


def test_unknown_ticket_and_missing_file(queue, monkeypatch) -> None:
    with pytest.raises(ValueError, match="t-9"):
        worker.run("draft_reply", ticket_id="t-9", text="x")
    monkeypatch.setenv("KLAUS_TICKETS_FILE", "")
    assert worker.health()["status"] == "unavailable"
    with pytest.raises(NotImplementedError):
        worker.run("search", query="x")
