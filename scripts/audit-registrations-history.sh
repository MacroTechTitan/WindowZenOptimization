#!/usr/bin/env bash
# Audit every committed version of a tracked file for email addresses.
# Prints addresses MASKED (first char + domain) so the audit itself never
# echoes full personal data. Usage: bash scripts/audit-registrations-history.sh [file]
set -euo pipefail
FILE="${1:-registrations.json}"
echo "Commits that touched $FILE:"
git log --all --format='%h %ad %s' --date=short -- "$FILE"
echo
echo "Unique addresses across all historical versions (masked):"
for c in $(git log --all --format='%h' -- "$FILE"); do
  git show "$c:$FILE" 2>/dev/null || true
done | grep -oiE '[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}' | tr 'A-Z' 'a-z' | sort -u \
  | sed -E 's/^(.)[^@]*@(.*)$/\1***@\2/' | sort | uniq -c
echo
echo "Distinct addresses (unmasked count):"
for c in $(git log --all --format='%h' -- "$FILE"); do
  git show "$c:$FILE" 2>/dev/null || true
done | grep -oiE '[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}' | tr 'A-Z' 'a-z' | sort -u | wc -l
