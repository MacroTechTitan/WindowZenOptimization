#!/usr/bin/env bash
# Count email-address DOMAINS (never full addresses) in the working-tree
# registrations.json and across every blob in git history. Read-only.
set -euo pipefail
FILE="${1:-registrations.json}"
echo "Domains in working-tree $FILE:"
grep -oiE '@[A-Z0-9.-]+\.[A-Z]{2,}' "$FILE" 2>/dev/null | tr 'A-Z' 'a-z' | sort | uniq -c || echo "  (none)"
echo
echo "Domains of addresses added anywhere in git history (all files):"
git log --all -p --no-color | grep -E '^\+' | grep -oiE '[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}' \
  | tr 'A-Z' 'a-z' | sort -u | sed -E 's/^[^@]*//' | sort | uniq -c | sort -rn
