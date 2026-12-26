#!/usr/bin/env bash
# Run the full unittest suite. Output is also saved to .scratch/test-run.log.
# Usage: bash scripts/run-tests.sh [pattern]   (default pattern: test_*.py)
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p .scratch
pattern="${1:-test_*.py}"
echo "Running unittest discover -s tests -p '$pattern'"
python -m unittest discover -s tests -t . -p "$pattern" 2>&1 | tee .scratch/test-run.log | tail -25
exit "${PIPESTATUS[0]}"
