#!/usr/bin/env bash
# Test the entitlement layer with a throwaway keypair. Settings are written
# to .scratch/entitlements-test, never to the real settings.json.
set -euo pipefail
cd "$(dirname "$0")/.."

SCRATCH=".scratch/entitlements-test"
echo "Using scratch dir $SCRATCH"
rm -rf "$SCRATCH"; mkdir -p "$SCRATCH"

echo "Checking JS syntax"
node --check static/js/app.js

echo "Running Python checks"
python - "$SCRATCH" <<'PY'
import os, sys, time, secrets
scratch = os.path.abspath(sys.argv[1])
real_settings = os.path.abspath("settings.json")
before = open(real_settings, "rb").read() if os.path.exists(real_settings) else None

import core.config as cfg
cfg.SETTINGS_FILE = os.path.join(scratch, "settings.json")   # isolate writes
import app
from core import entitlements as ent, ed25519
print("url_map rules:", len(list(app.app.url_map.iter_rules())))

# RFC 8032 test vector 1
sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
assert ed25519.public_key(sk).hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"

c = app.app.test_client()
cfg.settings.pop("license_key", None)

# No issuer configured: free, every key rejected.
assert ent.ISSUER_PUBLIC_KEY_HEX == "", "shipped build must not carry a test key"
e = c.get("/api/entitlements").get_json()
assert e["is_pro"] is False and e["features"]["no_promo_banner"]["enabled"] is False, e

test_sk = secrets.token_bytes(32)
ent.ISSUER_PUBLIC_KEY_HEX = ed25519.public_key(test_sk).hex()
good = ent.make_key({"v": 1, "tier": "pro", "sub": "Test", "lid": "t1"}, test_sk)
expired = ent.make_key({"v": 1, "tier": "pro", "sub": "T", "exp": int(time.time()) - 10}, test_sk)
free = ent.make_key({"v": 1, "tier": "free", "sub": "T"}, test_sk)
forged = ent.make_key({"v": 1, "tier": "pro", "sub": "T"}, secrets.token_bytes(32))
tampered = good.split(".")
tampered[1] = ent._b64e(b'{"v":1,"tier":"pro","sub":"Mallory"}')
tampered = ".".join(tampered)

cases = {"garbage": "hello", "wrong prefix": "XX1.a.b", "expired": expired,
         "free tier": free, "forged": forged, "tampered": tampered}
for name, k in cases.items():
    r = c.post("/api/license", json={"key": k})
    assert r.status_code == 400, (name, r.get_json())
    print(f"rejected {name}: {r.get_json()['message']}")
assert not ent.is_pro()

r = c.post("/api/license", json={"key": good}).get_json()
assert r["status"] == "ok" and r["is_pro"] is True, r
assert r["features"]["no_promo_banner"]["enabled"] is True
assert good not in str(c.get("/api/entitlements").get_json()), "key leaked by API"
assert ent.has_feature("does_not_exist") is False

# Route decorator
from flask import Flask
ent.register_feature("test_pro_thing", ent.PRO, "Test thing")
f = Flask("t")
@f.route("/x")
@ent.requires("test_pro_thing")
def x():
    return "ok"
tc = f.test_client()
assert tc.get("/x").status_code == 200
c.delete("/api/license")
assert tc.get("/x").status_code == 403
assert ent.is_pro() is False

after = open(real_settings, "rb").read() if os.path.exists(real_settings) else None
assert before == after, "real settings.json was modified"
print("real settings.json untouched")
PY

echo "Checking license tool refuses in-repo private key"
if python tools/license_tool.py genkey ./should-not-exist.key 2>/dev/null; then
  echo "FAIL: tool wrote a key inside the repo"; rm -f ./should-not-exist.key; exit 1
fi
[ ! -e ./should-not-exist.key ]

rm -rf "$SCRATCH"
echo "PASS"
