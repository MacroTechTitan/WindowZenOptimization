#!/usr/bin/env bash
# Informational: run the banned-word pattern over files the main audit does not
# scope (vendored third-party viewer, scripts, tests). Prints hit counts per file.
# Usage: bash scripts/check-banned-extra.sh
set -uo pipefail
cd "$(dirname "$0")/.."
PATTERN=$(grep -m1 "^PATTERN=" scripts/grep-banned-words.sh | sed "s/^PATTERN='//; s/'$//")
echo "Extra scope: static/vendor, scripts, tests, static/css"
grep -c -i -E "$PATTERN" -r static/vendor scripts tests static/css --include='*' 2>/dev/null | grep -v ':0$' || echo "   no matches"
