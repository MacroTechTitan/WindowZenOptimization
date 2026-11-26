#!/usr/bin/env bash
# List (and with --kill, stop) processes this session's tests could have left
# behind: dummy workers (signature "buf = bytearray"), tier/preview servers
# (serve-tier.sh), and headless Chrome. Matches ONLY those signatures.
# Usage: bash scripts/check-strays.sh [--kill]
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:-}"
python - "$MODE" <<'PY'
import sys, psutil
kill = sys.argv[1] == "--kill"
found = []
for p in psutil.process_iter(["pid", "name", "cmdline"]):
    try:
        cmd = " ".join(p.info["cmdline"] or [])
    except Exception:
        continue
    name = (p.info["name"] or "").lower()
    if ("buf = bytearray" in cmd or "serve-tier" in cmd or ".scratch/serve-tier" in cmd
            or (name == "chrome.exe" and "--headless" in cmd and ".scratch" in cmd)):
        found.append(p)
for p in found:
    print(f"stray: {p.pid} {p.info['name']} {' '.join(p.info['cmdline'] or [])[:100]}")
    if kill:
        try:
            p.resume()
        except Exception:
            pass
        p.kill()
print(f"{len(found)} stray process(es){' killed' if kill and found else ''}")
sys.exit(1 if found and not kill else 0)
PY
