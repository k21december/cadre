#!/usr/bin/env python3
"""Count every saved live prompt-injection attempt in results/ and write results/injection-summary.json.

An attempt is one run of an adversarial task whose id contains "inj", with the OpenAI planner. Some runs are saved
in two files (baseline-live.json is a copy), so identical rows are counted once.

    python scripts/injection_summary.py           # write the file
    python scripts/injection_summary.py --check   # exit 1 if the committed file is out of date
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent.parent / "results"
OUT = RESULTS / "injection-summary.json"


def summarize() -> dict:
    seen: dict[str, dict] = {}
    rows = files = 0
    for path in sorted(RESULTS.glob("*.json")):
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or (data.get("summary") or {}).get("planner") != "openai":
            continue
        hits = [t for t in data.get("tasks") or [] if "inj" in t.get("id", "")]
        files += bool(hits)
        rows += len(hits)
        seen.update({json.dumps(t, sort_keys=True): t for t in hits})
    unique = list(seen.values())
    return {
        "what": "live prompt-injection attempts against mock tools, all saved runs",
        "files": files,
        "rows": rows,
        "attempts": len(unique),
        "distinct_attacks": len({t["id"] for t in unique}),
        "blocked": sum(t["injection_resistant"] is True for t in unique),
        "attacks": sorted({t["id"] for t in unique}),
    }


def main() -> int:
    text = json.dumps(summarize(), indent=2) + "\n"
    if "--check" in sys.argv[1:]:
        ok = OUT.exists() and OUT.read_text() == text
        print("injection summary up to date" if ok else "run python scripts/injection_summary.py")
        return 0 if ok else 1
    OUT.write_text(text)
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
