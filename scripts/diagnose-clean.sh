#!/usr/bin/env bash
# Empirical Deep Clean / Junk Cleaner diagnosis against .scratch/ dummy files.
# Runs the real clean code paths; see scripts/diagnose_clean.py for details.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "Running clean diagnosis against .scratch/diag-clean/ ..."
PYTHONIOENCODING=utf-8 python scripts/diagnose_clean.py
git checkout -q -- analytics.json 2>/dev/null || true
echo "Done; .scratch/diag-clean/ removed, diagnosis entries purged from the Recycle Bin."
