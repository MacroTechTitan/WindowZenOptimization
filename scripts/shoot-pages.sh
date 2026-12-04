#!/usr/bin/env bash
# Screenshot real app pages (read-only harness) into .scratch/ui-<page>.png.
# Usage: bash scripts/shoot-pages.sh <port> <w,h> page [page...]
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="$1"; SIZE="$2"; shift 2
for p in "$@"; do
  echo "== $p"
  BUDGET_MS=6000 bash scripts/check-interact.sh "$p" "$PORT" "/harness/$p?stub=readonly" "$SIZE" | tail -1
done
