#!/usr/bin/env bash
# UI copy audit for the v1.3 AI Workstation (docs/BATCH_V13.md): the new
# templates and JS must not claim to make a GPU or model faster.
# Banned (case-insensitive): accelerate, "speed up your AI",
# "optimize your model", boost. Also checks the new Python modules, since
# their messages reach the UI. Exits non-zero on any hit.
# Usage: bash scripts/grep-banned-words.sh
set -uo pipefail
cd "$(dirname "$0")/.."

PATTERN='accelerat|speed up your ai|optimi[sz]e your model|boost'
UI_FILES=(templates/partials/aiw_nav.html templates/partials/aiw_pages.html
          templates/partials/aiw_dashboard_gpu.html static/js/ai_workstation.js)
PY_FILES=(core/processes.py core/session_state.py scanners/gpu.py scanners/compute_cache.py
          scanners/power.py scanners/pagefile.py scanners/thermal.py scanners/ai_processes.py
          scanners/disk_guard.py scanners/ai_ports.py scanners/readiness.py
          cleaners/processes.py cleaners/compute_cache.py cleaners/ai_storage.py cleaners/power.py
          routes/gpu.py routes/ai_manage.py routes/compute.py routes/workload.py routes/readiness.py)

echo "Banned-word audit, pattern: /$PATTERN/i"
echo "-- new templates + JS (${#UI_FILES[@]} files)"
ui_hits=$(grep -n -i -E "$PATTERN" "${UI_FILES[@]}" || true)
echo "${ui_hits:-   no matches}"
echo "-- new Python modules whose messages reach the UI (${#PY_FILES[@]} files)"
py_hits=$(grep -n -i -E "$PATTERN" "${PY_FILES[@]}" || true)
echo "${py_hits:-   no matches}"
# scanners/ai_storage.py is the pre-existing module extended in this batch.
echo "-- v1.3 additions to scanners/ai_storage.py"
st_hits=$(git diff 60e0370 -- scanners/ai_storage.py | grep -E '^\+' | grep -i -E "$PATTERN" || true)
echo "${st_hits:-   no matches}"

if [ -n "$ui_hits$py_hits$st_hits" ]; then echo "FAIL"; exit 1; fi
echo "PASS"
