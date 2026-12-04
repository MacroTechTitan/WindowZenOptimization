#!/usr/bin/env bash
# List App methods that call fetch() but are NOT async (the button-feedback
# layer only wraps async actions), and whether any button invokes them.
set -euo pipefail
cd "$(dirname "$0")/.."
python - <<'PY'
import re
s = open("static/js/app.js", encoding="utf-8").read()
t = open("templates/dashboard.html", encoding="utf-8").read()
heads = list(re.finditer(r"^    (async\s+)?([A-Za-z_]\w*)\s*\([^)]*\)\s*\{", s, re.M))
for i, m in enumerate(heads):
    body = s[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(s)]
    if m.group(1) or "fetch(" not in body:
        continue
    name = m.group(2)
    used = len(re.findall(r"App\." + name + r"\(", t + s))
    print(f"{name}: sync with fetch, referenced {used}x")
PY
