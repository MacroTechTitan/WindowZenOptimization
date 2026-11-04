#!/usr/bin/env bash
# Start a preview server and screenshot one dashboard page into .scratch/<page>.png.
# Usage: bash scripts/preview-page.sh <page> [port] [w,h]
set -euo pipefail
cd "$(dirname "$0")/.."
PAGE="${1:?usage: preview-page.sh <page> [port] [w,h]}"
PORT="${2:-5058}"
SIZE="${3:-1400,1200}"

bash scripts/serve-preview.sh "$PORT" > ".scratch/preview-$PAGE.log" 2>&1 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT

echo "Waiting for server on $PORT"
for _ in $(seq 1 40); do
  curl -s "http://127.0.0.1:$PORT/api/entitlements" >/dev/null && break
  sleep 0.5
done
BUDGET_MS=5000 bash scripts/screenshot-page.sh "http://127.0.0.1:$PORT/app/$PAGE" "$PAGE" "$SIZE"
