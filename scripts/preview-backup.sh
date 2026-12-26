#!/usr/bin/env bash
# Show the exact robocopy command the Backup tool builds (core/backup.py, the
# single source of truth) and run it in list-only mode (/L): copies nothing.
# The command is copy-only: assert_copy_only refuses /MIR, /PURGE, /MOV, /MOVE.
# Usage: bash scripts/preview-backup.sh <source-folder> <destination-folder>
set -euo pipefail
cd "$(dirname "$0")/.."
if [ $# -ne 2 ]; then echo "usage: $0 <source> <destination>" >&2; exit 2; fi
echo "Building the backup command for: $1 -> $2 (preview, /L)"
python - "$1" "$2" <<'PY'
import sys
from core import backup
src, dst = sys.argv[1], sys.argv[2]
ok, msg, src, dst = backup.validate(src, dst)
if not ok:
    print("refused:", msg); sys.exit(1)
print("command:", " ".join(backup.build_command(src, dst, preview=True)))
r = backup.execute(src, dst, preview=True)
s = backup.summarize(r, preview=True)
print(f"rc={r['rc']} would copy {s['files']} file(s), {s['bytes_fmt']}; skipped {s['skipped']}; errors {s['error_count']}")
for f in s["sample"][:10]:
    print("  ", f["bytes"], f["path"])
sys.exit(0 if r["ok"] else 1)
PY
