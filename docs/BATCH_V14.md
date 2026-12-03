# Autonomous Batch — v1.4 "One-Click & Polish"

Make WindowZen feel like one confident, responsive product instead of a page of
scattered tools — AND first make sure the junk cleaner actually cleans. User
feedback that drove this: (a) "the junk cleaner doesn't seem to really clean
anything — it should have a status bar and show what was deleted"; (b) buttons
don't feel clickable / it's not clear anything happens on click; (c) want an
all-in-one "scan everything, recommend everything, one-click optimize".

Target: any Windows desktop or Windows Server, home + prosumer, as before.
Baseline: HEAD on main, ~167 routes, version 1.3.0.

## HARD GATE — GROUP 1 FIRST, THEN STOP AND REPORT
Do Group 1, commit it, then STOP and post a report. Do NOT start Groups 2-4
until that report is written. Everything after Group 1 may then run through
autonomously. The reason: if Deep Clean is actually broken, a one-click flow
built on top of it is just a bigger broken button.

## Guardrails (unchanged — never weaken):
- User-file deletes -> Recycle Bin via core.safety.send_to_recycle_bin.
- System Restore point before any batch user-file delete.
- System-temp / regenerable-cache permanent deletes stay behind the known
  system-target allowlist (core/safety).
- Every reversible toggle logs via core/activity_log + undo and is restorable.
- NOTHING destructive runs without the user's explicit selection + confirm.
  This applies to the new One-Click Optimize too: safe items (temp, caches)
  may be PRE-CHECKED, but anything touching user files or system settings is
  UNCHECKED by default and must be explicitly ticked. One-click convenience,
  never one-click regret.
- TESTING: destructive behavior tested ONLY against a throwaway .scratch/
  folder with dummy files, never a real user path. Clean up after.
- Shell conventions (CLAUDE.md): loops/$(...)/pipes/awk-sed go in
  scripts/<verb>-<noun>.sh. Scratch in .scratch/ only.
- After each change: python -c "import app" clean; report running route count.
- Commit per logical unit with a clear message.

Relevant existing modules (work against these, don't rebuild):
cleaners/deepclean.py, cleaners/targets.py, cleaners/runner.py,
routes/clean.py, routes/deepclean.py, core/safety.py, core/activity_log.py,
static/js/app.js, templates/dashboard.html.

================================================================================
## GROUP 1 — DIAGNOSE & FIX THE CLEANER (gate: report before continuing)
================================================================================

### 1a. Diagnose whether Deep Clean actually deletes (DIAGNOSIS FIRST, with proof)
Before changing anything, determine end to end whether clicking "Clean"
actually removes files. Do it empirically:
- Create a scripts/diagnose-clean.sh (or a .scratch test) that: makes known
  dummy files in .scratch/ matching the shapes the cleaner targets (temp-style
  files), invokes the REAL clean code path (cleaners/deepclean.py /
  cleaners/targets.py / cleaners/runner.py as the route calls it — not a
  reimplementation), and then checks whether those files are actually gone
  (or in the Recycle Bin, per that target's rule).
- Trace the actual route the dashboard "Clean" button calls (routes/clean.py or
  routes/deepclean.py) from button -> fetch -> handler -> cleaner, and confirm
  the handler really calls the delete, the result is truthful, and nothing
  swallows an exception or returns success without acting.
- REPORT, with evidence: is Deep Clean (i) fully working, (ii) partially
  working (which targets work, which don't), or (iii) not deleting? Quote the
  specific lines that do (or fail to do) the deletion. If anything returns
  "cleaned N bytes" without actually deleting, that's the bug — name it.

### 1b. Fix whatever 1a found
- If targets don't delete: fix the delete path so it actually removes the
  files (permanent for allowlisted system-temp; Recycle Bin for anything
  user-reachable), still fully guardrailed. Re-run the diagnosis and prove the
  dummy files are now actually gone.
- If it was working but silent: note that, and the real fix is the status/result
  display in 1c. Don't "fix" what isn't broken.
- Make the returned result HONEST: report actual bytes freed and actual file
  count removed, computed from what was really deleted, not an estimate.

### 1c. Live progress + concrete result display (the "status bar + show what was deleted")
- While a scan or clean runs, show a live progress bar / status ("Cleaning:
  <category>…") driven by real progress from the backend (stream or poll an
  in-progress state — reuse the metrics/poll pattern already in the app).
- On completion, show a concrete result panel: total reclaimed ("Removed 2.3 GB
  across 1,847 files"), a per-category breakdown (what each target removed),
  destination (permanent vs Recycle Bin), restore-point status, and an "Open
  activity log" link (reuse core/activity_log + routes/activity_log.py).
- If zero was removed, say so clearly and why ("Nothing to clean — already
  tidy") rather than looking like it silently failed.

### 1d. COMMIT Group 1, then STOP. Post the report:
- The diagnosis verdict (i/ii/iii) with evidence.
- What you fixed, with before/after proof against .scratch/.
- python -c "import app" clean, route count.
- Then WAIT. Do not start Group 2 until this report is delivered.

================================================================================
## GROUP 2 — BUTTON / INTERACTION FEEDBACK  (after the gate)
================================================================================
Every action button in the app (scan, clean, fix, remove, optimize, toggle):
- Clear hover state and pointer cursor so it reads as clickable before click.
- Pressed/active visual state on click (immediate feedback).
- In-flight state: the button shows a spinner + verb ("Scanning…", "Cleaning…",
  "Optimizing…") and is DISABLED while the operation runs, so it can't be
  double-clicked and it's obvious something is happening.
- On completion: a toast / inline confirmation with the outcome.
- Apply consistently — audit static/js/app.js and the templates for every
  button that triggers a backend action; none should fire silently.

================================================================================
## GROUP 3 — ALL-IN-ONE: SCAN EVERYTHING + ONE-CLICK OPTIMIZE  (the headline)
================================================================================
A single front-door flow on the main dashboard:
- "Scan Everything" — one button runs all the scanners (deep-clean/junk, large
  files, duplicates, package/AI caches, clutter, startup impact, security
  posture) and aggregates results. Show unified progress while it runs.
- Unified recommendation view: one list of findings across all categories, each
  with size reclaimable, a plain-language benefit, and a SAFETY LABEL
  (safe / review / caution). SAFE items (temp, regenerable caches) pre-checked;
  REVIEW/CAUTION items (user files, large files, startup changes, anything
  with user data) UNCHECKED by default.
- "Optimize" — runs the selected set as one operation: one combined progress
  bar, one combined result summary (total reclaimed, per-category breakdown,
  Recycle Bin vs permanent, restore-point status, activity-log link).
- Reuse the existing scanners/cleaners and the Group 1 progress/result
  components; do NOT fork new clean logic. The one-click path goes through the
  SAME core/safety guardrails — safe pre-checked, risky explicit, restore point
  before any user-file batch.
- Read-only things (security posture) appear as findings-to-review, never auto-
  actioned.

================================================================================
## GROUP 4 — FULL VISUAL POLISH PASS
================================================================================
- Consistent button and card styling across every page (one component language,
  not per-page variation).
- Proper loading states / skeletons where data loads.
- Tighten spacing, hierarchy, and the dashboard so the whole app reads as
  "designed", not "functional". Keep the existing dark/tech aesthetic and the
  MTT branding; this is refinement, not a redesign.
- Make the primary actions (Scan Everything / Optimize) the clear visual focus
  of the dashboard.
- Banned-word rule still holds: no "10x", "accelerate", "speed up your AI",
  "boost", "supercharge" in any new copy. Honest verbs only.

================================================================================
## FINAL
================================================================================
- version.json -> 1.4.0, build 140. Confirm installer name reads
  MTT_InfiniteOptimizer_Setup_v1.4.0.exe. Update any in-app version display.
- Run the full test suite + banned-word audit; report pass/fail.
- Do NOT push, tag, genkey, or run build_installer.bat. ISSUER_PUBLIC_KEY_HEX
  stays "". AGENTS.md out of commits.
- Final report: Group 1 verdict + fix proof, per-group commit hashes, final
  route count, test results, banned-word result, and a ready/not-ready verdict
  for a v1.4.0 release.
