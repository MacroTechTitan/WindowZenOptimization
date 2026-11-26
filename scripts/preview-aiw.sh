#!/usr/bin/env bash
# Serve the app briefly and screenshot one or more dashboard pages with
# headless Chrome into .scratch/aiw-<page>.png. Stops the server it starts.
# Usage: bash scripts/preview-aiw.sh <page> [page...]   env: PORT, SIZE, BUDGET_MS
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$#" -ge 1 ] || { echo "usage: preview-aiw.sh <page> [page...]" >&2; exit 1; }
PORT="${PORT:-5091}"
SIZE="${SIZE:-1400,1300}"

bash scripts/serve-tier.sh free "$PORT" 180 > .scratch/preview-aiw-server.log 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true; wait "$server" 2>/dev/null || true' EXIT

ready=0
for _ in $(seq 1 40); do
  curl -s "http://127.0.0.1:$PORT/api/entitlements" >/dev/null && { ready=1; break; }
  sleep 0.5
done
[ "$ready" = 1 ] || { echo "server did not start"; exit 1; }

for page in "$@"; do
  BUDGET_MS="${BUDGET_MS:-9000}" bash scripts/screenshot-chrome.sh \
      "http://127.0.0.1:$PORT/app/$page" "aiw-$page" "$SIZE" 2>&1 | grep -v "ERROR:chrome" || true
done
echo "server stopping"
