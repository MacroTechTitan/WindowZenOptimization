# Autonomous Batch — v1.7 "Files, Backup & Text Tools"

Build on the current shipped tree (v1.5.1 is live). A utilities-focused release:
an embedded Maximus PDF viewer, a COPY-ONLY backup-to-NAS tool, four small file
utilities, a set of local text tools, and two honesty/UX fixes carried in from
real-world testing (System Protection helper + removing a fabricated Wellness
input). Same doctrine as every prior batch: honest labels, reversible where
possible, nothing destructive without explicit selection + confirm, no
fabricated data, no magic-speedup claims.

PREREQUISITE: builds on top of the current main/release tree (v1.5.x line; if
v1.5.1 has shipped, build on it, else on v1.5.0 + the v1.5.1 fixes if present).
Confirm the version before starting and bump per FINAL. If the tree is below
1.5.0, STOP and report.

Target: any Windows desktop or Windows Server.

## Guardrails (unchanged — never weaken):
- User-file deletes -> Recycle Bin via core.safety; System Restore point before
  any batch user-file delete.
- Regenerable-cache permanent deletes stay behind the system-target allowlist.
- Reversible toggles log via core/activity_log + undo, store prior state.
- NOTHING destructive or state-changing runs without explicit user selection +
  confirm. Scheduled/automatic anything defaults OFF (opt-in only).
- The backup tool (#2) NEVER deletes any file on either the source or the
  destination — copy only, full stop. See its section.
- TESTING: destructive/state-changing behavior tested ONLY against .scratch/
  dummy files YOU created, or a dry run. Never a real delete/overwrite of a real
  user file as a test. Clean up after.
- Shell conventions (CLAUDE.md): loops/$(...)/pipes/awk-sed go in
  scripts/<verb>-<noun>.sh. Scratch in .scratch/ only.
- After each change: python -c "import app" clean; report running route count.
- Commit per feature with a clear message.
- BANNED WORDS: "10x", "accelerate", "speed up", "boost", "supercharge", any
  "N times faster", "like new". Honest verbs only.

================================================================================
## 1. EMBEDDED PDF VIEWER (Maximus PDF inside WindowZen)
================================================================================
- Add a "PDF Viewer" utility to WindowZen, POWERED BY Maximus PDF (Joseph's own
  free PDF product: view + print). This is first-party, so it's on-brand.
- FIRST STEP — inspect Maximus PDF's current form before integrating: it ships
  as a standalone install and/or a Chrome extension (confirm from the Maximus
  PDF codebase / repo). Choose the LIGHTEST integration that keeps WindowZen's
  base installer lean:
  * Preferred: reuse Maximus PDF's viewer component (if it's a web/pywebview
    view, embed the same viewer in a WindowZen pane) so it's genuinely built in.
  * Acceptable fallback: if Maximus PDF is a separate app, add an "Open in
    Maximus PDF" action that launches it (and offers a one-click install on
    first use, download-on-first-use to keep the base installer small).
- Scope matches Maximus PDF: VIEW + PRINT. No editing/annotation claims unless
  Maximus PDF actually does them. Honest about what it does.
- "Powered by Maximus (maximus.macrotechtitan.com)" attribution per Joseph's
  standing positioning, if it fits the UI.
- Report which integration path was taken and why.

================================================================================
## 2. BACKUP TO NAS / FOLDER — COPY ONLY, NEVER DELETE
================================================================================
- A one-way BACKUP tool: copy a chosen local folder to a destination (a UNC path
  like \\NAS\share\backup, a mapped network drive, or any local/external folder).
- COPY ONLY — the hardest rule in this batch: the tool NEVER deletes, moves, or
  removes any file on EITHER the source or the destination. No delete, no
  "mirror/purge", no delete-propagation, not even as an opt-in. New and changed
  files are copied to the destination; files that disappear from the source are
  LEFT in place at the destination. This removes the entire data-loss risk.
- Use Windows' own robocopy under the hood (reliable, battle-tested). Use copy
  flags only — explicitly NO /PURGE, NO /MIR, NO /MOVE. Use /E (include
  subdirs), /COPY flags for data+attributes, /R:n /W:n for retries, /XO or
  size/time to skip unchanged files, /DCOPY:T for dir timestamps. The command is
  built in scripts/<verb>-<noun>.sh per shell conventions.
- DRY-RUN PREVIEW FIRST: before any copy, run robocopy /L (list-only) and show
  the user exactly what WOULD be copied (file count, total bytes, a sample
  list). Nothing copies until the user confirms.
- Progress + result: show files copied, bytes copied, skipped-unchanged count,
  any errors, and the destination. Log to the activity log.
- Handle: destination unreachable (NAS offline) -> clear error, nothing
  attempted; permission denied -> report; long paths -> robocopy handles.
- Optional opt-in SCHEDULED backup via the existing scheduled-maintenance
  framework (off by default) — still copy-only. Empty-bin and other destructive
  scheduled actions remain separate; a scheduled backup never deletes.
- HONEST LABEL, verbatim intent: "Backup (one-way copy to another location or
  NAS). This copies your files to the destination. It never deletes anything,
  here or at the destination." Do NOT call it "sync" — sync implies two-way,
  which this is not.

================================================================================
## 3. SMALL FILE UTILITIES (all four)
================================================================================
Add to the Utilities area. Each preview-first and reversible/confirmed.

a) Batch file renamer:
   - Rename many files in a folder by a pattern (find/replace in name, add
     prefix/suffix, numbering, case change, strip characters). PREVIEW the full
     old->new list before applying; nothing renames until confirmed. Keep an
     UNDO (store the mapping; one-click revert). Skip/zero-pad collisions safely;
     never overwrite an existing file. Never touch system/hidden files unless
     explicitly included.

b) Disk-usage treemap ("What's taking space"):
   - Scan a chosen drive/folder and show a visual size breakdown (treemap or
     sorted nested bars) of what's using space, drill-down by folder. REPORT
     ONLY — any delete goes through the existing large-file finder / Recycle Bin
     path, not a new delete here. Pairs with the v1.5 large & duplicate finder.

c) Empty-folder cleaner:
   - Find truly empty folders (no files, no non-empty subfolders) under a chosen
     root. List them; user selects; removal goes to the Recycle Bin where
     possible (reversible), or a confirmed permanent remove for folders the bin
     can't hold. Never remove a folder that still contains anything. Skip
     system/protected paths.

d) Secure file shredder:
   - Permanently, unrecoverably delete a USER-CHOSEN file (overwrite then
     delete). This is the ONE intentionally-destructive tool: it must have a hard
     confirm with a verbatim warning "This permanently destroys the file. It
     cannot be recovered, and it does NOT go to the Recycle Bin." Only files the
     user explicitly picks; never a folder-wide or pattern-based shred in v1;
     hard denylist of system/Windows/Program Files paths. Log it.

================================================================================
## 4. LOCAL TEXT TOOLS
================================================================================
A "Text Tools" utilities panel. EVERYTHING RUNS LOCALLY — no text or data leaves
the machine; state that plainly in the UI (these handle email lists, so privacy
matters). Paste-in / file-in, result shown + copy-to-clipboard + save-to-file.

a) Email text cleanup:
   - Clean up pasted email text: strip quoted reply chains (> marks, "On ...
     wrote:" blocks), remove signatures/footers, collapse extra blank lines, fix
     hard-wrapped line breaks from forwarded mail, trim trailing whitespace.
     Show before/after; copy result.

b) CSV email-list combine:
   - Combine multiple CSV files (or pasted lists) of email addresses into one:
     merge, DEDUPE (case-insensitive), validate basic email format (flag/drop
     invalid, report how many), optionally keep an associated name/column.
     Output one clean CSV + a summary (total in, duplicates removed, invalid
     dropped, total out). LOCAL ONLY — this never uploads or sends anything.

c) Text case converter: UPPER / lower / Title / Sentence case on pasted text.

d) Remove duplicate lines: dedupe lines in pasted text (optional trim + case-
   insensitive), report how many removed.

e) Find & replace: find/replace across pasted text (plain + optional regex),
   with a match count before applying.

f) Column / CSV splitter: split a pasted delimited block into columns, or extract
   one column, with a chosen delimiter.

All text tools are read-in/transform/output — no file deletion, no network.
Keep them simple and honest; don't over-promise parsing of malformed input
(report what it couldn't parse rather than guessing).

================================================================================
## 5. HONESTY & UX FIXES (carried in from real-world testing)
================================================================================
Two fixes found while using the app. Both small, both matter.

a) System Protection detect + offer-to-enable (replaces a dead-end):
   - Current behavior: when WindowZen tries to create a System Restore point and
     Windows refuses (System Protection off, or not elevated), it shows "Nothing
     was changed — a System Restore point could not be created" and only offers
     "Continue without a restore point." That's a confusing wall.
   - New behavior: DETECT why the restore point failed and offer a clear path:
     * If System Protection is OFF for the system drive: offer a one-click "Turn
       on System Protection" that runs the supported enable (Enable-ComputerRestore
       for the drive) — this needs elevation, so it prompts for admin (UAC). After
       enabling, retry the restore point.
     * If the app simply isn't elevated: say so and offer "Restart WindowZen as
       administrator."
     * If Windows already made a restore point in the last 24h (rate limit):
       explain that an existing recent restore point already covers this, and
       continuing is fine.
   - Keep the existing "Continue without a restore point" as the explicit opt-out.
   - Honest, specific messages — tell the user which of the three it is, don't
     show a generic failure. Needs elevation to enable Protection; handle the
     decline cleanly. Log the action.
   - NEVER disable System Protection, and never delete restore points here —
     WindowZen depends on restore points for its own safety model.

b) Remove invented "idle minutes" from the Wellness score (honesty bug):
   - scanners/system.py update_wellness() (~line 321) adds RANDOM "idle minutes"
     that feed the Wellness score — a fabricated value presented as real. This is
     the same class of problem as the registry fabrication fixed in v1.5.1.
   - Remove the random generation entirely. Either compute idle time from a REAL
     source (actual system idle time via the Windows API, GetLastInputInfo) or
     drop idle-minutes from the Wellness score and recompute the score from only
     real, measured inputs. Do NOT present any randomly-generated or estimated
     number as a measured one anywhere in the Wellness feature.
   - Add a test asserting the Wellness score uses no random/fabricated inputs
     (rigging random produces no change in the reported values).

================================================================================
## FINAL
================================================================================
- version.json -> 1.7.0, build 170. Confirm installer name reads
  MTT_InfiniteOptimizer_Setup_v1.7.0.exe. Update in-app version display.
- Run full test suite + banned-word audit; report pass/fail and route count;
  python -c "import app" clean.
- Do NOT push, tag, genkey, or run build_installer.bat. ISSUER_PUBLIC_KEY_HEX
  stays "". AGENTS.md out of commits.
- CONFIRM before shipping #1: how Maximus PDF actually ships, and which
  integration path was used (embedded component vs. launch/install). If Maximus
  PDF can't be reached/inspected, ship #1 behind a clear "install Maximus PDF"
  state rather than faking a viewer, and report it.
- The backup tool (#2) copy-only rule is non-negotiable: tests must prove no
  robocopy /MIR, /PURGE, or /MOVE is ever issued, and that a file removed from
  source is NOT removed from destination.
- Final report: per-feature commit hashes, route count, test + banned-word
  results, the Maximus PDF integration decision, anything left report-only/
  stubbed, and a v1.7.0 ready/not-ready verdict.
