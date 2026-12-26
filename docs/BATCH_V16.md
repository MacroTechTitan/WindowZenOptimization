# Autonomous Batch — v1.6 "Shield, Debloat, Diagnose & Reclaim"

Build on v1.5. Five groups: (A) surface TitanShield's open-source threat intel
inside WindowZen as a live security summary, (B) a reversible Windows debloat +
telemetry-control panel, (C) a health-trend dashboard so the user sees the
result of cleaning over time, (D) a Resource Diagnostics panel that explains why
the machine is loaded right now and offers reversible confirmed fixes, and (E) a
Reclaim & Reset group of genuine space-reclaim / network-reset tools using
Windows' own supported mechanisms. Same doctrine as every prior batch: honest
numbers, reversible changes, nothing destructive without explicit selection +
confirm, no magic-speedup claims.

PREREQUISITE: builds ON TOP of v1.5 (updater, ClamAV scanner, network toolkit,
activity monitor, service/startup audit, TRIM/health, unused-app + leftover
finder, free-tools, utilities, startup manager, large/dup finder, privacy
cleaner, power/thermal, scheduled maintenance). v1.5 must be committed and the
tree must read 1.5.x before starting. If the tree is at 1.4.x or earlier, STOP
and report — do not build v1.6 on a v1.4 tree.

Target: any Windows desktop or Windows Server, home + prosumer.

## Guardrails (unchanged — never weaken):
- User-file deletes -> Recycle Bin via core.safety.send_to_recycle_bin.
- System Restore point before any batch user-file delete AND before any
  debloat/app-removal or telemetry change that alters system state.
- Regenerable-cache permanent deletes stay behind the system-target allowlist.
- Every reversible toggle (debloat removal, telemetry setting, service, startup)
  logs via core/activity_log + undo, stores prior state for exact restore, and
  honors a hard denylist of critical Windows/security components it never
  touches.
- NOTHING destructive or state-changing runs without explicit user selection +
  confirm. Scheduled/automatic anything defaults OFF (opt-in only).
- TitanShield intel is DISPLAY + user-initiated action only. WindowZen never
  auto-blocks, auto-quarantines, or phones home silently. It shows the intel and
  what (if anything) on this machine matches; any action the user takes is
  explicit and reversible.
- TESTING: destructive/state-changing behavior tested ONLY against .scratch/
  dummy files/resources YOU created, or a dry-run mode. Never a real
  remove/disable/registry-write of a real app, service, or setting as a test.
  Clean up after.
- Shell conventions (CLAUDE.md): loops/$(...)/pipes/awk-sed go in
  scripts/<verb>-<noun>.sh. Scratch in .scratch/ only.
- After each change: python -c "import app" clean; report running route count.
- Commit per feature with a clear message.
- BANNED WORDS in any new copy: "10x", "accelerate", "speed up your AI/PC/
  internet", "boost", "supercharge", any "N times faster". Honest verbs only:
  clean, reclaim, measure, check, report, tune, disable, remove, scan, review.

Work against existing modules — extend, don't rebuild: core/safety.py,
core/activity_log.py, core/state.py, scanners/system.py, the App Manager, the
shared result panel, the v1.5 updater/network/service-audit/startup modules.

================================================================================
## 1. TITANSHIELD THREAT-INTEL WIDGET (the deferred flagship)
================================================================================
- WindowZen pulls TitanShield's PUBLIC open-source threat-intel feed from its
  feed endpoint (shield.macrotechtitan.com — confirm the exact public JSON feed
  URL before coding; if the endpoint does not exist yet, build against a clearly
  documented stub + a feed_url config value, and leave the widget behind a
  "feed not configured" empty state rather than inventing data).
- Display a SECURITY SUMMARY widget: counts + recency of known-malicious
  indicators in the feed (malicious IPs, domains, phishing hosts, recent CVE/KEV
  items — whatever the feed actually provides). Honest "last updated" timestamp;
  if the feed is stale or unreachable, say so plainly.
- LOCAL CORRELATION (read-only, honestly scoped): cross-reference the feed's
  malicious IP/domain indicators against the machine's CURRENT active network
  connections (reuse the v1.4/v1.5 connection table + ai_ports patterns). If a
  live connection's remote host matches a known-bad indicator, flag it in the
  summary with the owning process. DO NOT claim real-time protection — label it
  "on-demand check of your current connections against the TitanShield list."
- Any action on a flagged connection goes through the EXISTING confirmed,
  denylisted process path (end task) — never an automatic kill, never a firewall
  write in this batch.
- HONEST SCOPE LABEL, verbatim intent: "This shows open-source threat
  intelligence from TitanShield and checks your current connections against it.
  It is an on-demand check, not real-time protection or a firewall."
- A matching summary tile can appear on the dashboard; link to a full
  TitanShield panel. NO fabricated threat counts, NO fake "you are protected"
  badges. If nothing matches, say "no matches found in your current
  connections" — which is the honest, common case.
- Caching: cache the feed locally with its timestamp so the widget works briefly
  offline; refresh on demand + optional opt-in schedule (default off).

================================================================================
## 2. WINDOWS DEBLOAT + TELEMETRY CONTROLS (reversible)
================================================================================
- DEBLOAT: enumerate removable preinstalled / Store bloatware (consumer apps
  like Xbox game bar components, consumer Teams, Clipchamp, Solitaire, 3D
  Viewer, bundled OEM apps, etc.) with name, size, and publisher. Let the user
  REMOVE selected ones via the supported Appx/winget uninstall path. Report what
  was removed and reclaimed space.
  * HARD DENYLIST: never offer to remove OS-critical or security components,
    Store/WinGet infrastructure, .NET/runtime packages, Edge WebView2, anything
    other apps depend on, or anything under a Microsoft/Windows-critical path.
    Conservative — when unsure, don't offer it; label questionable items
    "system (not recommended)".
  * Restore note: many of these are reinstallable from the Store; state that
    honestly in the UI (reversible by reinstall, not a true system-restore undo),
    and still take a System Restore point before a batch removal.
- TELEMETRY / PRIVACY SETTINGS: a reversible panel of well-known Windows privacy
  toggles (diagnostic data level, advertising ID, activity history upload,
  tailored-experiences, suggested content, app-launch tracking). Each toggle:
  shows current state, lets the user change it, STORES the prior value, logs it,
  and offers exact one-click restore. Registry/policy writes only to documented,
  user-scope-safe keys — NO aggressive "privacy hardening" that breaks Windows
  Update, Defender, or Store. Critical keys on a denylist.
  * HONEST framing: "Adjusts documented Windows privacy and telemetry settings.
    These are reversible. This reduces background data collection; it is not
    anonymity and does not replace Windows' own settings." No "speed up" claim —
    debloat frees space + reduces installed-app count; telemetry is privacy, not
    performance.
- Needs elevation for most removals + machine-scope settings; handle the
  non-admin case clearly (offer only user-scope items, label the rest "requires
  admin").
- Everything here is the highest-risk surface in the app — be maximally
  conservative, dry-run previewable, and fully logged/undoable.

================================================================================
## 3. HEALTH-TREND DASHBOARD (see the result over time)
================================================================================
- Persist a small local history (app data dir, JSON — reuse core/state.py
  patterns, never user files) of key machine-health metrics captured each time
  the user runs a scan/clean: free disk space per drive, startup item count,
  running-service count, total reclaimed-this-run, boot time where available.
- A DASHBOARD showing these over time: simple sparkline/line trends (free space
  trending up after cleans, startup count down after disabling items, space
  reclaimed per run). Honest — it's the user's own measured history, not a score
  out of 100 and not a fabricated "health grade".
- A single plain "last cleanup" summary tile: when, how much reclaimed, what
  changed.
- Optional: let the user clear their history. Read-only otherwise. No cloud, no
  upload — the history stays on the machine.
- This is the retention + motivation feature: it turns one-off cleans into
  visible progress. Keep it truthful: show real numbers, label gaps honestly
  (e.g. "boot time not available on this system").

================================================================================
## 4. RESOURCE DIAGNOSTICS — "Why is my PC slow right now?"
================================================================================
A live diagnostics panel that detects the real, common causes of high memory /
CPU / disk use and offers a REVERSIBLE, CONFIRMED fix for each. This is the
differentiator: most cleaners clear temp files; this one explains WHY the
machine is loaded right now and offers to address the actual cause.

DOCTRINE FOR THIS WHOLE PANEL (non-negotiable):
- Detect -> explain in plain language -> one-click apply, ONLY on an explicit
  button press with a clear warning of what the fix does. NOTHING in this panel
  runs silently or in a background/scheduled batch. No opt-in auto-run here —
  every fix is user-initiated and confirmed, even the "safe" ones.
- Every fix stores prior state, logs to the audit log, and is reversible (or, if
  a fix cannot be auto-undone, say so plainly before applying).
- Hard denylist of critical Windows/security services/processes stands; when a
  detection is uncertain, report it, don't offer a one-click change.
- Honest labels: it reports what Windows/the hardware reports and explains the
  cause. No "speed up"/"boost" claims — the value is diagnosis + a real,
  reversible fix.

Detections + offered fixes (each a row in the panel; show the live measurement
that triggered it, e.g. "vmmemWSL is using 12.4 GB"):

1. WSL2 / vmmemWSL memory growth (the common dev-machine case):
   - Detect: a WSL2 VM process (vmmemWSL / vmmem) holding a large share of RAM.
   - Fix part A — write a memory cap to %USERPROFILE%\.wslconfig ([wsl2]
     memory=, swap=), with user-chosen values and a sensible default based on
     total RAM (e.g. cap at ~50-60% of physical RAM). If .wslconfig exists, SHOW
     the current contents, back it up, and MERGE — never blind-overwrite. This
     write alone is safe and reversible (restore the backup).
   - Fix part B — apply it with `wsl --shutdown`. THIS IS THE DANGEROUS STEP:
     it closes EVERYTHING running in every WSL distro instantly (unsaved work,
     running containers, dev servers — no undo). It MUST be a separate, explicit
     confirm with a verbatim warning: "This closes everything currently running
     in WSL, including unsaved work and running containers. Save your work
     first." Offer "write config only, I'll restart WSL myself" as the default,
     safer path. NEVER run wsl --shutdown without this explicit confirm. NEVER in
     a scheduled/background run.

2. Docker Desktop VM memory (same engine as WSL2):
   - Detect: Docker Desktop's WSL2 backend holding large RAM.
   - Fix: same .wslconfig cap path as #1 (Docker uses the same wsl2 limits);
     same dangerous-restart warning for applying it. Point the user at Docker
     Desktop's own resource settings as the alternative.

3. Runaway / leaking process (one process eating huge RAM):
   - Detect: a single non-critical process above a high-RAM threshold.
   - Fix: route through the EXISTING confirmed, denylisted end-task path —
     "<process> is using X GB. End it?" Safe & reversible (relaunch the app).
     Never offer to end a denylisted/critical/system process.

4. Standby / cached memory filling RAM:
   - Detect: large standby (cached) memory with low available.
   - Fix: clear the standby list via the supported Windows mechanism. Safe —
     the cache regenerates. Explain it's a cache, not a leak.

5. SysMain (Superfetch) disk/CPU thrashing:
   - Detect: SysMain high disk/CPU at idle.
   - Fix: set the SysMain service to Manual (reversible, stores prior state) via
     the existing v1.5 service-audit mechanism. Honest note: helps on some
     machines (esp. HDD), neutral on others.

6. Windows Search indexer (SearchIndexer) pegging disk/CPU:
   - Detect: SearchIndexer sustained high disk/CPU.
   - Fix: offer to pause indexing or rebuild the index via the supported
     mechanism — reversible. Explain the tradeoff (search gets slower until it
     re-indexes).

7. Too many startup programs (high idle load / slow boot):
   - Detect: large startup-item count / high measured startup impact.
   - Fix: deep-link to the v1.5 Startup Manager (don't duplicate it) with the
     heavy items pre-highlighted. Reversible there.

8. Page file / low-RAM pressure:
   - Detect: low physical RAM + heavy page-file use.
   - REPORT ONLY. Explain what's happening and the options (add RAM, let Windows
     manage the page file); do NOT auto-change page-file settings — too risky.

Panel summary: a plain-language "here's what's loading your machine right now"
list, each item with its live number, a one-line explanation, and (where one
exists) a single confirmed, reversible fix button. If nothing notable is found,
say so honestly — "no unusual resource pressure detected right now."

================================================================================
## 5. RECLAIM & RESET (Windows' own supported mechanisms, reversible/confirmed)
================================================================================
A group of genuine space-reclaim and reset tools. Every one uses WINDOWS' OWN
supported mechanism (netsh, DISM, cleanmgr/Storage Sense APIs, powercfg,
vssadmin) — WindowZen never hand-deletes system internals. Each is report-first,
then an explicit confirmed action; the ones needing admin or a reboot say so up
front. Honest framing throughout: this reclaims real space and resets real
Windows components; no "speed up" claims.

Check each item's prerequisites and skip cleanly (with an honest "not applicable
/ requires admin" note) when unavailable.

1. Network stack reset (the "my internet is broken" fix):
   - Offer `netsh winsock reset` + `netsh int ip reset` (TCP/IP stack reset).
   - This is a RESET, not a cleanup: it clears Winsock LSPs and resets the IP
     stack, and REQUIRES A REBOOT to take effect. Confirm explicitly with a
     verbatim warning: "This resets Windows' network stack and requires a
     restart. Do this only if your connection is broken." Needs admin.
   - Report-only preview of what it does before running. Reversible only by
     reconfiguring; say so. Keep the existing lighter DNS flush/renew tools
     separate — this is the heavier option.

2. Game & launcher cache cleanup:
   - Detect installed launchers (Steam, Epic, GOG, Xbox/Microsoft Store games,
     Battle.net) and clean their regenerable caches: shader caches, download
     caches, old game installers/depots where safe. Report size per launcher;
     user selects.
   - Regenerable -> allowlist permanent delete OR Recycle Bin; show real bytes.
     NEVER touch save games, game installs themselves, or config — caches only.
     Conservative: if unsure a path is a cache, don't offer it.

3. Windows Update cache cleanup:
   - Clean SoftwareDistribution\Download and superseded update files via the
     supported path (stop wuauserv, clear Download, restart service) OR via
     cleanmgr/Storage Sense update-cleanup. Report size. Needs admin.
   - Honest: these re-download if needed; safe to clear.

4. Component store cleanup (WinSxS) — Windows' own tool:
   - Run `DISM /Online /Cleanup-Image /StartComponentCleanup` (optionally
     /AnalyzeComponentStore first to report reclaimable size). This is Microsoft's
     own supported cleanup — do NOT hand-delete WinSxS. Report before/after.
     Needs admin. Can take minutes; show progress honestly.

5. Windows.old / upgrade leftovers:
   - Detect Windows.old and feature-update leftovers (often 10-30+ GB). Offer
     removal via the supported Storage Sense / cleanmgr path (NOT a manual
     recursive delete of system folders). Warn it removes the ability to roll
     back the last Windows upgrade. Needs admin.

6. Hibernation file (hiberfil.sys):
   - Report hiberfil.sys size and whether hibernation is in use. On a machine
     that doesn't hibernate, offer `powercfg /hibernate off` to reclaim it
     (several GB), reversible with `powercfg /hibernate on`. Explain it disables
     hibernate + Fast Startup. Needs admin. Store prior state.

7. System Restore point storage:
   - Report System Restore disk usage and the oldest/newest points. Offer to trim
     old restore points (keep the most recent) via the supported vssadmin/WMI
     path. Needs admin. NEVER delete the most recent restore point, and never
     disable System Restore (WindowZen relies on it for its own safety model).

8. Visual effects / performance settings (reversible toggles):
   - Surface the standard Windows performance options (animations, transparency,
     "adjust for best performance" vs "best appearance"). Let the user toggle;
     store prior state for exact restore. Honest: helps responsiveness on older
     machines; it's a Windows setting, not magic.

9. Network adapter power management:
   - Detect adapters set to "allow the computer to turn off this device to save
     power" (a common cause of Wi-Fi dropping). Report + offer to toggle off per
     adapter, reversible, prior state stored. Needs admin.

All of #5-group: report-first, explicit confirm, admin/reboot flagged up front,
prior state stored where reversible, logged to the audit log. None eligible for
unattended scheduled maintenance (several need admin/reboot and user judgment).

================================================================================
## FINAL
================================================================================
- version.json -> 1.6.0, build 160. Confirm installer name reads
  MTT_InfiniteOptimizer_Setup_v1.6.0.exe. Update in-app version display.
- Run full test suite + banned-word audit; report pass/fail.
- Do NOT push, tag, genkey, or run build_installer.bat. ISSUER_PUBLIC_KEY_HEX
  stays "". AGENTS.md out of commits.
- CONFIRM the TitanShield feed endpoint before shipping #1 live. If it isn't
  ready, ship #1 behind a "feed not configured" state wired to a feed_url
  config — never fabricated intel — and report that it's stubbed.
- Registry cleaner is still deliberately OUT. Fake AV is still OUT. No auto-block
  / auto-firewall in the TitanShield widget this batch (display + on-demand check
  only).
- Resource Diagnostics (#4): `wsl --shutdown` and any other fix that closes
  running work NEVER runs without its own explicit confirm, and NEVER in a
  scheduled/background run. No fix in this panel is eligible for scheduled
  maintenance. .wslconfig is backed up and merged, never blind-overwritten.
- Final report: per-feature commit hashes, final route count, test + banned-word
  results, anything left report-only/stubbed (e.g. TitanShield feed absent,
  debloat tested dry-run only), and a v1.6.0 ready/not-ready verdict.
