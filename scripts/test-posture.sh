#!/usr/bin/env bash
# Test the read-only security posture report and the path-only secrets finder.
# Dummy files live in .scratch/posture-test and are removed afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."

SCRATCH=".scratch/posture-test"
echo "Creating dummy files in $SCRATCH"
rm -rf "$SCRATCH"
mkdir -p "$SCRATCH/proj/node_modules" "$SCRATCH/keys"
echo "DUMMY=1" > "$SCRATCH/proj/.env"
echo "DUMMY=1" > "$SCRATCH/proj/.env.local"
echo "x" > "$SCRATCH/keys/id_rsa"
echo "x" > "$SCRATCH/keys/server.pem"
echo "x" > "$SCRATCH/keys/my-passwords.txt"
echo "x" > "$SCRATCH/proj/node_modules/.env"     # skipped dir
echo "x" > "$SCRATCH/proj/readme.md"             # no match
echo "x" > "$SCRATCH/proj/password_util.py"      # source file, no match

echo "Checking JS syntax"
node --check static/js/app.js

echo "Running Python checks"
python - "$SCRATCH" <<'PY'
import os, sys, time, builtins
scratch = os.path.abspath(sys.argv[1])

import app
print("url_map rules:", len(list(app.app.url_map.iter_rules())))

# Fail loudly if the secrets finder opens any file under the scratch dir.
real_open = builtins.open
def guarded_open(f, *a, **k):
    if isinstance(f, (str, bytes, os.PathLike)) and os.path.abspath(os.fsdecode(f)).startswith(scratch):
        raise AssertionError(f"secrets finder opened a file: {f}")
    return real_open(f, *a, **k)
builtins.open = guarded_open

from scanners.posture import find_secret_files
res = find_secret_files([scratch])
builtins.open = real_open
names = sorted(f["name"] for f in res["files"])
print("secret names found:", names)
assert names == sorted([".env", ".env.local", "id_rsa", "server.pem", "my-passwords.txt"]), names
assert all(set(f) == {"path", "name", "reason", "online_only", "modified"} for f in res["files"])

c = app.app.test_client()
r = c.post("/api/posture/secrets/scan", json={"roots": ["C:\\", "C:\\Windows"]})
assert r.status_code == 400, r.status_code
print("refused roots:", [x["reason"] for x in r.get_json()["skipped_roots"]])

r = c.post("/api/posture/secrets/scan", json={"roots": [scratch]})
assert r.status_code == 200, r.get_json()
for _ in range(60):
    rep = c.get("/api/posture/secrets/report").get_json()
    if rep["status"] != "scanning":
        break
    time.sleep(0.5)
assert rep["status"] == "complete" and len(rep["files"]) == 5, rep
assert "DUMMY" not in str(rep)

r = c.post("/api/posture/scan")
assert r.get_json()["read_only"] is True
for _ in range(240):
    rep = c.get("/api/posture/report").get_json()
    if rep["status"] not in ("scanning",):
        break
    time.sleep(0.5)
assert rep["status"] == "complete", rep
print("posture counts:", rep["counts"])
for s in rep["signals"]:
    print(f"  [{s['status']:7}] {s['area']} / {s['check']}: {s['detail'][:90]}")
print("listeners:", len(rep["listeners"]), "autoruns:", len(rep["autoruns"]))
PY

echo "Cleaning up $SCRATCH"
rm -rf "$SCRATCH"
echo "PASS"
