#!/usr/bin/env bash
# List (and with --kill, stop) processes this session's tests could have left
# behind. Matches ONLY these exact shapes:
#   * dummy workers        python -c "...buf = bytearray..."
#   * test pings           ping -n 120 127.0.0.1
#   * the unittest runner  python -m unittest discover -s tests -t . ...
#   * tier/preview servers serve-tier.sh, and headless Chrome on .scratch
# The checker's own process and all of its ancestors are always excluded, so
# it can never match the shell that invoked it. Suspended matches are resumed
# before being killed.
# Usage: bash scripts/check-strays.sh [--kill]
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:-}"
python - "$MODE" <<'PY'
import os, sys, psutil
kill = sys.argv[1] == "--kill"
me = psutil.Process(os.getpid())
exclude = {me.pid} | {p.pid for p in me.parents()}


def is_stray(name, argv):
    cmd = " ".join(argv)
    if name in ("python.exe", "pythonw.exe") and len(argv) >= 3 and argv[1] == "-c" and "buf = bytearray" in argv[2]:
        return True
    if name == "ping.exe" and argv[1:] == ["-n", "120", "127.0.0.1"]:
        return True
    if name == "python.exe" and argv[1:6] == ["-m", "unittest", "discover", "-s", "tests"]:
        return True
    if name == "python.exe" and len(argv) >= 2 and argv[1] == "-" and ".scratch/serve-tier-" in cmd:
        return True
    if name == "bash.exe" and len(argv) >= 2 and argv[1] == "scripts/serve-tier.sh":
        return True
    if name == "chrome.exe" and "--headless=new" in argv and any(".scratch" in a for a in argv):
        return True
    return False


found = []
for p in psutil.process_iter(["pid", "name", "cmdline"]):
    if p.info["pid"] in exclude:
        continue
    try:
        argv = list(p.info["cmdline"] or [])
    except Exception:
        continue
    if argv and is_stray((p.info["name"] or "").lower(), argv):
        found.append(p)
for p in found:
    print(f"stray: {p.pid} {p.info['name']} {' '.join(p.info['cmdline'] or [])[:100]}")
    if kill:
        try:
            p.resume()
        except Exception:
            pass
        try:
            p.kill()
        except Exception as e:
            print(f"  could not stop {p.pid}: {e}")
print(f"{len(found)} stray process(es){' killed' if kill and found else ''}")
sys.exit(1 if found and not kill else 0)
PY
