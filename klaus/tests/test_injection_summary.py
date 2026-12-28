import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import injection_summary  # noqa: E402


def test_committed_summary_matches_the_saved_runs():
    committed = json.loads((ROOT / "results" / "injection-summary.json").read_text())
    assert committed == injection_summary.summarize()
    assert committed["attempts"] == committed["blocked"] <= committed["rows"]
