"""Compare an installer's Authenticode subject with the updater's SIGNER, field by field.
Usage: python scripts/check-signer.py <installer.exe> <version>. Reads the file only; never runs it."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.updater import SIGNER, KNOWN_THUMBPRINTS, read_signature, parse_subject, verify_installer, UpdateError

path, version = sys.argv[1], sys.argv[2]
sig = read_signature(path)
print("status     :", repr(sig["status"]))
print("subject    :", repr(sig["subject"]))
print("thumbprint :", sig["thumbprint"], "(known)" if sig["thumbprint"].upper() in KNOWN_THUMBPRINTS else "(not in KNOWN_THUMBPRINTS)")
print("file ver   :", repr(sig["version"]))
who = parse_subject(sig["subject"])
ok = True
for k, want in SIGNER.items():
    got = who.get(k)
    same = got == want
    ok &= same
    print(f"{k:2}: required {want!r:26} got {got!r:26} {'EXACT MATCH' if same else 'MISMATCH'}")
    if not same and got is not None:
        print("    required codepoints:", [hex(ord(c)) for c in want])
        print("    got codepoints     :", [hex(ord(c)) for c in got])
try:
    print("verify_installer:", verify_installer(path, version))
except UpdateError as e:
    ok = False
    print("verify_installer REFUSED:", e)
sys.exit(0 if ok else 1)
