#!/usr/bin/env bash
# Import the app cleanly and print the number of registered URL rules.
# Usage: bash scripts/count-routes.sh
set -euo pipefail
cd "$(dirname "$0")/.."
echo "Importing app and counting routes..."
python -c "import app; rules=list(app.app.url_map.iter_rules()); print('import app: OK'); print('routes:', len(rules))"
