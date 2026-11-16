#!/usr/bin/env bash
# Screenshot a URL with headless Google Chrome into .scratch/<name>.png.
# (Fallback for when headless Edge produces no output.)
# Usage: bash scripts/screenshot-chrome.sh <url> <output-name> [width,height]
# Env:   BUDGET_MS  virtual time the page runs before capture (default 5000)
set -euo pipefail
cd "$(dirname "$0")/.."

URL="${1:?usage: screenshot-chrome.sh <url> <output-name> [w,h]}"
NAME="${2:?usage: screenshot-chrome.sh <url> <output-name> [w,h]}"
SIZE="${3:-1400,1000}"
CHROME="/c/Program Files/Google/Chrome/Application/chrome.exe"
[ -x "$CHROME" ] || CHROME="/c/Program Files (x86)/Google/Chrome/Application/chrome.exe"
[ -x "$CHROME" ] || { echo "chrome.exe not found" >&2; exit 1; }

mkdir -p .scratch
rm -f ".scratch/${NAME}.png"
OUT="$(cygpath -w "$PWD/.scratch/${NAME}.png")"
PROFILE="$(cygpath -w "$PWD/.scratch/chrome-profile-$NAME")"
echo "Chrome screenshot $URL at $SIZE -> .scratch/${NAME}.png"
"$CHROME" --headless=new --disable-gpu --hide-scrollbars --no-first-run \
    --user-data-dir="$PROFILE" --window-size="$SIZE" \
    --virtual-time-budget="${BUDGET_MS:-5000}" --screenshot="$OUT" "$URL" || true
rm -rf ".scratch/chrome-profile-$NAME"
[ -f ".scratch/${NAME}.png" ] || { echo "no screenshot produced" >&2; exit 1; }
echo "wrote .scratch/${NAME}.png"
