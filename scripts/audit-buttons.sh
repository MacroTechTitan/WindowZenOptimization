#!/usr/bin/env bash
# Audit button markup: which class lists buttons use, in templates and app.js.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "== <button class=...> class lists (templates + app.js) =="
grep -oh '<button[^>]*class="[^"]*"' templates/*.html static/js/app.js \
  | grep -o 'class="[^"]*"' | sort | uniq -c | sort -rn | head -60
echo "== <button> without class =="
grep -oh '<button[^>]*>' templates/*.html static/js/app.js | grep -vc 'class=' || true
echo "== non-button clickables (div/span/a with onclick) =="
grep -oh '<\(div\|span\|a\|label\)[^>]*onclick="[^"]*"' templates/*.html static/js/app.js \
  | grep -o 'class="[^"]*"' | sort | uniq -c | sort -rn | head -20
