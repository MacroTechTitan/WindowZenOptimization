#!/usr/bin/env bash
# Like screenshot-chrome.sh, but waits in REAL time (--timeout) instead of
# virtual time, so pages that render in a Web Worker (PDF.js) finish first.
# Usage: bash scripts/screenshot-chrome-realtime.sh <url> <output-name> [w,h] [wait-ms]
set -euo pipefail
cd "$(dirname "$0")/.."
URL="${1:?url}"; NAME="${2:?name}"; SIZE="${3:-1400,1000}"; WAIT="${4:-6000}"
CHROME="/c/Program Files/Google/Chrome/Application/chrome.exe"
[ -x "$CHROME" ] || CHROME="/c/Program Files (x86)/Google/Chrome/Application/chrome.exe"
mkdir -p .scratch
OUT="$(cygpath -w "$PWD/.scratch/${NAME}.png")"
PROFILE="$(cygpath -w "$PWD/.scratch/chrome-profile-$NAME")"
echo "Chrome real-time screenshot $URL (wait ${WAIT} ms) -> .scratch/${NAME}.png"
"$CHROME" --headless=new --hide-scrollbars --no-first-run --user-data-dir="$PROFILE" \
    --window-size="$SIZE" --timeout="$WAIT" --screenshot="$OUT" "$URL" 2>/dev/null || true
[ -f ".scratch/${NAME}.png" ] || { echo "no screenshot produced" >&2; exit 1; }
echo "wrote .scratch/${NAME}.png"
