"""Large File Finder — report only.

Scans USER-SELECTED folders or drives (none by default), surfaces files
over a configurable threshold, categorises them by extension, and flags
superseded installers. This module never deletes; routes/largefiles.py owns
the separate, per-file deletion action.
"""
import os
import threading
from datetime import datetime

from core.state import IS_WINDOWS
from core.util import log_activity, format_bytes
from core.safety import is_cloud_sync_path
from core.walk import Cancelled, root_problem, scan_files
# One installer implementation, shared with the clutter finders.
from scanners.installers import flag_old_installers, flag_installed

DEFAULT_THRESHOLD_MB = 500
MAX_RESULTS = 500

# ─── Categories ────────────────────────────────────────────────
CATEGORIES = {
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v",
              ".mpg", ".mpeg", ".ts", ".m2ts", ".prproj", ".veg"},
    "installer_archive": {".exe", ".msi", ".msix", ".appx", ".zip", ".rar", ".7z",
                          ".tar", ".gz", ".bz2", ".xz", ".cab", ".pkg", ".deb", ".rpm"},
    "disk_image": {".iso", ".img", ".vhd", ".vhdx", ".vmdk", ".vdi", ".dmg",
                   ".wim", ".esd", ".qcow2"},
    "model_file": {".gguf", ".ggml", ".safetensors", ".ckpt", ".pt", ".pth", ".bin",
                   ".onnx", ".h5", ".pb", ".tflite", ".mlmodel", ".npz", ".msgpack"},
}


def categorize(filename):
    ext = os.path.splitext(filename)[1].lower()
    for name, exts in CATEGORIES.items():
        if ext in exts:
            return name
    return "other"


def suggested_roots():
    """Default suggestions only — the user picks what actually gets scanned."""
    home = os.path.expanduser("~")
    candidates = [
        ("Downloads", os.path.join(home, "Downloads")),
        ("Desktop", os.path.join(home, "Desktop")),
        ("Videos", os.path.join(home, "Videos")),
        ("Documents", os.path.join(home, "Documents")),
        ("User home", home),
    ]
    out = []
    for label, path in candidates:
        if not os.path.isdir(path):
            continue
        synced, _ = is_cloud_sync_path(path)
        out.append({
            "label": label,
            "path": path,
            "default_on": label in ("Downloads", "Desktop"),
            "cloud_synced": synced,
        })
    return out


def drive_roots():
    """Every local drive, offered unticked."""
    from scanners.clutter import local_drives
    return [{"label": f"Whole drive {d[:2]}", "path": d, "default_on": False, "cloud_synced": False}
            for d in local_drives() if os.path.isdir(d)]


def accept_roots(roots, feature):
    """(accepted, skipped[{path, reason}]) for the finders."""
    accepted, skipped = [], []
    for r in roots or []:
        if not isinstance(r, str) or not r:
            continue
        problem = root_problem(r)
        if problem:
            skipped.append({"path": r, "reason": problem})
            log_activity(f"{feature}: skipping {r} ({problem})", "WARN")
        else:
            accepted.append(r)
    return accepted, skipped


def progress(results):
    """A scan_files tick that publishes the count and honors Stop."""
    def tick(count):
        results["checked"] = count
        if results.get("stop"):
            raise Cancelled()
    return tick


# ─── Scan ──────────────────────────────────────────────────────
largefiles_results = {
    "status": "idle",
    "files": [],
    "roots": [],
    "threshold_mb": DEFAULT_THRESHOLD_MB,
    "total_bytes": 0,
    "by_category": {},
    "old_installers": 0,
    "installed_installers": 0,
    "skipped_roots": [],
    "last_scan": None,
    "truncated": False,
}

_lock = threading.Lock()


def scan_large_files(roots, threshold_mb=DEFAULT_THRESHOLD_MB):
    """Report phase. Deletes nothing.

    Only the roots handed in are walked; excluded system roots are dropped.
    """
    threshold = max(1, int(threshold_mb)) * 1024 * 1024
    accepted, skipped = accept_roots(roots, "Large File Finder")

    log_activity(f"Large File Finder: scanning {len(accepted)} root(s) "
                 f"for files over {threshold_mb} MB", "TASK")

    found = []
    for fp, st in scan_files(accepted, tick=progress(largefiles_results)):
        if st.st_size < threshold:
            continue
        synced, cloud_root = is_cloud_sync_path(fp)
        fname = os.path.basename(fp)
        found.append({
            "path": fp,
            "name": fname,
            "size": st.st_size,
            "size_fmt": format_bytes(st.st_size),
            "category": categorize(fname),
            "folder": os.path.dirname(fp),
            "extension": os.path.splitext(fname)[1].lower(),
            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            # NTFS only updates last-access lazily (and not at all
            # when disabled by policy), so this is approximate.
            "accessed": datetime.fromtimestamp(st.st_atime).strftime("%Y-%m-%d %H:%M"),
            "cloud_synced": synced,
            "cloud_root": cloud_root if synced else "",
            "old_installer": False,
            "superseded_by": "",
            "installed_product": "",
            "installed_note": "",
        })

    found.sort(key=lambda f: f["size"], reverse=True)
    old_count = flag_old_installers(found)
    try:
        installed_count = flag_installed(found)
    except Exception as e:      # registry trouble must not sink the report
        installed_count = 0
        log_activity(f"Large File Finder: installed-product check skipped: {e}", "WARN")

    by_category = {}
    for f in found:
        slot = by_category.setdefault(f["category"], {"count": 0, "bytes": 0})
        slot["count"] += 1
        slot["bytes"] += f["size"]
    for slot in by_category.values():
        slot["bytes_fmt"] = format_bytes(slot["bytes"])

    total = sum(f["size"] for f in found)
    truncated = len(found) > MAX_RESULTS

    with _lock:
        largefiles_results.update({
            "status": "complete",
            "files": found[:MAX_RESULTS],
            "roots": accepted,
            "threshold_mb": threshold_mb,
            "total_bytes": total,
            "total_fmt": format_bytes(total),
            "by_category": by_category,
            "old_installers": old_count,
            "installed_installers": installed_count,
            "skipped_roots": skipped,
            "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "truncated": truncated,
            "shown": min(len(found), MAX_RESULTS),
            "found": len(found),
            "platform_supported": IS_WINDOWS,
        })

    if truncated:
        log_activity(f"Large File Finder: {len(found)} matches, showing the "
                     f"largest {MAX_RESULTS}", "WARN")
    log_activity(f"Large File Finder: {len(found)} file(s) over {threshold_mb} MB, "
                 f"{format_bytes(total)} total, {old_count} superseded installer(s)",
                 "SUCCESS")
    return dict(largefiles_results)
