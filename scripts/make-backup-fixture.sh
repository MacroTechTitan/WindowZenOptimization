#!/usr/bin/env bash
# Create dummy source files for manual Backup checks under .scratch/backup-demo.
# Usage: bash scripts/make-backup-fixture.sh
set -euo pipefail
cd "$(dirname "$0")/.."
root=.scratch/backup-demo
echo "Creating dummy backup source under $root"
rm -rf "$root"
mkdir -p "$root/src/sub dir" "$root/dst"
printf 'alpha\n' > "$root/src/a.txt"
printf 'bravo bravo\n' > "$root/src/sub dir/b.txt"
printf 'old\n' > "$root/dst/only-at-destination.txt"
echo "done: $(cd "$root" && pwd -W)"
