"""Content-fingerprint response cache: an identical request is answered from disk for 0 tokens.

The key is a SHA-256 over provider, model, messages and tool schemas, so any change to
the input (including file contents a tool returned) is a miss. Only final text answers
are stored, never tool calls, so a cache hit can't trigger an action.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from telemetry.otel import default_trace_path

DEFAULT_TTL_SECONDS = 24 * 3600


def fingerprint(provider: str, model: str, messages: list[dict[str, Any]],
                tools: list[dict[str, Any]] | None = None) -> str:
    payload = json.dumps([provider, model, messages, tools or []], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ResponseCache:
    def __init__(self, directory: Path | str | None = None, ttl_seconds: int = DEFAULT_TTL_SECONDS):
        self.dir = Path(directory) if directory else default_trace_path().parent / "cache"
        self.ttl = ttl_seconds

    def get(self, key: str) -> dict[str, Any] | None:
        try:
            row = json.loads((self.dir / f"{key}.json").read_text(encoding="utf-8"))
            if time.time() - float(row["saved_at"]) > self.ttl:
                return None
            return row
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, key: str, content: str, total_tokens: int) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        target = self.dir / f"{key}.json"
        tmp = target.with_suffix(f".{os.getpid()}.tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps({"saved_at": time.time(), "content": content,
                                   "total_tokens": total_tokens}), encoding="utf-8")
        os.replace(tmp, target)
