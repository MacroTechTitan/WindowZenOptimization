#!/usr/bin/env bash
# UI copy audit: no copy may claim to make the PC, GPU or a model faster.
# Banned (case-insensitive): 10x, accelerate, speed up, boost, supercharge,
# "N times faster", "like new", "optimize your model".
# Scope: EVERY template, every JS file, the editable link lists, version.json
# and every Python module, comments included.
# Excluded: scanners/apps.py, whose keyword list and demo rows name OTHER
# companies' products ("Driver Booster") so they can be recognized.
# Exits non-zero on any hit.
# Usage: bash scripts/grep-banned-words.sh
set -uo pipefail
cd "$(dirname "$0")/.."

PATTERN='\b10x\b|accelerat|\bspe(ed|eds|eding|d)[ -]up\b|boost|supercharg|\b([0-9]+|two|three|five|ten|many) ?(x|times) faster|\blike[ -]new\b|optimi[sz]e your model'
mapfile -t FILES < <(
    find templates static/js static/branding core scanners cleaners routes -type f \
        \( -name '*.html' -o -name '*.js' -o -name '*.json' -o -name '*.py' \) ! -path 'scanners/apps.py' | sort
    ls app.py desktop_launcher.py version.json)

echo "Banned-word audit, pattern: /$PATTERN/i"
echo "-- ${#FILES[@]} files"
hits=$(grep -n -i -E "$PATTERN" "${FILES[@]}" || true)
echo "${hits:-   no matches}"
if [ -n "$hits" ]; then echo "FAIL"; exit 1; fi
echo "PASS"
