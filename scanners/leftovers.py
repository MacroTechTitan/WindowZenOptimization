"""Possible leftovers from removed programs, for the Clutter Finder (report).

Builds on scanners/clutter.py: the same uninstall-registry cross-reference,
with more evidence required because these can be moved to the Recycle Bin from
here. A folder is listed only when NOTHING on the PC claims it: no uninstall
entry, program folder, Start Menu shortcut, Store package, service or running
program, and nothing inside changed for months. When unsure, it is not listed,
and nothing is ever pre-selected.
"""
import os
import re
import threading
import time
from datetime import datetime

import psutil

from core.safety import check_deletable, is_cloud_placeholder
from core.state import IS_WINDOWS
from core.util import format_bytes, log_activity
from scanners import clutter, installers
from scanners.background import _services

FOLDER_STALE_DAYS = 180
LOG_STALE_DAYS = 90
MAX_LOGS = 500
WALK_BUDGET_S = 45

_PROGRAMDATA_SKIP = {"usoshared", "usoprivate", "softwaredistribution", "ssh", "whesvc", "application data",
                     "desktop", "documents", "start menu", "templates", "packagemanagement", "windows defender",
                     "mtt windowzen", "downloaded installations"}
_LOG_DIRS = {"log", "logs", "crashdumps", "crashes", "crash reports", "crashreports"}
_LOG_EXT = re.compile(r"\.(log|dmp|etl)$|\.log\.\d+$", re.I)
# A database's own "log" files hold data, not messages. Never list them.
_DB_FILE = re.compile(r"^(\d+\.log|edb.*|.*jrs\.log|.*-wal|.*journal.*)$", re.I)
_DB_MARKERS = {"current", "lock"}

results = {"status": "idle", "items": [], "notes": []}
_lock = threading.Lock()


def _programdata():
    return os.environ.get("ProgramData", r"C:\ProgramData")


def _children(path):
    try:
        with os.scandir(path) as it:
            return [e for e in it]
    except OSError:
        return []


def _extra_claims():
    """Normalized names of everything else that shows a program is present."""
    local, roaming = clutter._localappdata(), clutter._appdata()
    names = set()
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                 os.path.join(local, "Programs"), os.path.join(local, "Packages")):
        names.update(e.name for e in _children(base or ""))
    for menu in (os.path.join(roaming, r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(_programdata(), r"Microsoft\Windows\Start Menu\Programs")):
        for _base, dirs, files in os.walk(menu):
            names.update(dirs)
            names.update(os.path.splitext(f)[0] for f in files)
    return {n for n in (clutter._norm(x) for x in names) if len(n) >= 3}


def _paths_in_use():
    """Lower-cased program paths of running processes and services."""
    paths = []
    for p in psutil.process_iter(["exe"]):
        if p.info["exe"]:
            paths.append(p.info["exe"].lower())
    if IS_WINDOWS:
        paths.extend((s["command"] or "").lower().lstrip('"') for s in _services())
    return paths


def newest_change(path, cutoff, limit=20000):
    """Newest change time anywhere inside, or None if it could not all be
    checked. Stops early once something is newer than ``cutoff``."""
    newest, seen = 0.0, 0
    errors = []
    for base, dirs, files in os.walk(path, onerror=errors.append):
        if any(os.path.isjunction(os.path.join(base, d)) or os.path.islink(os.path.join(base, d)) for d in dirs):
            return None
        for name in [""] + files:
            try:
                st = os.lstat(os.path.join(base, name) if name else base)
            except OSError:
                return None
            if is_cloud_placeholder(st):
                return None
            newest = max(newest, st.st_mtime)
            seen += 1
        if newest > cutoff:
            return newest
        if seen > limit:
            return None
    return None if errors else newest


def leftover_folders(roots=None, inventory=None, claims=None, in_use=None, now=None, stale_days=FOLDER_STALE_DAYS):
    if roots is None:
        local = clutter._localappdata()
        roots = [clutter._appdata(), local, os.path.join(os.path.dirname(local), "LocalLow"), _programdata()]
    base = clutter.orphaned_appdata(roots=roots, inventory=inventory, stale_days=stale_days,
                                    now=datetime.fromtimestamp(now) if now else None)
    if not base["folders"]:
        return []
    claims = _extra_claims() if claims is None else claims
    in_use = _paths_in_use() if in_use is None else in_use
    cutoff = (now or time.time()) - stale_days * 86400
    out = []
    for f in base["folders"]:
        path = f["path"]
        if f["name"].lower() in _PROGRAMDATA_SKIP or f["name"].lower().startswith("regid."):
            continue
        if os.path.isjunction(path) or clutter._claimed(f["name"], claims):
            continue
        prefix = path.lower() + os.sep
        if any(p.startswith(prefix) for p in in_use) or not check_deletable(path)[0]:
            continue
        changed = newest_change(path, cutoff)
        if changed is None or changed > cutoff:
            continue
        empty = f["files"] == 0
        out.append({"path": path, "bytes": f["bytes"], "bytes_fmt": f["bytes_fmt"],
                    "category": "Empty folder" if empty else "Possible leftover folder",
                    "reason": f"No installed program matches “{f['name']}”, and nothing inside changed "
                              f"for over {stale_days} days",
                    "last_change": datetime.fromtimestamp(changed).strftime("%Y-%m-%d")})
    return out


def leftover_installers(downloads=None):
    """Old setup files in Downloads, by the same rules the report above uses."""
    rep = clutter.scan_downloads_installers(downloads)
    return [{"path": f["path"], "bytes": f["size"], "bytes_fmt": f["size_fmt"], "category": "Installer file",
             "reason": (f"{f['installed_product']} is already installed" if f["installed_product"]
                        else f"A newer version is also here: {os.path.basename(str(f['superseded_by']))}"),
             "last_change": f["modified"][:10]}
            for f in rep["files"] if (f["installed_product"] or f["old_installer"]) and check_deletable(f["path"])[0]]


def old_logs(roots=None, now=None, stale_days=LOG_STALE_DAYS):
    """Old message logs and crash dumps inside apps' own log folders."""
    if roots is None:
        roots = [clutter._appdata(), clutter._localappdata(), _programdata()]
    now = now or time.time()
    cutoff, deadline = now - stale_days * 86400, time.time() + WALK_BUDGET_S
    out = []
    for root in roots:
        for base, dirs, files in os.walk(root):
            if time.time() > deadline:
                return out, True
            dirs[:] = [d for d in dirs if not (base == root and d.lower() in ("microsoft", "packages", "temp", "usoshared",
                                                                              "usoprivate", "mtt windowzen",
                                                                              "package cache"))
                       and not os.path.isjunction(os.path.join(base, d))]
            parts = {p.lower() for p in os.path.relpath(base, root).split(os.sep)}
            lower = {f.lower() for f in files}
            if not parts & _LOG_DIRS or lower & _DB_MARKERS or any(f.startswith("manifest-") for f in lower):
                continue
            for name in files:
                if not _LOG_EXT.search(name) or _DB_FILE.match(name):
                    continue
                path = os.path.join(base, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if st.st_mtime > cutoff or is_cloud_placeholder(st) or not check_deletable(path)[0]:
                    continue
                out.append({"path": path, "bytes": st.st_size, "bytes_fmt": format_bytes(st.st_size),
                            "category": "Old log", "reason": f"Not written to for over {stale_days} days",
                            "last_change": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")})
    return out, False


def scan():
    log_activity("Leftover scan started (report only)", "TASK")
    items, notes = [], []
    for label, fn in (("folders", leftover_folders), ("installers", leftover_installers)):
        try:
            items += fn()
        except Exception as e:
            notes.append(f"The {label} check did not finish: {e}")
    try:
        logs, cut = old_logs()
        logs.sort(key=lambda r: -r["bytes"])
        items += logs[:MAX_LOGS]
        if cut or len(logs) > MAX_LOGS:
            notes.append("There are many log files, so only the largest ones found in the time limit are listed.")
    except Exception as e:
        notes.append(f"The log check did not finish: {e}")
    items.sort(key=lambda r: (r["category"], -r["bytes"]))
    with _lock:
        results.update(status="complete", items=items, notes=notes,
                       total_fmt=format_bytes(sum(r["bytes"] for r in items)),
                       last_scan=datetime.now().strftime("%Y-%m-%d %H:%M"))
    log_activity(f"Leftover scan: {len(items)} item(s) listed", "SUCCESS")


def start():
    with _lock:
        if results["status"] == "scanning":
            return
        results.update(status="scanning")

    def work():
        try:
            scan()
        except Exception as e:
            results.update(status="failed", message=str(e))
    threading.Thread(target=work, daemon=True).start()
