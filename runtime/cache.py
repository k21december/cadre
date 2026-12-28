"""Content-fingerprint response cache: an identical request is answered from disk for 0 tokens.

The key is a SHA-256 over provider, model, messages and tool schemas, so any change to
the input (including file contents a tool returned) is a miss. Only final text answers
are stored, never tool calls, so a cache hit can't trigger an action.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from telemetry.otel import default_trace_path

from .tokenomics import Cache

DEFAULT_TTL_SECONDS = 24 * 3600


def fingerprint(provider: str, model: str, messages: list[dict[str, Any]],
                tools: list[dict[str, Any]] | None = None) -> str:
    payload = json.dumps([provider, model, messages, tools or []], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ResponseCache(Cache):
    """Model replies, kept in the same on-disk store as every other cached result, with a TTL."""

    def __init__(self, directory: Path | str | None = None, ttl_seconds: int = DEFAULT_TTL_SECONDS):
        super().__init__(directory or default_trace_path().parent / "cache")
        self.ttl = ttl_seconds

    def get(self, key: str) -> dict[str, Any] | None:
        row = super().get(key)
        try:
            if row is None or time.time() - float(row["saved_at"]) > self.ttl:
                return None
            return {**row, "content": row["output"]}
        except (KeyError, TypeError, ValueError):
            return None

    def put(self, key: str, content: str, total_tokens: int) -> None:
        super().put(key, content, saved_at=time.time(), total_tokens=total_tokens)
