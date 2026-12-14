#!/usr/bin/env bash
# Run the v1.3 AI Workstation checks: JS syntax, the unittest suite, a clean
# `import app`, and the url_map route count. Destructive tests only touch
# .scratch/aiw-tests and processes the tests spawn themselves.
# Usage: bash scripts/test-ai-workstation.sh [pattern]   (default test_aiw_*.py)
set -euo pipefail
cd "$(dirname "$0")/.."
PATTERN="${1:-test_aiw_*.py}"

echo "Checking JS syntax"
node --check static/js/app.js
node --check static/js/ai_workstation.js
node --check static/js/toolkit.js

echo "Running unittest suite ($PATTERN)"
python -m unittest discover -s tests -t . -p "$PATTERN"

echo "Checking import + route count"
python -c "import app; print('url_map routes:', len(list(app.app.url_map.iter_rules())))"

rm -rf .scratch/aiw-tests
echo "PASS"
