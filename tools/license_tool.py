"""Vendor-side license tool. NOT shipped in the app build.

  python tools/license_tool.py genkey  <private-key-file>
      Create the issuer keypair. Writes the 32-byte private key (hex) to
      <private-key-file>, which must be OUTSIDE this repo, and prints the
      public key to paste into core/entitlements.py ISSUER_PUBLIC_KEY_HEX.

  python tools/license_tool.py issue <private-key-file> <licensee> [--days N] [--id ID]
      Print a signed Pro key. No --days = never expires.

  python tools/license_tool.py check <key> [--pub HEX]
      Validate a key against the build's public key (or --pub).
"""
import argparse
import os
import secrets
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import ed25519                       # noqa: E402
from core.entitlements import make_key, validate_key, PRO   # noqa: E402


def _inside_repo(path):
    p = os.path.normcase(os.path.abspath(path))
    r = os.path.normcase(ROOT)
    return p == r or p.startswith(r + os.sep)


def _read_secret(path):
    with open(path, "r", encoding="ascii") as f:
        return bytes.fromhex(f.read().strip())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("genkey")
    g.add_argument("private_key_file")
    i = sub.add_parser("issue")
    i.add_argument("private_key_file")
    i.add_argument("licensee")
    i.add_argument("--days", type=int)
    i.add_argument("--id", default="")
    c = sub.add_parser("check")
    c.add_argument("key")
    c.add_argument("--pub")
    a = ap.parse_args(argv)

    if a.cmd == "genkey":
        if _inside_repo(a.private_key_file):
            sys.exit("Refusing to write a private key inside the repo. Pick a path outside it.")
        if os.path.exists(a.private_key_file):
            sys.exit(f"{a.private_key_file} already exists; not overwriting.")
        sk = secrets.token_bytes(32)
        with open(a.private_key_file, "x", encoding="ascii") as f:
            f.write(sk.hex())
        print(f"Private key written to {a.private_key_file}. Keep it secret and backed up.")
        print(f"ISSUER_PUBLIC_KEY_HEX = \"{ed25519.public_key(sk).hex()}\"")
        return 0

    if a.cmd == "issue":
        sk = _read_secret(a.private_key_file)
        claims = {"v": 1, "tier": PRO, "sub": a.licensee,
                  "lid": a.id or secrets.token_hex(6), "iat": int(time.time())}
        if a.days:
            claims["exp"] = int(time.time()) + a.days * 86400
        print(make_key(claims, sk))
        return 0

    ok, reason, claims = validate_key(a.key, public_key_hex=a.pub)
    print(("VALID" if ok else "INVALID") + f": {reason}")
    if claims:
        print(claims)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
