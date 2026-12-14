# Autonomous Batch — v1.6 "Shield, Debloat & Progress"

Build on v1.5. Three headline themes: (A) surface TitanShield's open-source
threat intel inside WindowZen as a live security summary, (B) a reversible
Windows debloat + telemetry-control panel, (C) a health-trend dashboard so the
user sees the result of cleaning over time. Same doctrine as every prior batch:
honest numbers, reversible changes, nothing destructive without explicit
selection + confirm, no magic-speedup claims.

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
- Final report: per-feature commit hashes, final route count, test + banned-word
  results, anything left report-only/stubbed (e.g. TitanShield feed absent,
  debloat tested dry-run only), and a v1.6.0 ready/not-ready verdict.
