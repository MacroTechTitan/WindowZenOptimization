#!/usr/bin/env bash
# Drive a UI harness page in tests/ui/ (real static/js/app.js, stubbed backend) in headless
# Edge and print the results the page reports. Nothing reaches the app backend.
# Usage: bash scripts/check-interact.sh [harness-name] [port] [url-path] [w,h]
#   url-path defaults to /tests/ui/<harness-name>.html; use /harness/<page>?stub=<name>
#   to drive the real app page with tests/ui/<name>.js injected.
set -euo pipefail
cd "$(dirname "$0")/.."
NAME="${1:-interact}"
PORT="${2:-5071}"
URLPATH="${3:-/tests/ui/$NAME.html}"
SIZE="${4:-1200,900}"
EDGE="/c/Program Files/Google/Chrome/Application/chrome.exe"
[ -x "$EDGE" ] || EDGE="/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
mkdir -p .scratch/ui-harness; rm -f .scratch/ui-harness/result.txt
python scripts/harness_server.py "$PORT" &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 2
echo "Running harness $NAME on port $PORT"
"$EDGE" --headless=new --disable-gpu \
  --user-data-dir="$(cygpath -w "$PWD/.scratch/edge-harness-profile")" \
  --virtual-time-budget="${BUDGET_MS:-12000}" \
  --screenshot="$(cygpath -w "$PWD/.scratch/ui-$NAME.png")" --window-size="$SIZE" \
  "http://127.0.0.1:$PORT$URLPATH" >/dev/null 2>&1 || true
sleep 1
[ -f .scratch/ui-harness/result.txt ] || { echo "harness reported nothing" >&2; exit 1; }
cat .scratch/ui-harness/result.txt; echo
