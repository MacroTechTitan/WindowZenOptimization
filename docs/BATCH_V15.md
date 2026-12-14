# Autonomous Batch — v1.5 "Update, Scan, Network, Boot & Real Performance"

Make WindowZen genuinely useful and self-sustaining: it updates itself, scans
for real known malware (honestly scoped), gives real network diagnostics,
surfaces what's actually eating memory/bandwidth, and does the material
performance work that actually moves a Windows machine — plus a curated list of
genuinely useful free tools. NO snake oil: diagnostics report real numbers;
nothing claims to "make your internet/PC X times faster." WindowZen cleans,
tunes, measures, and reports — it doesn't promise magic.

PREREQUISITE: this batch builds ON TOP of v1.4 (the cleaner-honesty fix,
button/interaction polish, one-click Optimize). v1.4 must be committed in the
working tree before starting. Confirm HEAD includes the v1.4 work (version
should read 1.4.x and the shared clean result panel + Scan Everything flow
should exist) before beginning. If the tree is still at 1.3.0, STOP and say so.

Target: any Windows desktop or Windows Server, home + prosumer.

## Guardrails (unchanged — never weaken):
- User-file deletes -> Recycle Bin via core.safety.send_to_recycle_bin.
- System Restore point before any batch user-file delete.
- Regenerable-cache permanent deletes stay behind the system-target allowlist.
- Every reversible toggle (service disable, etc.) logs via core/activity_log +
  undo, stores prior state for exact restore, and has a hard denylist of
  critical Windows services/processes it will never touch.
- NOTHING destructive or state-changing runs without explicit user selection +
  confirm. Scheduled/automatic anything defaults to OFF (opt-in only).
- ClamAV findings are QUARANTINED (moved to an isolated, reversible quarantine
  folder), never auto-deleted. A false positive must never brick anything.
- TESTING: destructive/state-changing behavior tested ONLY against .scratch/
  dummy files or resources YOU created. Never a real delete/kill/disable of a
  real user file, process, or system service as a test. Clean up after.
- Shell conventions (CLAUDE.md): loops/$(...)/pipes/awk-sed go in
  scripts/<verb>-<noun>.sh. Scratch in .scratch/ only.
- After each change: python -c "import app" clean; report running route count.
- Commit per feature with a clear message.
- BANNED WORDS in any new copy: "10x", "accelerate", "speed up your AI/PC/
  internet", "boost", "supercharge", any "N times faster". Honest verbs only:
  clean, reclaim, measure, check, report, tune, disable, scan.

Work against existing modules — extend, don't rebuild: routes/network.py,
scanners/network.py, scanners/system.py, routes/metrics.py, core/safety.py,
core/activity_log.py, core/util.py, cleaners/* (reuse the file walker for the
large/dup finder and leftover finder), the App Manager, the v1.4 shared result
panel. 14 feature groups total.

================================================================================
## 1. IN-APP UPDATE SYSTEM (backbone — do first)
================================================================================
- On launch (and on demand from an "Updates" panel), check the latest GitHub
  Release: GET the releases/latest for MacroTechTitan/WindowZenOptimization,
  compare its tag to the local version in version.json.
- If newer: show "Update available: vX.Y.Z" with release notes, a Download
  button, and a Remind-me-later. On download: pull the signed
  MTT_InfiniteOptimizer_Setup_vX.Y.Z.exe from the release asset to a temp
  location, VERIFY its Authenticode signature with signtool (must be signed by
  Macro Tech Titan, Inc. / the known cert thumbprint) BEFORE offering to run it.
  Refuse to run an unsigned or wrong-signer installer.
- Launch the verified installer (user confirms); the installer handles the
  in-place upgrade. Never auto-install silently.
- Honest states: up to date / update available / check failed (offline).
- An existing /api/updates/check route may exist — extend it; don't duplicate.
- Signature verification is the security crux: do not skip it. A tampered
  installer must be caught and refused.

================================================================================
## 2. CLAMAV ON-DEMAND MALWARE SCANNER (real, honestly scoped)
================================================================================
- Use ClamAV (open-source, Cisco Talos). DELIVERY: download-on-first-use —
  keep the installer lean; when the user first opens the scanner, download the
  Windows ClamAV engine + signature DB (freshclam) to the app's data dir, with
  a clear "downloading scanner components (~NNN MB)" progress UI. Needs internet
  on first use; offline after, until DB refresh.
- Scan is ON-DEMAND: user picks a folder / Downloads / a file; runs clamscan
  against it; shows progress + results.
- Findings are QUARANTINED: move the flagged file to an isolated quarantine
  folder (reversible — user can restore or permanently delete). Show the
  detection name. NEVER auto-delete.
- freshclam updates the signature DB (on demand + optional opt-in schedule,
  default off).
- HONEST SCOPE LABELS in the UI, verbatim intent: "On-demand scan for KNOWN
  threats using the ClamAV open-source database. This is not real-time
  protection and does not replace a full antivirus — it catches known malware
  with a signature." No "protects you", no "antivirus" claim without the
  on-demand/known-signature qualifier.
- Elevation: scanning user folders needs no admin; scanning system locations
  may. Handle the access-denied case cleanly.
- Report-only on detection beyond quarantine: do not attempt "disinfection".

================================================================================
## 3. NETWORK TOOLKIT (real diagnostics)
================================================================================
One "Network" pane consolidating:
- Internet speed test: real download/upload/latency against a public endpoint
  (Cloudflare speed test endpoints or an open library). Show Mbps down/up +
  ping ms. Framed as a MEASUREMENT of the connection, not something WindowZen
  improves.
- Ping / traceroute to a user-entered host.
- "My connection": public IP, local IP(s), adapter list, gateway, DNS servers.
- Fold in the EXISTING Internet Optimizer tools (flush/release/renew DNS, DNS
  benchmark, MTU probe, DNS presets) — reuse, don't rebuild.
- All read/diagnostic except the existing DNS actions, which keep their current
  guardrails (deep reset still behind its reboot warning).

================================================================================
## 4. NETWORK & MEMORY ACTIVITY MONITOR (what's using my PC right now)
================================================================================
- Per-process NETWORK activity: list processes with active network connections
  (owning process, remote host/port, state) via the connection table; where
  Windows exposes per-process network counters, show bytes/rate. LABEL
  HONESTLY as "network activity" — Windows has no clean perfect per-app Mbps
  API, so don't present an estimate as exact. Reuse scanners/network.py +
  ai_ports.py patterns.
- Top processes by MEMORY and CPU: a general "what's using my RAM/CPU right
  now" table (name, RAM, CPU%, PID). Extend scanners/system.py / the existing
  process dashboard; don't fork.
- Read-only. Any "end task" goes through the existing confirmed, denylisted
  process path — never a broad kill.

================================================================================
## 5. BACKGROUND SERVICE / SCHEDULED-TASK AUDIT (NEW material perf win)
================================================================================
- Enumerate non-Microsoft background services + scheduled tasks (auto-updaters,
  telemetry, helper services from installed apps) with their status, what
  installed them, and resource footprint where available.
- Let the user DISABLE selected ones reversibly (set service start type to
  Manual / disable the scheduled task — never delete), logged + undoable,
  storing prior state for exact restore.
- HARD DENYLIST of critical Windows + security services (never offered for
  disable): Windows Update core, Defender, WinDefend, BITS-if-needed, audio,
  network, etc. — be conservative; when unsure, don't offer it.
- HONEST framing: "These run in the background and start automatically.
  Disabling unneeded ones frees memory and reduces startup load" — real and
  measurable (fewer running services = less RAM/CPU). No "speed up" multiplier.
- Needs elevation for service changes; handle the non-admin case clearly.

================================================================================
## 6. SSD TRIM + DRIVE HEALTH (NEW, uses Windows' own mechanisms)
================================================================================
- Report each drive: type (SSD/HDD), SMART health status (OK / warning), free
  space, and TRIM status.
- Offer to run Windows' own retrim (Optimize-Volume -ReTrim) on SSDs — this is
  the real, safe maintenance op Windows itself does. Report result.
- HDDs: report fragmentation / health only; do not aggressively defrag by
  default (modern Windows handles this).
- Honest: "runs Windows' own drive optimization" — not a magic speedup.

================================================================================
## 7. UNUSED APP DETECTOR + LEFTOVER FILE FINDER
================================================================================
- Unused apps: list installed apps with size, install date, and LAST-USED date
  where Windows exposes it; flag "not opened in N months, X GB". REPORT ONLY —
  uninstall goes through the EXISTING App Manager (elevated uninstall), not a
  new delete path.
- Leftover/orphaned files: empty dirs, orphaned %AppData%/%ProgramData% folders
  for apps confirmed uninstalled, leftover installer files, old logs. Extend
  the existing clutter finder. Report -> Recycle Bin for anything user-
  reachable; allowlist for regenerable. Conservative — cross-ref the uninstall
  registry; when unsure, don't flag.

================================================================================
## 8. USEFUL FREE TOOLS RESOURCE
================================================================================
- A curated in-app panel (and a simple data file, e.g. static/branding/
  useful_tools.json, editable without code) listing genuinely useful FREE
  tools/sites: speed test sites, DNS checkers, password managers, Windows
  troubleshooting resources, etc. Each: name, one-line what-it-does, URL.
- Links open in the SYSTEM browser, not the app webview.
- First-party-honest: no deceptive affiliate framing, no fake endorsements.
  Just genuinely useful free resources.

================================================================================
## 9. HANDY UTILITIES (small, low-risk, honest)
================================================================================
A "Utilities" panel grouping small genuinely-useful tools:
- Built-in Notepad: a simple scratchpad that saves to ONE text file in the
  app's data dir (load on open, save on change/button). No multi-file manager,
  no risk. Just a quick notes box that persists.
- System Audit Log page: surface the EXISTING core/activity_log.py as its own
  viewable, filterable, exportable page — a full system-wide audit trail of
  everything WindowZen has done (scans, cleans, disables, quarantines, toggles),
  with timestamps. Reuse routes/activity_log.py; don't build a parallel log.
- Checksum + Password util ("Checksums & Passwords"):
  * Checksum/hash verifier: compute MD5 / SHA-1 / SHA-256 of a pasted string or
    a selected file; let the user paste an expected hash to verify a download's
    integrity (match / no-match indicator). Read-only, safe.
  * Secure password generator: generate a strong random password with
    user-chosen length and character sets (upper/lower/digits/symbols), using a
    cryptographically secure RNG (secrets module). Copy-to-clipboard.
  * Do NOT present SHA-256 of a password as "secure storage" or imply the app
    stores passwords. These are a checksum tool and a generator, nothing more.
- Empty Recycle Bin: one-click empty, showing the actual reclaimed size
  (measure before/after). Confirm dialog (it's permanent by nature).
- Copy System Specs: one click copies a plain-text summary (CPU, RAM, GPU, OS
  version + build, disk) to the clipboard — handy for support requests / bug
  reports. Reuse scanners/system.py. Read-only.
All read-only or clearly-confirmed; the only destructive one is Empty Recycle
Bin, which is inherently permanent and gets an explicit confirm.

================================================================================
## 10. STARTUP MANAGER (biggest felt perf win)
================================================================================
- Enumerate everything that auto-launches at boot/logon, from all the real
  sources: HKCU + HKLM ...\Run and RunOnce registry keys, the per-user and
  all-users Startup folders, and logon-triggered Scheduled Tasks. For each:
  name, publisher where available, command/target path, source (which key/
  folder/task), and last-measured startup impact where Windows exposes it
  (the same data Task Manager's Startup tab reads).
- Let the user DISABLE selected items reversibly — never delete the underlying
  program. Disable = the standard reversible mechanism per source (clear/park
  the Run value with its prior value stored for exact restore; move a Startup-
  folder shortcut to an app-managed "disabled" holding dir; disable the logon
  Scheduled Task). Every change logs via core/activity_log + undo, stores prior
  state for exact restore.
- HARD DENYLIST: never offer to disable OS/security/driver-critical startup
  items (Defender, audio/graphics driver helpers that Windows needs, security
  agents, anything under a Microsoft/Windows path). Conservative — when unsure,
  show it as "system (not recommended to disable)" and don't make it a one-click
  toggle.
- Needs elevation for HKLM + all-users items; handle the non-admin case (offer
  only the HKCU/per-user items, label the rest "requires admin").
- HONEST framing: "These start automatically when Windows boots. Disabling ones
  you don't need shortens boot time and frees memory." Real and measurable —
  no "N times faster boot" claim.

================================================================================
## 11. LARGE & DUPLICATE FILE FINDER
================================================================================
- Large files: scan a user-chosen drive/folder for the biggest files, grouped
  and sorted by size, with path + size + last-modified. Report only; the user
  picks what goes to Recycle Bin.
- TRUE duplicate finder: group files by CONTENT, not name — size pre-filter,
  then a cryptographic hash (SHA-256) of matching-size candidates to confirm
  real duplicates. Show each duplicate set with total reclaimable space; let the
  user keep one and send the rest to Recycle Bin.
- Everything user-reachable goes to Recycle Bin via core.safety; never a hard
  delete of a user file. System Restore point before a batch delete, per the
  guardrails. Allowlist still governs regenerable-cache permanent deletes.
- Conservative skip list: never flag or touch anything under Windows/, Program
  Files, system dirs, or the app's own data; skip in-use/locked files cleanly.
- Pairs with #7 (leftover finder) — reuse the same scan/walk + result-panel
  plumbing; don't fork a second file walker.

================================================================================
## 12. PRIVACY CLEANER (hygiene + space, honestly scoped)
================================================================================
- One pane to clear, with per-category checkboxes (nothing runs unselected):
  * Browser data for installed browsers (Chrome / Edge / Firefox): cache,
    cookies, history, download history — per browser, user-selectable. Detect
    which browsers are present; skip the rest. Warn that clearing cookies signs
    the user out of sites.
  * Windows traces: recent-documents (Recent Items), Run MRU, Explorer
    address-bar / search history, Activity History / timeline data, clipboard
    history, thumbnail cache.
- All of this is per-user cache/MRU data -> permanent clear is appropriate and
  matches how Windows' own "clear" buttons work; these go behind the regenerable
  allowlist (they regenerate). Still: explicit selection + confirm, and show
  what was cleared + bytes reclaimed in the shared result panel.
- Close-the-browser handling: if a browser is running, warn that some files are
  locked and will be skipped; never force-kill a browser.
- HONEST SCOPE LABEL, verbatim intent: "Clears local traces and frees space on
  THIS PC. This is privacy hygiene — it does not make you anonymous online and
  does not affect what websites, your network, or your ISP can see." No
  "protect your privacy" / "stay anonymous" overclaim.

================================================================================
## 13. POWER & THERMAL PANEL (diagnostic, reversible)
================================================================================
- Show the current Windows power plan and let the user switch among the real
  installed plans (Balanced / High performance / Ultimate Performance where
  present) via powercfg — reversible, one click back. Don't invent custom plans.
- Battery health report (laptops): generate Windows' own `powercfg
  /batteryreport`, parse design-capacity vs full-charge-capacity and recent
  usage, and surface the key numbers (wear %, cycle info where available). Link
  to open the full HTML report. Desktops with no battery: hide this cleanly.
- CPU temperature + throttle status WHERE the hardware/OS exposes it (many
  machines don't expose temps without a vendor driver). If unavailable, say so
  honestly — "temperature sensors not available on this system" — never show a
  fabricated number.
- Read-only except the power-plan switch, which is a standard reversible Windows
  setting. Honest: reports what Windows/the hardware reports; no "cool down your
  PC" / "optimize power" magic.

================================================================================
## 14. SCHEDULED MAINTENANCE (set-and-forget, opt-in only)
================================================================================
- Let the user opt IN to having WindowZen auto-run a chosen SAFE subset on a
  schedule, via a Windows Scheduled Task the app creates (so it runs even when
  the app's closed). Allowed actions are limited to the safe, reversible/
  regenerable set ONLY: temp/cache clean (allowlisted targets), empty Recycle
  Bin, SSD retrim. NEVER service/startup disables, uninstalls, duplicate
  deletes, or anything needing per-item user judgment.
- UI: pick which safe actions, pick frequency (e.g. weekly/monthly), see the
  next run time. Creating/editing/removing the schedule is all in-app and fully
  removable (deletes the Scheduled Task clean).
- DEFAULT OFF — opt-in only, per the guardrails. The scheduled run logs every
  action to the audit log (#9) so the user can see exactly what ran unattended.
- A scheduled run still respects the allowlist and Recycle-Bin rules; empty-bin
  in a scheduled run is the one permanent op and must be something the user
  explicitly enabled for the schedule.
- Needs the task to run with the right privileges for retrim; handle/adjust and
  state clearly if elevation isn't available.

================================================================================
## FINAL
================================================================================
- version.json -> 1.5.0, build 150. Confirm installer name reads
  MTT_InfiniteOptimizer_Setup_v1.5.0.exe. Update in-app version display.
- Run full test suite + banned-word audit; report pass/fail.
- Do NOT push, tag, genkey, or run build_installer.bat. ISSUER_PUBLIC_KEY_HEX
  stays "". AGENTS.md out of commits.
- NOTE: the TitanShield security widget is deliberately NOT in this batch — it
  depends on TitanShield (separate project) existing with a feed endpoint first.
  Do not build it here.
- Registry cleaner is deliberately OUT.
- Final report: per-feature commit hashes, final route count, test + banned-word
  results, anything left report-only because a tool/DB was absent on the build
  machine (e.g. ClamAV not installed -> the download-on-first-use path tested
  against a stub), and a v1.5.0 ready/not-ready verdict.
