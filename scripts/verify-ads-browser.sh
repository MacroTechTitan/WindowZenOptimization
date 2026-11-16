#!/usr/bin/env bash
# Real-browser check of the Pro ad gates: serve each tier with serve-tier.sh,
# render the dashboard in headless Chrome, and write
# .scratch/ads-free.png and .scratch/ads-pro.png for eyes-on inspection.
# Every server it starts is stopped before it exits.
# Usage: bash scripts/verify-ads-browser.sh [port] [w,h]
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-5083}"
SIZE="${2:-1400,1900}"

for tier in free pro; do
  echo "== $tier on port $PORT"
  bash scripts/serve-tier.sh "$tier" "$PORT" 120 > ".scratch/serve-$tier.log" 2>&1 &
  server=$!
  ready=0
  for _ in $(seq 1 40); do
    curl -s "http://127.0.0.1:$PORT/api/entitlements" >/dev/null && { ready=1; break; }
    sleep 0.5
  done
  [ "$ready" = 1 ] || { kill "$server" 2>/dev/null || true; echo "server did not start"; exit 1; }
  echo "   is_pro: $(curl -s "http://127.0.0.1:$PORT/api/entitlements" | python -c 'import json,sys;print(json.load(sys.stdin)["is_pro"])')"
  bash scripts/screenshot-chrome.sh "http://127.0.0.1:$PORT/app/dashboard" "ads-$tier" "$SIZE" 2>&1 | grep -v "ERROR:chrome" || true
  kill "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  # serve-tier execs python, so the PID above is the server itself.
  for _ in $(seq 1 10); do
    curl -s -m 1 "http://127.0.0.1:$PORT/api/entitlements" >/dev/null || break
    sleep 0.5
  done
  if curl -s -m 1 "http://127.0.0.1:$PORT/api/entitlements" >/dev/null; then
    echo "FAIL: $tier server still answering on $PORT"; exit 1
  fi
  echo "   server stopped"
done
rm -rf .scratch/serve-tier-free .scratch/serve-tier-pro .scratch/serve-free.log .scratch/serve-pro.log
echo "Done. Inspect .scratch/ads-free.png and .scratch/ads-pro.png"
