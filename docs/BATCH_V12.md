# Autonomous Batch — v1.2 feature set

Work top to bottom. Commit after EACH numbered item with a clear message.
After each item run: python -c "import app" (must stay clean) and report
the url_map rule count. Keep ALL existing core/safety guardrails (Recycle
Bin for user files, restore point before batch deletes, allowlist for
system deletes). Never weaken them.

TESTING RULE (critical): test every destructive feature ONLY against a
throwaway scratch folder you create (e.g. C:\Dev\_batchtest) with dummy
files. NEVER run a real delete against the user's actual Downloads,
Documents, Desktop, or any real path during testing. Clean up the scratch
folder when done.

## 1. Large File Finder UI + logic
- Show FULL filename (currently truncated), full path, file type/extension,
  size, modified date, last-accessed date.
- "Open location" action: reveal the file in Explorer with it selected
  (explorer /select,"<path>").
- Flag installers already installed: for .exe/.msi in Downloads, cross-ref
  the uninstall registry by product name; if the product is installed,
  label the file "Installed — safe to delete, re-downloadable."
- Report-only; deletion stays per-file, user-selected, via core.safety
  send_to_recycle_bin.

## 2. Cleanup result display (unify with activity log)
- After any destructive op, show an inline per-file summary: what was
  removed/recycled, size, destination, restore-point status, timestamp.
- "Open location" link where the path still exists.
- Reuse core/activity_log.py — do not build a parallel system.

## 3. Logo wordmark regen
- The in-app logo (static/branding/mtt-logo-*.png) has a clipped text
  fragment the CSS crops around. If a clean wordmark asset exists use it;
  otherwise adjust the crop/markup so no fragment shows at any size.
  (Do not fabricate a new logo image — just fix the display/crop.)

## 4. Deep Clean parity with Windows Disk Cleanup
- Add the categories currently missing vs cleanmgr: Delivery Optimization,
  DirectX Shader Cache, Temporary Internet Files, Windows Update Cleanup,
  old Windows Update/CBS logs, Windows Error Reporting, Thumbnail/Icon
  cache, Font cache, memory dumps (MEMORY.DMP, minidumps).
- Prefer driving Windows' own handlers via the cleanmgr StateFlags
  registry + "cleanmgr /sagerun:N" (run elevated) for parity, OR direct
  path cleaning behind the existing system-target allowlist. Report bytes
  per category. System-temp deletes stay permanent + allowlist-guarded
  (NOT recycle bin). Leave Windows ESD / Windows.old opt-in only.

## 5. More clutter finders (report-only unless noted)
- Old software installers in Downloads (same product, keep newest, flag
  older) — overlaps item 1, don't duplicate; one implementation.
- Package-manager + Docker caches: npm, pip, yarn, NuGet, Docker dangling
  images/build cache, HuggingFace/Ollama (cross-ref the AI storage report,
  don't rebuild it). Report sizes.
- Per-drive Recycle Bin ($Recycle.Bin on every drive).
- hiberfil.sys — offer to disable hibernation to reclaim, warn it kills
  fast startup. (Action behind explicit confirm.)
- Orphaned AppData for uninstalled programs — REPORT ONLY, conservative,
  cross-ref uninstall registry.
- SKIP cloud-placeholder files (OneDrive/Dropbox online-only) — never
  trigger downloads or delete them.

## 6. Cybersecurity module (READ-ONLY posture report)
New scanner + route. Report only, no remediation, no reading file CONTENTS.
- Windows security posture: Defender on+updated, firewall per profile,
  BitLocker status, UAC level, SmartScreen enabled, Windows Update current,
  automatic updates on.
- Account hygiene: blank-password accounts, auto-login, Guest active,
  Administrators-group members, RDP enabled/exposed.
- Network exposure: listening ports + owning process, SMBv1 enabled, open
  shares.
- Startup/persistence surface: boot items + scheduled tasks from unusual
  locations (report, don't judge).
- Unencrypted-secrets FINDER (path-only): scan user-selected dirs for
  .env, *.pem, *.ppk, id_rsa, files named password/credentials, config
  files matching password= patterns. REPORT PATHS ONLY — never open, read,
  display, log, upload or delete contents.
- Everything clearly labeled "signals to review, not confirmed threats."
- Explicitly OUT: malware signature scanning, quarantine, auto-changing
  any security setting.

## 7. Licensing / Pro entitlements scaffolding
- Build the ENTITLEMENT LAYER only (not the Pro features' runtime yet, not
  a payment flow). A single source of truth the app checks for "is Pro":
  core/entitlements.py with is_pro() and a feature-gate helper.
- For now is_pro() reads a license key from settings and validates it
  (format + signature check; a simple signed-key scheme is fine — document
  the scheme). No server call required yet; stub the validation so it works
  offline and returns false with no key.
- Wire the existing banner's isPro() gate to this (banner hides for Pro).
- Add a clear seam (a FEATURES/entitlement map) so future Pro features
  register behind a gate. Document how a feature marks itself Pro.
- Do NOT split repos or move code to a private repo yet — just the gate
  and the seam, so Structure A can follow later.

## Final
- Run build_installer.bat? NO — do not build or sign. Leave release to the
  separate pipeline.
- Report a summary: per-item commit hashes, final url_map count, and any
  item you could not complete with the reason.
