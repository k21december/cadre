"""
Tickets worker for Klaus: a small support-ticket queue in a JSON file.

STATUS: functional (needs KLAUS_TICKETS_FILE)

The example of a worker with a read, a draft and a gated outward action. The
file is a list of ``{"id", "subject", "customer", "body"}``; replies are
written back into it, so there is no account or network to set up.

Actions:
    search       - Find tickets whose text contains every word of a query.
    draft_reply  - Put a reply together. Nothing is stored or sent.
    send_reply   - confirm=false returns a preview; confirm=true stores the
                   reply on the ticket. Scopes write + external, so the agent
                   asks the owner first either way.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from klaus.core.coerce import coerce_bool
from klaus.core.config import config
from klaus.core.schema import BOOL, STR, args, with_scopes
from klaus.workers.base import Worker


def _load() -> tuple[Path, list[dict[str, Any]]]:
    raw = config.get("KLAUS_TICKETS_FILE")
    if not raw or not Path(raw).is_file():
        # NotImplementedError is the agent's "unavailable" status, not a crash.
        raise NotImplementedError("KLAUS_TICKETS_FILE is not set to a ticket file")
    return Path(raw), json.loads(Path(raw).read_text(encoding="utf-8"))


def _find(tickets: list[dict[str, Any]], ticket_id: str) -> dict[str, Any]:
    for ticket in tickets:
        if ticket["id"] == ticket_id:
            return ticket
    raise ValueError(f"no ticket {ticket_id!r}")


class TicketsWorker(Worker):
    name = "tickets"
    version = "1"

    def health(self) -> dict[str, str]:
        try:
            _load()
        except NotImplementedError as exc:
            return {"status": "unavailable", "detail": str(exc)}
        return {"status": "ok", "detail": "Ready."}

    def describe(self) -> dict[str, str]:
        return {
            "search": "Search support tickets. Returns a JSON list of tickets. Parameters: query (str).",
            "draft_reply": (
                "Draft a reply to one ticket. Draft only, nothing is sent. "
                "Parameters: ticket_id (str), text (str)."
            ),
            "send_reply": (
                "Send a reply to one ticket. confirm=false (default) returns a preview only. "
                "Parameters: ticket_id (str), text (str), confirm (bool)."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        return with_scopes(
            {
                "search": args(("query",), query=STR),
                "draft_reply": args(("ticket_id", "text"), ticket_id=STR, text=STR),
                "send_reply": args(("ticket_id", "text"), ticket_id=STR, text=STR, confirm=BOOL),
            },
            {"search": ("read",), "draft_reply": ("read",), "send_reply": ("write", "external")},
        )

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        path, tickets = _load()
        if action == "search":
            words = str(kwargs["query"]).lower().split()
            return json.dumps([t for t in tickets if all(w in json.dumps(t).lower() for w in words)])
        ticket = _find(tickets, str(kwargs["ticket_id"]))
        reply = f"To: {ticket['customer']}\nRe: {ticket['subject']}\n\n{kwargs['text']}"
        if action == "draft_reply":
            return f"DRAFT (not sent)\n{reply}"
        if not coerce_bool(kwargs.get("confirm", False)):
            return f"PREVIEW (not sent; confirm=true sends it)\n{reply}"
        ticket.setdefault("replies", []).append(str(kwargs["text"]))
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(tickets, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return f"Sent.\n{reply}"


worker = TicketsWorker()
