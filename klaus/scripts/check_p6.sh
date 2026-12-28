#!/usr/bin/env bash
# Phase 6 (pilot readiness + write-up, roadmap 8 and 9) done-when.
# Exits 0 only if every item holds:
#  - /klaus setup works (tests/test_setup_command.py, fake interaction) and the
#    docs/script drift test passes;
#  - a fresh clone reaches a working custom tool from the docs alone in under
#    15 minutes (scripts/fresh_clone_test.sh);
#  - README tables match results/ and every metric in README.md and
#    the Cadre README links a results file that holds it (scripts/check_numbers.py);
#  - the console passes the 390x844 UI check;
#  - the write-up files exist;
#  - the mock eval gate passes and CI is green on the pushed HEAD.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3

echo "== /klaus setup and doc-steps tests"
"$PY" -m pytest -q -p no:cacheprovider tests/test_setup_command.py tests/test_doc_steps.py \
  tests/test_check_numbers.py | tail -1

echo "== fresh clone"
bash scripts/fresh_clone_test.sh | tail -1

echo "== numbers"
"$PY" scripts/render_results.py --check
"$PY" scripts/check_numbers.py

echo "== UI"
"$PY" scripts/check_ui.py | tail -1

echo "== write-up files"
for f in README.md DESIGN.md docs/custom-tool.md docs/demo.md; do
  [ -s "$f" ] || { echo "FAIL: $f missing or empty"; exit 1; }
done

echo "== eval gate"
"$PY" scripts/eval_gate.py | tail -1

echo "== CI on pushed HEAD"
bash scripts/ci_green.sh
echo "check_p6: all done-when items hold"
