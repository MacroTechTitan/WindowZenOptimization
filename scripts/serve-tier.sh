#!/usr/bin/env bash
# Serve the dashboard as a given tier for a live check, then exit on its own.
# Pro uses an in-memory throwaway issuer key; settings go to .scratch, never
# the real settings.json. Scheduler is not started.
# Usage: bash scripts/serve-tier.sh <free|pro> [port] [seconds]
set -euo pipefail
cd "$(dirname "$0")/.."
TIER="${1:?usage: serve-tier.sh <free|pro> [port] [seconds]}"
PORT="${2:-5070}"
TTL="${3:-300}"
SCRATCH=".scratch/serve-tier-$TIER"
mkdir -p "$SCRATCH"
echo "Serving $TIER tier on http://127.0.0.1:$PORT for ${TTL}s"
exec python - "$SCRATCH" "$TIER" "$PORT" "$TTL" <<'PY'
import os, sys, secrets, threading
scratch, tier, port, ttl = os.path.abspath(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
import core.config as cfg
cfg.SETTINGS_FILE = os.path.join(scratch, "settings.json")
cfg.settings.pop("license_key", None)
import app
from core import entitlements as ent, ed25519
if tier == "pro":
    sk = secrets.token_bytes(32)
    ent.ISSUER_PUBLIC_KEY_HEX = ed25519.public_key(sk).hex()
    cfg.settings["license_key"] = ent.make_key({"v": 1, "tier": "pro", "sub": "LiveCheck"}, sk)
elif tier != "free":
    sys.exit(f"unknown tier {tier!r}")
print("is_pro =", ent.is_pro(), flush=True)
threading.Timer(ttl, lambda: os._exit(0)).start()
app.app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
PY
