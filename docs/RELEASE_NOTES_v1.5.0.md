# WindowZen Optimizer v1.5.0

Free, code-signed Windows cleanup and optimization for Windows 10, 11, and
Server. No account, no email gate — download and run.

**Download:** `MTT_InfiniteOptimizer_Setup_v1.5.0.exe` (signed by Macro Tech
Titan, Inc.)

v1.5 makes WindowZen self-updating and adds real security, network, and
performance tools — every one honestly scoped. It reports real numbers and
removes real junk; it makes no magic-speedup claims.

## New in v1.5

- **In-app updates, signature-verified.** WindowZen checks for new releases and,
  before it runs a downloaded installer, verifies the installer is signed by
  Macro Tech Titan, Inc. An unsigned or wrong-signer installer is refused and
  deleted. You confirm before anything installs.
- **On-demand malware scan (ClamAV).** Scan a folder, your Downloads, or a file
  against the open-source ClamAV signature database. Findings are quarantined —
  never auto-deleted — and restore byte-for-byte. The engine downloads on first
  use to keep the installer lean. On-demand, known-signature scanning — not
  real-time protection, and not a replacement for full antivirus.
- **Network toolkit.** Internet speed test (download, upload, latency),
  ping/traceroute, and your connection details, alongside the existing DNS/MTU
  tools. Measures your connection; it doesn't claim to speed it up.
- **Activity monitor.** See what's using your memory and CPU right now, and which
  processes have active network connections.
- **Background service & scheduled-task audit.** Find non-essential background
  services and tasks and disable selected ones reversibly, with critical Windows
  and security services protected by a hard denylist.
- **Startup Manager.** Review everything that launches at boot — registry Run
  keys, Startup folders, and logon tasks — and disable what you don't need
  reversibly. A shorter startup list means a quicker boot and less memory used.
- **Large & duplicate file finder.** Scan a drive for the biggest files and
  true, content-matched duplicates. Reclaim real space; everything goes to the
  Recycle Bin.
- **Unused app detector & leftover finder.** Flag apps you haven't opened in
  months and orphaned files left behind by uninstalled programs.
- **Privacy cleaner.** Clear browser caches, cookies, and history, plus Windows
  traces like recent-document and Run history. Frees space and clears local
  traces on this PC; it does not make you anonymous online.
- **Drive health & SSD TRIM.** Report drive type, SMART health, and TRIM status,
  and run Windows' own retrim on SSDs.
- **Power & thermal.** Switch power plans, read the Windows battery-health
  report, and see CPU temperature and throttle status where the hardware exposes
  it.
- **Scheduled maintenance (opt-in).** Have WindowZen run a safe set — temp/cache
  clean, empty Recycle Bin, SSD retrim — on a schedule. Off by default.
- **Utilities.** Built-in notepad, a full system audit log of everything
  WindowZen has done, a checksum verifier, a secure password generator, one-click
  empty Recycle Bin with reclaimed size, and copy-system-specs.

## Safety model (unchanged)

- Your files go to the Recycle Bin, behind a System Restore point.
- Only regenerable temp and cache files are deleted permanently, inside an
  allowlist.
- Every reversible change stores its prior state and is logged in the audit log.
- Critical Windows and security components are on a hard denylist and are never
  touched.
- Nothing destructive runs without you selecting and confirming it.

## Supported

Windows 10, Windows 11, Windows Server. No account required.
