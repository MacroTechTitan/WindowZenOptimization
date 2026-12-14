#!/usr/bin/env bash
# Run every release gate: import + route count, unit tests, gate scripts, banned words.
set -u
cd "$(dirname "$0")/.."
fail=0
echo "== import app"
python -c "import app; print('routes:', len(list(app.app.url_map.iter_rules())))" || fail=1
echo "== unittest"
python -m unittest discover -s tests -q 2>&1 | tail -5 || fail=1
for s in test-entitlements test-pro-gates test-posture check-strays grep-banned-words; do
  echo "== $s"
  bash "scripts/$s.sh" > ".scratch/$s.log" 2>&1 && echo "PASS" || { echo "FAIL"; tail -15 ".scratch/$s.log"; fail=1; }
done
git checkout -- analytics.json 2>/dev/null
exit $fail
