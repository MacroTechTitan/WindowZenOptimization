"""Shared safety primitives for every destructive Sprint 3 feature.

Nothing in this module deletes anything by itself. It provides the four
hard guarantees the sprint spec requires of every destructive path:

1. EXCLUSIONS   — ``check_deletable`` refuses Windows core, Program Files,
                  the Package Cache, anything under an active cloud-sync
                  root, and online-only cloud placeholders wherever they
                  are. Every apply path must call it per item.
2. RECYCLE BIN  — ``send_to_recycle_bin`` uses SHFileOperationW with
                  FOF_ALLOWUNDO so removals stay recoverable. It refuses to
                  run at all when the batch would overflow the bin (which
                  would silently turn into a permanent delete) unless the
                  caller explicitly opted in for that action.
3. RESTORE POINT— ``create_restore_point`` wraps Checkpoint-Computer and
                  reports failure honestly — with the specific reason from
                  core.sysprotect — so callers can require explicit
                  confirmation before continuing without one.
4. AUDIT        — helpers log through the existing ``log_activity`` with
                  before/after paths and bytes.

The SHFILEOPSTRUCTW layout below is the default-aligned one (56 bytes on
x64). It was verified empirically against a probe file: the file left the
filesystem and the Recycle Bin item count increased by one, confirming an
undoable delete rather than a permanent one.
"""
import os
import ctypes
import subprocess
from ctypes import wintypes

from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import log_activity, format_bytes

# ─── Shell file-operation constants ────────────────────────────
FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class SHFILEOPSTRUCTW(ctypes.Structure):
    """shellapi.h SHFILEOPSTRUCTW — default alignment (do NOT set _pack_).

    A packed layout misaligns pFrom/pTo and faults inside shell32.
    """
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_ushort),          # FILEOP_FLAGS == WORD
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


# ─── Never-touch roots ─────────────────────────────────────────
def _sysdrive():
    return os.environ.get("SystemDrive", "C:")


def excluded_roots():
    """Directories no destructive feature may ever write into."""
    sysroot = os.environ.get("SystemRoot", os.path.join(_sysdrive(), "\\Windows"))
    programdata = os.environ.get("ProgramData", os.path.join(_sysdrive(), "\\ProgramData"))
    roots = [
        sysroot,                                              # C:\Windows (incl. System32)
        os.environ.get("ProgramFiles", os.path.join(_sysdrive(), "\\Program Files")),
        os.environ.get("ProgramFiles(x86)", os.path.join(_sysdrive(), "\\Program Files (x86)")),
        os.path.join(programdata, "Package Cache"),
    ]
    return [os.path.normcase(os.path.abspath(r)) for r in roots if r]


# Documented clean targets that live under an excluded root but are explicitly
# allowed by the spec (temp + update caches reached via the Deep Clean feature).
def documented_exceptions():
    sysroot = os.environ.get("SystemRoot", os.path.join(_sysdrive(), "\\Windows"))
    return [os.path.normcase(os.path.abspath(p)) for p in (
        os.path.join(sysroot, "Temp"),
        os.path.join(sysroot, "SoftwareDistribution", "Download"),
        os.path.join(sysroot, "SoftwareDistribution", "DeliveryOptimization"),
        os.path.join(sysroot, "Minidump"),
        os.path.join(sysroot, "Logs"),
        os.path.join(sysroot, "Prefetch"),
        # Sprint 3 Deep Clean system targets. Listed here only so
        # check_deletable does not blanket-refuse them for sitting under
        # %SystemRoot%; what may actually delete them is the much narrower
        # allowlist in cleaners/deepclean.deepclean_system_roots().
        os.path.join(sysroot, "MEMORY.DMP"),
        os.path.join(sysroot, "LiveKernelReports"),
        os.path.join(sysroot, "ServiceProfiles", "LocalService", "AppData",
                     "Local", "FontCache"),
        os.path.join(sysroot, "System32", "FNTCACHE.DAT"),
    )]


# Only unambiguous folder names go here — a generic word like "box" would
# false-positive on ordinary user folders.
CLOUD_SYNC_DIRNAMES = (
    "onedrive", "dropbox", "google drive", "googledrive",
    "icloud drive", "iclouddrive", "box sync", "boxsync",
    "pcloud", "nextcloud", "owncloud", "resilio sync",
    "creative cloud files", "tresorit",
)


def cloud_sync_roots():
    """Best-effort list of active cloud-sync roots on this machine."""
    roots = []
    home = os.path.expanduser("~")
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        val = os.environ.get(var)
        if val:
            roots.append(val)
    for name in ("OneDrive", "Dropbox", "Google Drive", "GoogleDrive", "My Drive",
                 "iCloudDrive", "Box", "Box Sync", "pCloud", "Nextcloud",
                 "ownCloud", "MEGA", "Creative Cloud Files", "Tresorit"):
        candidate = os.path.join(home, name)
        if os.path.isdir(candidate):
            roots.append(candidate)
    # Marker files left by the desktop clients.
    for marker in (".dropbox", ".dropbox.cache"):
        if os.path.exists(os.path.join(home, marker)):
            roots.append(os.path.join(home, "Dropbox"))
    seen, out = set(), []
    for r in roots:
        n = os.path.normcase(os.path.abspath(r))
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _is_under(path, root):
    path = os.path.normcase(os.path.abspath(path))
    root = os.path.normcase(os.path.abspath(root))
    return path == root or path.startswith(root + os.sep)


def is_excluded_path(path):
    """(True, reason) when the path sits in a never-touch root."""
    if not path:
        return True, "empty path"
    try:
        target = os.path.abspath(path)
    except (OSError, ValueError):
        return True, "unresolvable path"

    for allowed in documented_exceptions():
        if _is_under(target, allowed):
            return False, ""

    for root in excluded_roots():
        if _is_under(target, root):
            return True, f"protected system location ({root})"

    # Refuse a bare drive root or the user profile root itself.
    drive, tail = os.path.splitdrive(target)
    if tail in ("", os.sep, "/"):
        return True, "drive root"
    if os.path.normcase(target) == os.path.normcase(os.path.expanduser("~")):
        return True, "user profile root"
    return False, ""


def is_cloud_sync_path(path):
    """(True, root) when the path is inside an active cloud-sync folder.

    Deleting a locally-synced file propagates the delete to the cloud, so
    every destructive feature blocks on this.
    """
    if not path:
        return False, ""
    target = os.path.normcase(os.path.abspath(path))
    for root in cloud_sync_roots():
        if _is_under(target, root):
            return True, root
    for part in target.split(os.sep):
        name = part.strip().lower()
        if name in CLOUD_SYNC_DIRNAMES:
            return True, part
        # Business tenants use "OneDrive - Contoso" / "Dropbox (Contoso)".
        if name.startswith("onedrive -") or name.startswith("dropbox ("):
            return True, part
    return False, ""


# ─── Cloud placeholders (online-only files) ────────────────────
# OneDrive / Dropbox / iCloud "online-only" files are NTFS placeholders: the
# metadata is local, the content is not. Opening or reading one makes the
# sync client download it. These attribute bits mark them; reading the
# attributes (os.stat / os.scandir) never triggers a download.
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
_PLACEHOLDER_BITS = (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN
                     | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)


def is_cloud_placeholder(path_or_stat):
    """True for an online-only cloud placeholder. Never opens the file.

    Accepts a path or an ``os.stat_result`` the caller already has.
    """
    st = path_or_stat
    if isinstance(path_or_stat, (str, bytes, os.PathLike)):
        try:
            st = os.stat(path_or_stat, follow_symlinks=False)
        except (OSError, ValueError):
            return False
    attrs = getattr(st, "st_file_attributes", 0) or 0
    return bool(attrs & _PLACEHOLDER_BITS)


def check_deletable(path):
    """Single gate every destructive path must call per item.

    Returns (ok: bool, reason: str).
    """
    excluded, reason = is_excluded_path(path)
    if excluded:
        return False, f"Blocked — {reason}"
    synced, root = is_cloud_sync_path(path)
    if synced:
        return False, f"Blocked — inside cloud-sync folder ({root}); deleting would propagate to the cloud"
    if is_cloud_placeholder(path):
        return False, ("Blocked — online-only cloud placeholder; deleting it would "
                       "remove the cloud copy")
    return True, ""


def filter_deletable(paths):
    """Split an incoming list into (allowed, blocked[{path, reason}])."""
    allowed, blocked = [], []
    for p in paths:
        ok, reason = check_deletable(p)
        if ok:
            allowed.append(p)
        else:
            blocked.append({"path": p, "reason": reason})
    return allowed, blocked


# ─── Recycle Bin capacity ──────────────────────────────────────
def _volume_guid(drive):
    r"""\\?\Volume{GUID}\ for a drive letter, or '' when unavailable."""
    if not IS_WINDOWS:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(64)
        mount = drive if drive.endswith("\\") else drive + "\\"
        ok = ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(
            wintypes.LPCWSTR(mount), buf, ctypes.c_ulong(64))
        return buf.value if ok else ""
    except Exception:
        return ""


def recycle_bin_capacity(path):
    """Bytes the Recycle Bin will accept on the volume holding ``path``.

    Reads the per-volume MaxCapacity policy when present; otherwise falls
    back to 5%% of the volume (the conservative Windows default), so we warn
    early rather than late.
    """
    drive = os.path.splitdrive(os.path.abspath(path))[0] or _sysdrive()
    total = 0
    try:
        total = ctypes.c_ulonglong(0)
        free = ctypes.c_ulonglong(0)
        avail = ctypes.c_ulonglong(0)
        ctypes.windll.kernel32.GetDiskFreeSpaceExW(
            wintypes.LPCWSTR(drive + "\\"), ctypes.byref(avail),
            ctypes.byref(total), ctypes.byref(free))
        total = total.value
    except Exception:
        total = 0

    guid = _volume_guid(drive)
    if guid:
        try:
            import winreg
            key_path = (r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                        r"\BitBucket\Volume" "\\" + guid.strip("\\").split("\\")[-1])
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as k:
                max_mb, _ = winreg.QueryValueEx(k, "MaxCapacity")
                if isinstance(max_mb, int) and max_mb > 0:
                    return max_mb * 1024 * 1024
        except Exception:
            pass
    return int(total * 0.05) if total else 0


def check_recycle_capacity(paths, total_bytes):
    """(fits, capacity_bytes) for a pending batch."""
    if not paths or not IS_WINDOWS:
        return True, 0
    cap = recycle_bin_capacity(paths[0])
    if cap <= 0:
        return True, 0
    return total_bytes <= cap, cap


# ─── Recycle Bin delete ────────────────────────────────────────
def _size_of(p):
    try:
        if os.path.isfile(p):
            return os.path.getsize(p)
        total = 0
        for dirpath, _, filenames in os.walk(p):
            for f in filenames:
                try:
                    total += os.path.getsize(os.path.join(dirpath, f))
                except (OSError, PermissionError):
                    pass
        return total
    except (OSError, PermissionError):
        return 0


# Shell / Win32 codes that mean "this item is in use or not ours to move".
_IN_USE_CODES = {5: "access denied", 32: "in use by another program",
                 33: "locked by another program", 0x78: "access denied",
                 0x7C: "invalid path"}


def _shell_delete(paths, flags):
    """One SHFileOperationW FO_DELETE call. Returns the shell return code."""
    buf = "\0".join(paths) + "\0\0"
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = buf
    op.pTo = None
    op.fFlags = flags
    op.fAnyOperationsAborted = 0
    op.hNameMappings = None
    op.lpszProgressTitle = None
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))


def send_to_recycle_bin(paths, allow_permanent=False, total_bytes=None, sizes=None):
    """Move ``paths`` to the Recycle Bin. Never permanently deletes silently.

    ``allow_permanent`` must be set explicitly by the caller (surfaced to the
    user per-action) before a batch larger than the bin is attempted — the
    shell would otherwise turn that into an unrecoverable delete.

    ``sizes`` ({path: bytes}) may be passed when the caller already measured
    the items; otherwise each item is measured here. ``bytes`` in the result
    is the sum over the items ACTUALLY removed — never the planned total.

    SHFileOperationW stops at the first item it cannot move (a temp file held
    open by a running program, say) and leaves every later item untouched.
    So after a failed batch the remaining items are retried, skipping each
    item the shell stopped on, until every item has either moved or been
    recorded as an error with its reason.

    Returns {recycled, blocked, errors, bytes, planned_bytes, in_use,
    permanent, capacity, message}.
    """
    result = {"recycled": [], "blocked": [], "errors": [], "bytes": 0, "planned_bytes": 0,
              "in_use": 0, "permanent": False, "capacity": 0, "message": ""}
    if not paths:
        return result

    allowed, blocked = filter_deletable(paths)
    result["blocked"] = blocked
    for b in blocked:
        log_activity(f"Delete refused: {b['path']} — {b['reason']}", "WARN")
    existing = [p for p in allowed if os.path.exists(p)]
    if not existing:
        return result

    sizes = {p: (sizes or {}).get(p) for p in existing}
    for p, s in sizes.items():
        if s is None:
            sizes[p] = _size_of(p)
    if total_bytes is None:
        total_bytes = sum(sizes.values())
    result["planned_bytes"] = total_bytes

    fits, capacity = check_recycle_capacity(existing, total_bytes)
    result["capacity"] = capacity
    if not fits and not allow_permanent:
        msg = (f"Refused: {format_bytes(total_bytes)} exceeds the Recycle Bin "
               f"capacity of {format_bytes(capacity)} on this volume. Windows "
               f"would delete these items PERMANENTLY instead of recycling them. "
               f"Re-run with permanent delete explicitly confirmed, or remove "
               f"fewer items at a time.")
        result["message"] = msg
        result["errors"].append({"path": "(batch)", "error": msg})
        log_activity(f"Recycle refused — batch {format_bytes(total_bytes)} > bin "
                     f"capacity {format_bytes(capacity)}; not deleting", "WARN")
        return result

    if not fits and allow_permanent:
        result["permanent"] = True
        log_activity(f"PERMANENT DELETE confirmed by user for {len(existing)} item(s), "
                     f"{format_bytes(total_bytes)} — exceeds Recycle Bin capacity "
                     f"{format_bytes(capacity)}", "WARN")

    if not IS_WINDOWS:
        # Non-Windows preview build: report what would happen, delete nothing.
        result["recycled"] = list(existing)
        result["bytes"] = total_bytes
        result["message"] = "Preview mode (non-Windows): nothing was deleted."
        return result

    flags = FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    if not result["permanent"]:
        flags |= FOF_ALLOWUNDO

    remaining = list(existing)
    failed = {}                      # path -> reason
    # Bounded: every pass either finishes or retires the item it stopped on.
    for _ in range(len(existing) + 1):
        if not remaining:
            break
        try:
            rc = _shell_delete(remaining, flags)
        except Exception as e:
            for p in remaining:
                failed[p] = str(e)
            log_activity(f"Recycle operation failed: {e}", "ERROR")
            break
        still = [p for p in remaining if os.path.exists(p)]
        if not still:
            break
        if rc == 0:
            for p in still:
                failed[p] = "still present after operation"
            break
        # The shell processes in order and stops at the first failure: the
        # first item still present is the one it could not move.
        stuck = still[0]
        failed[stuck] = _IN_USE_CODES.get(rc, f"shell error code {rc}")
        remaining = still[1:]

    for p in existing:
        if not os.path.exists(p):
            result["recycled"].append(p)
        else:
            reason = failed.get(p, "still present after operation")
            result["errors"].append({"path": p, "error": reason})
            if reason in ("in use by another program", "locked by another program",
                          "access denied"):
                result["in_use"] += 1

    result["bytes"] = sum(sizes[p] for p in result["recycled"])
    where = "permanently deleted" if result["permanent"] else "moved to Recycle Bin"
    log_activity(f"{len(result['recycled'])} item(s) {where} — "
                 f"{format_bytes(result['bytes'])}"
                 + (f"; {len(result['errors'])} item(s) could not be moved "
                    f"({result['in_use']} in use or access denied)" if result["errors"] else ""),
                 "SUCCESS" if result["recycled"] else "WARN")
    for p in result["recycled"]:
        log_activity(f"  {where}: {p}", "INFO")
    return result


# ─── System Restore point ──────────────────────────────────────
def create_restore_point(description="MTT Optimizer — before batch clean", run=None):
    """Create a System Restore checkpoint before a destructive batch.

    Returns {created, message, reason, diagnosis}. On failure ``reason`` says
    why (core.sysprotect: protection_off, not_admin, recent_exists, policy,
    unknown) and ``message`` says what to do about it. Callers MUST refuse to
    proceed on failure unless the user explicitly confirmed going without
    one (``proceed_without_restore_point``).

    Windows' once-a-day limit is a WARNING with exit code 0, not an error:
    it is captured (-WarningVariable) and reported as exit code 3, so a
    skipped restore point is never reported as created.
    """
    from core import sysprotect
    out = {"created": False, "message": "", "description": description, "reason": "", "diagnosis": None}
    if not IS_WINDOWS and run is None:
        out["message"] = "Restore points are Windows-only; skipped in preview mode."
        return out
    desc = description[:250].replace("'", "''")
    script = (f"Checkpoint-Computer -Description '{desc}' -RestorePointType 'MODIFY_SETTINGS' "
              "-WarningVariable wzw -WarningAction SilentlyContinue -ErrorAction Stop; "
              "if ($wzw) { Write-Output ($wzw -join ' '); exit 3 }")
    try:
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
        proc = (run or subprocess.run)(cmd, capture_output=True, text=True, timeout=180,
                                       creationflags=_WIN_NO_WINDOW)
        if proc.returncode == 0:
            out["created"] = True
            out["message"] = "System Restore point created."
            sysprotect.clear()
            log_activity(f"Restore point created: {description}", "SUCCESS")
            return out
        text = (proc.stderr or "") + "\n" + (proc.stdout or "")
        lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
        detail = lines[0] if lines else f"exit code {proc.returncode}"
        diag = sysprotect.diagnose(text, proc.returncode)
    except subprocess.TimeoutExpired:
        detail = "Windows did not answer within 180 seconds"
        diag = sysprotect.diagnose("", None)
    except Exception as e:
        detail = str(e)
        diag = sysprotect.diagnose(detail, None)
    sysprotect.remember(diag, detail)
    out.update(reason=diag["reason"], diagnosis=diag, message=sysprotect.message(diag, detail))
    log_activity(f"Restore point not created ({diag['reason']}): {detail}", "WARN")
    return out


def guard_batch(paths, proceed_without_restore_point=False,
                description="MTT Optimizer — before batch clean"):
    """Restore-point gate shared by every batch apply path.

    Returns (ok, payload). When ok is False the caller must abort and hand
    the payload back to the UI so the user can explicitly confirm.
    """
    rp = create_restore_point(description)
    if rp["created"] or proceed_without_restore_point:
        if not rp["created"]:
            log_activity("Proceeding WITHOUT a restore point — explicitly confirmed by user", "WARN")
        return True, {"restore_point": rp}
    return False, {
        "status": "restore_point_failed",
        "restore_point": rp,
        "message": rp["message"],
        "reason": rp.get("reason", ""),
        "diagnosis": rp.get("diagnosis"),
        "requires": "proceed_without_restore_point",
        "pending_items": len(paths),
    }
