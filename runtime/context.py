"""Context slicing and compaction, so a model call carries only what it needs."""
from __future__ import annotations

import re
from typing import Any

CHARS_PER_TOKEN = 4  # rough estimate, used only for budgets and "saved" figures


def estimate_tokens(text: str) -> int:
    return (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


def slice_text(text: str, max_chars: int = 6000, keywords: tuple[str, ...] = ()) -> str:
    """Fit text into max_chars: keep the opening, lines matching keywords, then the ending."""
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    pattern = re.compile("|".join(map(re.escape, keywords)), re.I) if keywords else None
    keep: set[int] = set()
    used = 0

    def take(indexes, limit: int) -> None:
        nonlocal used
        for i in indexes:
            if i in keep:
                continue
            if used + len(lines[i]) + 1 > limit:
                break
            keep.add(i)
            used += len(lines[i]) + 1

    budget = max(0, max_chars - 200)  # room for the omission markers
    take(range(len(lines)), budget * 4 // 10)
    if pattern:
        take((i for i, line in enumerate(lines) if pattern.search(line)), budget * 8 // 10)
    take(reversed(range(len(lines))), budget)
    if not keep:  # one huge line
        return text[:max_chars]
    out, previous = [], -1
    for i in sorted(keep):
        if i > previous + 1:
            out.append(f"[... {i - previous - 1} lines omitted ...]")
        out.append(lines[i])
        previous = i
    if previous < len(lines) - 1:
        out.append(f"[... {len(lines) - 1 - previous} lines omitted ...]")
    return "\n".join(out)[:max_chars]


def compact_messages(messages: list[dict[str, Any]], max_chars: int = 12000,
                     stub_chars: int = 300) -> list[dict[str, Any]]:
    """Shorten older tool results once the conversation is over budget; the latest stays whole."""
    total = sum(len(str(m.get("content") or "")) for m in messages)
    tool_indexes = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    out = list(messages)
    for i in tool_indexes[:-1]:
        if total <= max_chars:
            break
        content = str(out[i].get("content") or "")
        if len(content) > stub_chars:
            short = content[:stub_chars] + " [compacted]"
            total -= len(content) - len(short)
            out[i] = {**out[i], "content": short}
    return out
