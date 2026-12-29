#!/usr/bin/env bash
# Fail when the backend coverage data reports any missed statement.
#
# The backend suite is held at 100% statement coverage. Branch coverage is
# measured too, but a partially covered branch does not fail this check (so
# `fail_under = 100` in pyproject.toml would be the wrong gate): only the
# statements coverage.py lists as missing do.
#
# Usage:
#   devtools/check-statement-coverage.sh              # read the existing .coverage data (CI)
#   devtools/check-statement-coverage.sh --run-tests  # run the suite with coverage first (pre-push hook)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
ROOT_DIR="$(cd -- "${SCRIPT_DIR}/.." &>/dev/null && pwd)"
cd "${ROOT_DIR}"

case "${1:-}" in
    "") ;;
    --run-tests) uv run pytest -q -n auto --cov --cov-report= ;;
    *)
        echo "usage: $0 [--run-tests]" >&2
        exit 2
        ;;
esac

report="$(mktemp)"
trap 'rm -f "${report}"' EXIT
uv run coverage json -q -o "${report}"

uv run python - "${report}" <<'PY'
import json
import sys


def ranges(lines: list[int]) -> str:
    """1, 2, 3, 7 -> "1-3, 7"."""
    spans: list[list[int]] = []
    for n in lines:
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


with open(sys.argv[1]) as fh:
    data = json.load(fh)
missed = {path: f["missing_lines"] for path, f in sorted(data["files"].items()) if f["missing_lines"]}
total = data["totals"]
if missed:
    print(f"statement coverage: {total['missing_lines']} missed statement(s) in {len(missed)} file(s):")
    for path, lines in missed.items():
        print(f"  {path}: {ranges(lines)}")
    sys.exit(1)
print(f"statement coverage: 0 missed of {total['num_statements']} statements")
PY
