"""Clutter finders — REPORT ONLY.

Six read-only reports in one place:

* Downloads installers  — old versions (keep newest) and already-installed
  products. Uses scanners/installers.py, the same implementation the Large
  File Finder uses; nothing is duplicated here.
* Package-manager caches — npm, yarn, pnpm, NuGet, Docker. pip, Hugging Face
  and Ollama come from the AI Storage Report scanners, not a second copy.
* Recycle Bin per drive  — SHQueryRecycleBinW for every fixed/removable drive.
* Hibernation file       — hiberfil.sys size and whether fast startup uses it.
  The one action (disable hibernation) lives in cleaners/hibernation.py
  behind an explicit confirm.
* Orphaned AppData       — conservative: a folder is listed only when nothing
  in the Uninstall registry claims it AND it has not changed in months.
* Cloud placeholders     — online-only files are never opened, hashed,
  sized as local data, or reported.

Nothing in this module deletes, moves or opens file contents.
"""
import os
import re
import json
import ctypes
import shutil
import threading
import subprocess
from ctypes import wintypes
from datetime import datetime, timedelta

from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import log_activity, format_bytes
from core.safety import is_excluded_path, is_cloud_sync_path, is_cloud_placeholder
from scanners import installers

MAX_WALK_FILES = 300_000       # per tree; totals are marked approximate past this


def _home():
    return os.path.expanduser("~")


def _localappdata():
    return os.environ.get("LOCALAPPDATA", os.path.join(_home(), "AppData", "Local"))


def _appdata():
    return os.environ.get("APPDATA", os.path.join(_home(), "AppData", "Roaming"))


def tree_size(path, limit=MAX_WALK_FILES):
    """(bytes, files, approximate). Skips cloud placeholders; never reads data."""
    total = files = 0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_cloud_placeholder(st):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        total += st.st_size
                        files += 1
                        if files >= limit:
                            return total, files, True
        except OSError:
            continue
    return total, files, False


# ─── 1. Installers in Downloads ────────────────────────────────
def default_downloads():
    return os.path.join(_home(), "Downloads")


def scan_downloads_installers(downloads_dir=None):
    root = downloads_dir or default_downloads()
    out = {"root": root, "files": [], "old": 0, "installed": 0,
           "reclaimable_bytes": 0, "skipped_placeholders": 0, "note": ""}
    excluded, reason = is_excluded_path(root)
    if excluded or not os.path.isdir(root):
        out["note"] = reason or "Downloads folder not found."
        return out
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not is_excluded_path(os.path.join(dirpath, d))[0]]
        for name in filenames:
            if os.path.splitext(name)[1].lower() not in installers.INSTALLER_EXTS:
                continue
            fp = os.path.join(dirpath, name)
            try:
                st = os.stat(fp, follow_symlinks=False)
            except OSError:
                continue
            if is_cloud_placeholder(st):
                out["skipped_placeholders"] += 1
                continue
            files.append({
                "path": fp, "name": name, "size": st.st_size,
                "size_fmt": format_bytes(st.st_size),
                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "old_installer": False, "superseded_by": "",
                "installed_product": "", "installed_note": "",
            })
    out["old"] = installers.flag_old_installers(files)
    try:
        out["installed"] = installers.flag_installed(files)
    except Exception as e:
        out["note"] = f"Installed-product check skipped: {e}"
    files.sort(key=lambda f: (not (f["old_installer"] or f["installed_product"]), -f["size"]))
    out["files"] = files
    out["reclaimable_bytes"] = sum(f["size"] for f in files
                                   if f["old_installer"] or f["installed_product"])
    out["reclaimable_fmt"] = format_bytes(out["reclaimable_bytes"])
    return out


# ─── 2. Package-manager, Docker and AI caches ──────────────────
def _package_cache_defs():
    la, ad, home = _localappdata(), _appdata(), _home()
    return [
        ("npm", [os.path.join(la, "npm-cache"), os.path.join(ad, "npm-cache")],
         "npm cache clean --force"),
        ("yarn", [os.path.join(la, "Yarn", "Cache")], "yarn cache clean"),
        ("pnpm", [os.path.join(la, "pnpm", "store"), os.path.join(la, "pnpm-store")],
         "pnpm store prune"),
        ("NuGet", [os.path.join(home, ".nuget", "packages"),
                   os.path.join(la, "NuGet", "v3-cache"),
                   os.path.join(la, "NuGet", "Cache"),
                   os.path.join(la, "NuGet", "plugins-cache")],
         "dotnet nuget locals all --clear"),
    ]


_DOCKER_SIZE_RE = re.compile(r"([\d.]+)\s*([kKMGTP]?B)")
_DOCKER_UNITS = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "PB": 1e15}


def parse_docker_size(text):
    """'1.2GB (50%)' -> 1200000000. Docker reports decimal units."""
    m = _DOCKER_SIZE_RE.search(text or "")
    if not m:
        return 0
    return int(float(m.group(1)) * _DOCKER_UNITS.get(m.group(2).upper(), 1))


def docker_usage(run=subprocess.run):
    """Dangling images + build cache via the docker CLI. Read-only commands."""
    entry = {"tool": "Docker", "present": False, "bytes": 0, "parts": [],
             "hint": "docker image prune  /  docker builder prune", "note": ""}
    if not shutil.which("docker"):
        entry["note"] = "Docker CLI not found."
        return entry
    try:
        df = run(["docker", "system", "df", "--format", "{{json .}}"],
                 capture_output=True, text=True, timeout=30,
                 creationflags=_WIN_NO_WINDOW)
        if df.returncode != 0:
            entry["note"] = "Docker is installed but the engine is not running."
            return entry
        entry["present"] = True
        for line in (df.stdout or "").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("Type") == "Build Cache":
                b = parse_docker_size(row.get("Reclaimable") or row.get("Size"))
                entry["parts"].append({"name": "Build cache (reclaimable)", "bytes": b,
                                       "bytes_fmt": format_bytes(b)})
                entry["bytes"] += b
        dang = run(["docker", "images", "--filter", "dangling=true", "--format", "{{.Size}}"],
                   capture_output=True, text=True, timeout=30,
                   creationflags=_WIN_NO_WINDOW)
        b = sum(parse_docker_size(x) for x in (dang.stdout or "").splitlines())
        entry["parts"].append({"name": "Dangling images", "bytes": b,
                               "bytes_fmt": format_bytes(b)})
        entry["bytes"] += b
    except Exception as e:
        entry["note"] = f"Docker query failed: {e}"
    entry["bytes_fmt"] = format_bytes(entry["bytes"])
    return entry


def ai_cache_crossref():
    """pip / Hugging Face / Ollama, taken from the AI Storage Report.

    Uses the last completed report when there is one; otherwise runs only
    those three of its scanners. The AI module stays the single owner.
    """
    from scanners import ai_storage
    wanted = ("pip cache", "HuggingFace", "Ollama")
    rep = ai_storage.ai_storage_results
    if rep.get("status") == "complete":
        tools = [t for t in rep.get("tools", []) if t["tool"] in wanted]
        source = f"AI Storage Report ({rep.get('last_scan')})"
    else:
        tools = []
        for fn in (ai_storage.scan_pip_cache, ai_storage.scan_huggingface,
                   ai_storage.scan_ollama):
            try:
                tools.append(fn())
            except Exception:
                pass
        source = "AI Storage scanners"
    return [{"tool": t["tool"], "present": t["present"], "paths": [t["path"]],
             "bytes": t["bytes"], "bytes_fmt": t["bytes_fmt"], "files": t["files"],
             "hint": {"pip cache": "pip cache purge"}.get(t["tool"], "see AI Storage page"),
             "note": t.get("note", ""), "source": source} for t in tools]


def package_caches():
    out = []
    for tool, paths, hint in _package_cache_defs():
        present = [p for p in paths if os.path.isdir(p)]
        total = files = 0
        approx = False
        for p in present:
            b, n, a = tree_size(p)
            total, files, approx = total + b, files + n, approx or a
        out.append({"tool": tool, "present": bool(present), "paths": present or paths[:1],
                    "bytes": total, "bytes_fmt": format_bytes(total), "files": files,
                    "approximate": approx, "hint": hint, "source": "clutter scan",
                    "note": "" if present else "Not found."})
    out.append(docker_usage())
    out.extend(ai_cache_crossref())
    return out


# ─── 3. Recycle Bin per drive ──────────────────────────────────
class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("i64Size", ctypes.c_longlong),
                ("i64NumItems", ctypes.c_longlong)]


DRIVE_REMOVABLE, DRIVE_FIXED = 2, 3


def local_drives():
    if not IS_WINDOWS:
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    drives = []
    for i in range(26):
        if mask & (1 << i):
            root = f"{chr(65 + i)}:\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) in (DRIVE_REMOVABLE, DRIVE_FIXED):
                drives.append(root)
    return drives


def recycle_bins():
    """Size and item count of the Recycle Bin on every local drive."""
    out = []
    for root in local_drives():
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(info)
        try:
            hr = ctypes.windll.shell32.SHQueryRecycleBinW(root, ctypes.byref(info))
        except Exception:
            hr = -1
        out.append({"drive": root, "bin": os.path.join(root, "$Recycle.Bin"),
                    "ok": hr == 0, "bytes": int(info.i64Size) if hr == 0 else 0,
                    "bytes_fmt": format_bytes(int(info.i64Size) if hr == 0 else 0),
                    "items": int(info.i64NumItems) if hr == 0 else 0})
    return out


# ─── 4. Hibernation file ───────────────────────────────────────
def _reg_dword(path, name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            return int(winreg.QueryValueEx(k, name)[0])
    except Exception:
        return None


def hibernation_info():
    sysroot = os.environ.get("SystemDrive", "C:") + os.sep
    size = 0
    present = False
    try:
        # scandir reads directory metadata only; stat() on hiberfil.sys
        # itself can be refused while Windows holds it open.
        with os.scandir(sysroot) as it:
            for e in it:
                if e.name.lower() == "hiberfil.sys":
                    present = True
                    size = e.stat(follow_symlinks=False).st_size
                    break
    except OSError:
        pass
    enabled = _reg_dword(r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled")
    fast = _reg_dword(r"SYSTEM\CurrentControlSet\Control\Session Manager\Power",
                      "HiberbootEnabled")
    return {
        "path": os.path.join(sysroot, "hiberfil.sys"),
        "present": present, "bytes": size, "bytes_fmt": format_bytes(size),
        "hibernate_enabled": bool(enabled) if enabled is not None else present,
        "fast_startup": bool(fast),
        "warning": ("Disabling hibernation deletes hiberfil.sys and also turns off "
                    "Fast Startup, so cold boots may be slower. Reversible with "
                    "'powercfg /hibernate on' (Administrator)."),
    }


# ─── 5. Orphaned AppData (REPORT ONLY, conservative) ───────────
# Folders that belong to Windows itself, to shared runtimes, or to tools whose
# data folder name never matches a product name. Never reported.
_APPDATA_SKIP = {
    "microsoft", "packages", "temp", "programs", "comms", "connecteddevicesplatform",
    "d3dscache", "crashdumps", "isolatedstorage", "peerdistrepub", "publishers",
    "virtualstore", "microsoft_corporation", "package cache", "history",
    "npm", "npm-cache", "pip", "nuget", "yarn", "pnpm", "pnpm-store", "docker",
    "python", "pypa", "jedi", "fontconfig", "gtk-3.0", "cache", "caches", "logs",
    "identityservice", ".identityservice", "squirreltemp", "elevateddiagnostics",
    "adobe", "apple", "apple computer", "google", "mozilla", "nvidia", "nvidia corporation",
    "amd", "intel", "realtek", "windows", "windowsapps", "low", "locallow",
    "mtt", "mtt infinite optimizer", "mtt windowzen",
}
_CORP_WORDS = re.compile(r"\b(inc|llc|ltd|limited|corp|corporation|co|gmbh|ag|sa|bv|"
                         r"software|technologies|technology|the)\b")
STALE_DAYS = 180


def _norm(text):
    t = _CORP_WORDS.sub(" ", (text or "").lower())
    return re.sub(r"[^a-z0-9]+", "", t)


def _newest_mtime(path):
    """Newest mtime of the folder and its direct children (cheap)."""
    newest = 0.0
    try:
        newest = os.stat(path).st_mtime
        with os.scandir(path) as it:
            for e in it:
                try:
                    newest = max(newest, e.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    pass
    except OSError:
        pass
    return newest


def _claimed(dir_name, claims):
    n = _norm(dir_name)
    if len(n) < 3:
        return True                      # too short to judge — keep quiet
    for c in claims:
        if len(c) >= 3 and (n in c or c in n):
            return True
    return False


def orphaned_appdata(roots=None, inventory=None, stale_days=STALE_DAYS, now=None):
    if roots is None:
        roots = [_appdata(), _localappdata(),
                 os.path.join(os.path.dirname(_localappdata()), "LocalLow")]
    if inventory is None:
        inventory = installers.installed_inventory()
    if not inventory:
        return {"folders": [], "note": "Uninstall registry unreadable — nothing reported."}
    claims = set()
    for e in inventory:
        for field in ("name", "publisher"):
            v = _norm(e.get(field))
            if v:
                claims.add(v)
        loc = (e.get("location") or "").rstrip("\\/")
        if loc:
            claims.add(_norm(os.path.basename(loc)))
    cutoff = (now or datetime.now()) - timedelta(days=stale_days)
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            entries = list(os.scandir(root))
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            low = e.name.lower()
            if low in _APPDATA_SKIP or low.startswith((".", "{", "~")):
                continue
            if is_cloud_sync_path(e.path)[0] or is_cloud_placeholder(e.path):
                continue
            if _claimed(e.name, claims):
                continue
            newest = _newest_mtime(e.path)
            if newest and datetime.fromtimestamp(newest) > cutoff:
                continue                 # touched recently — probably in use
            b, n, approx = tree_size(e.path)
            found.append({"path": e.path, "name": e.name, "root": root,
                          "bytes": b, "bytes_fmt": format_bytes(b), "files": n,
                          "approximate": approx,
                          "last_change": datetime.fromtimestamp(newest).strftime("%Y-%m-%d")
                          if newest else ""})
    found.sort(key=lambda f: f["bytes"], reverse=True)
    return {"folders": found,
            "note": (f"Folders no installed program claims and unchanged for "
                     f"{stale_days}+ days. Possible leftovers — verify before removing; "
                     f"portable apps and per-user tools can look the same.")}


# ─── Full report ───────────────────────────────────────────────
SECTIONS = ("installers", "package_caches", "recycle_bins", "hibernation", "orphaned_appdata")

clutter_results = {"status": "idle", "last_scan": None, "read_only": True}
_lock = threading.Lock()


def scan_clutter(sections=None, downloads_dir=None):
    """Build the report. Deletes nothing."""
    wanted = [s for s in (sections or SECTIONS) if s in SECTIONS]
    log_activity(f"Clutter scan started (report only): {', '.join(wanted)}", "TASK")
    rep = {}
    runners = {
        "installers": lambda: scan_downloads_installers(downloads_dir),
        "package_caches": package_caches,
        "recycle_bins": recycle_bins,
        "hibernation": hibernation_info,
        "orphaned_appdata": orphaned_appdata,
    }
    for key in wanted:
        try:
            rep[key] = runners[key]()
        except Exception as e:
            rep[key] = {"error": str(e)}
            log_activity(f"Clutter scan: {key} failed: {e}", "WARN")
    with _lock:
        clutter_results.clear()
        clutter_results.update(rep)
        clutter_results.update({
            "status": "complete", "sections": wanted, "read_only": True,
            "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "platform_supported": IS_WINDOWS,
        })
    log_activity("Clutter scan complete", "SUCCESS")
    return dict(clutter_results)
