#!/usr/bin/env bash
# UI copy audit: no copy may claim to make the PC, GPU or a model faster.
# Banned (case-insensitive): 10x, accelerate, "speed up your AI",
# "optimize your model", boost, supercharge.
# Scope: EVERY template and every JS file, plus the Python modules whose
# messages reach the UI (v1.3 AI Workstation + the email template).
# Exits non-zero on any hit.
# Usage: bash scripts/grep-banned-words.sh
set -uo pipefail
cd "$(dirname "$0")/.."

PATTERN='\b10x\b|accelerat|speed up your ai|optimi[sz]e your model|boost|supercharg'
PY_FILES=(core/processes.py core/session_state.py core/email.py scanners/gpu.py scanners/compute_cache.py
          scanners/power.py scanners/pagefile.py scanners/thermal.py scanners/ai_processes.py
          scanners/disk_guard.py scanners/ai_ports.py scanners/readiness.py scanners/ai_storage.py
          cleaners/processes.py cleaners/compute_cache.py cleaners/ai_storage.py cleaners/power.py
          routes/gpu.py routes/ai_manage.py routes/compute.py routes/workload.py routes/readiness.py)

echo "Banned-word audit, pattern: /$PATTERN/i"
echo "-- all templates + JS ($(find templates static/js -type f \( -name '*.html' -o -name '*.js' \) | wc -l) files)"
ui_hits=$(grep -rn -i -E "$PATTERN" templates static/js --include='*.html' --include='*.js' || true)
echo "${ui_hits:-   no matches}"
echo "-- Python modules whose messages reach the UI (${#PY_FILES[@]} files)"
py_hits=$(grep -n -i -E "$PATTERN" "${PY_FILES[@]}" || true)
echo "${py_hits:-   no matches}"

if [ -n "$ui_hits$py_hits" ]; then echo "FAIL"; exit 1; fi
echo "PASS"
