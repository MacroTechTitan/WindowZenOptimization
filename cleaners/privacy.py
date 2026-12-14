"""Privacy cleaner: browser data and Windows traces, for this user only.

Everything here is permanent, the same as the "clear" buttons in the browsers
and in Windows, so it is tightly scoped. A request names category ids; the
paths, tables and registry keys come only from the catalog built below. File
removal refuses anything outside the category's own folder and never follows
a link. Bookmarks, saved passwords and extensions are in no category.

A browser's cookies, history and downloads are left alone while it is running.
No program is ever closed.
"""
import glob
import os
import re
import sqlite3
import stat
import subprocess
from contextlib import closing

import psutil

from core import activity_log
from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import format_bytes, log_activity
from scanners.deepclean import browser_cache_dirs

try:
    import winreg
except ImportError:
    winreg = None

SCOPE = ("Clears local traces and frees space on THIS PC. This is privacy hygiene — it does not make you anonymous "
         "online and does not affect what websites, your network, or your ISP can see.")

BROWSERS = {
    "chrome": ("Chrome", "chrome.exe", r"Google\Chrome\User Data"),
    "edge": ("Edge", "msedge.exe", r"Microsoft\Edge\User Data"),
    "firefox": ("Firefox", "firefox.exe", None),
}
EXPLORER = r"Software\Microsoft\Windows\CurrentVersion\Explorer"


def _local(*p):
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), *p)


def _roaming(*p):
    return os.path.join(os.environ.get("APPDATA", ""), *p)


# ─── Databases ─────────────────────────────────────────────────
# Chromium keeps page history and download history in one file.
_CHROMIUM_DOWNLOADS = {"downloads", "downloads_url_chains", "downloads_slices", "edge_downloads"}
_CHROMIUM_KEEP = {"meta", "history_sync_metadata", "journey_sync_metadata", "journey_collections",
                  "journey_collection_items"}
_ACTIVITY = {"Activity", "ActivityOperation", "Activity_PackageId", "Asset"}


def _tables(db):
    return [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]


def _wipe(db, names):
    for t in _tables(db):
        if t in names:
            db.execute(f'DELETE FROM "{t}"')


def chromium_history(db):
    _wipe(db, {t for t in _tables(db) if not t.startswith("sqlite_")} - _CHROMIUM_KEEP - _CHROMIUM_DOWNLOADS)


def chromium_downloads(db):
    _wipe(db, _CHROMIUM_DOWNLOADS)


def firefox_history(db):
    """Visits and the pages only they refer to. Bookmarked pages stay."""
    _wipe(db, {"moz_historyvisits", "moz_historyvisits_extra", "moz_inputhistory", "moz_places_metadata",
               "moz_places_metadata_search_queries"})
    kept = "SELECT fk FROM moz_bookmarks WHERE fk IS NOT NULL"
    tables = set(_tables(db))
    if "moz_annos" in tables:
        db.execute(f"DELETE FROM moz_annos WHERE place_id NOT IN ({kept})")
    db.execute(f"DELETE FROM moz_places WHERE id NOT IN ({kept})")
    db.execute("UPDATE moz_places SET visit_count = 0, last_visit_date = NULL")
    if "moz_origins" in tables:
        db.execute("DELETE FROM moz_origins WHERE id NOT IN "
                   "(SELECT origin_id FROM moz_places WHERE origin_id IS NOT NULL)")


def firefox_downloads(db):
    if {"moz_annos", "moz_anno_attributes"} <= set(_tables(db)):
        db.execute("DELETE FROM moz_annos WHERE anno_attribute_id IN "
                   "(SELECT id FROM moz_anno_attributes WHERE name LIKE 'downloads/%')")


def activity_history(db):
    _wipe(db, _ACTIVITY)


def _edit_db(path, change):
    """Run ``change`` in one transaction, then return the space to Windows."""
    with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("BEGIN IMMEDIATE")
        try:
            change(db)
            db.execute("COMMIT")
        except sqlite3.Error:
            db.execute("ROLLBACK")
            raise
        try:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("VACUUM")
        except sqlite3.Error:
            pass                              # the rows are gone; only the file size stays


# ─── Catalog ───────────────────────────────────────────────────
def _profiles(key):
    base = BROWSERS[key][2]
    if base is None:
        return [p for p in glob.glob(glob.escape(_roaming(r"Mozilla\Firefox\Profiles")) + r"\*") if os.path.isdir(p)]
    root = _local(base)
    try:
        return [e.path for e in os.scandir(root)
                if e.is_dir() and (e.name in ("Default", "Guest Profile") or re.fullmatch(r"Profile \d+", e.name))]
    except OSError:
        return []


def _files(root, *patterns):
    return [(p, root) for pat in patterns for p in glob.glob(os.path.join(glob.escape(root), pat)) if os.path.isfile(p)]


def _browser_items(key):
    name, exe, _base = BROWSERS[key]
    profiles = _profiles(key)
    if not profiles:
        return []
    caches = [d for d in browser_cache_dirs().get(name, []) if os.path.isdir(d)]
    if key == "firefox":
        cookies = [f for p in profiles for f in _files(p, "cookies.sqlite*")]
        history = [(os.path.join(p, "places.sqlite"), firefox_history) for p in profiles]
        downloads = [(os.path.join(p, "places.sqlite"), firefox_downloads) for p in profiles]
        extra = []
    else:
        cookies = [f for p in profiles for f in _files(p, r"Network\Cookies", r"Network\Cookies-journal",
                                                       "Cookies", "Cookies-journal")]
        history = [(os.path.join(p, "History"), chromium_history) for p in profiles]
        downloads = [(os.path.join(p, "History"), chromium_downloads) for p in profiles]
        extra = [f for p in profiles for f in _files(p, "Visited Links", "Top Sites*", "Shortcuts*", "Favicons*",
                                                     "HistoryEmbeddings*")]
    sync = "If browser sync is on, history can come back from your account."
    rows = [
        ("cache", "Cache", "Copies of web content. Sites load it again when needed.", {"dirs": caches}),
        ("cookies", "Cookies", "Signs you out of websites.", {"files": cookies}),
        ("history", "Browsing history", sync + " Bookmarks stay; their icons load again.",
         {"dbs": history, "files": extra}),
        ("downloads", "Download history", "The list of downloads only. The downloaded files stay.", {"dbs": downloads}),
    ]
    out = []
    for cat, label, note, what in rows:
        what["dbs"] = [d for d in what.get("dbs", []) if os.path.isfile(d[0])]
        if any(what.values()):
            out.append({"id": f"{key}:{cat}", "group": name, "label": label, "note": note, "exe": exe,
                        "must_close": cat != "cache", **what})
    return out


def _windows_items():
    recent = _roaming(r"Microsoft\Windows\Recent")
    explorer = _local(r"Microsoft\Windows\Explorer")
    timeline = glob.glob(glob.escape(_local("ConnectedDevicesPlatform")) + r"\*\ActivitiesCache.db")
    rows = [
        ("recent", "Recent documents", "The Recent Items list. Your documents, pinned items and jump lists stay.",
         {"files": _files(recent, "*.lnk"), "keys": [EXPLORER + r"\RecentDocs"]}),
        ("run", "Run box history", "Commands typed in the Run box.", {"keys": [EXPLORER + r"\RunMRU"]}),
        ("explorer", "File Explorer address and search history", "Addresses and searches typed in File Explorer.",
         {"keys": [EXPLORER + r"\TypedPaths", EXPLORER + r"\WordWheelQuery"]}),
        ("activity", "Activity History", "The list of apps and files Windows kept for its timeline.",
         {"dbs": [(p, activity_history) for p in timeline]}),
        ("clipboard", "Clipboard history", "Items shown by Windows key + V. Pinned items stay.", {"clipboard": True}),
        ("thumbnails", "Thumbnail cache", "Windows makes thumbnails again when a folder is opened.",
         {"files": _files(explorer, "thumbcache_*.db")}),
    ]
    return [{"id": f"windows:{k}", "group": "Windows", "label": label, "note": note, "exe": "", "must_close": False,
             **what} for k, label, note, what in rows]


def catalog():
    if not IS_WINDOWS:
        return []
    return [i for key in BROWSERS for i in _browser_items(key)] + _windows_items()


# ─── Measuring ─────────────────────────────────────────────────
def _tree(root):
    """(files, folders deepest first) inside root, never through a link."""
    files, dirs = [], []
    for base, subs, names in os.walk(root):
        subs[:] = [d for d in subs if not os.path.isjunction(os.path.join(base, d))
                   and not os.path.islink(os.path.join(base, d))]
        files += [os.path.join(base, n) for n in names]
        dirs += [os.path.join(base, d) for d in subs]
    return files, dirs[::-1]


def _size(paths):
    total = 0
    for p in paths:
        try:
            total += os.lstat(p).st_size
        except OSError:
            pass
    return total


def _count_key(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            subs, values, _t = winreg.QueryInfoKey(k)
            return values + sum(_count_key(f"{path}\\{winreg.EnumKey(k, i)}") for i in range(subs))
    except OSError:
        return 0


def measure(item):
    """(bytes on disk, number of files or registry entries)."""
    files = [p for d in item.get("dirs", []) for p in _tree(d)[0]] + [p for p, _r in item.get("files", [])]
    entries = sum(_count_key(k) for k in item.get("keys", []))
    return _size(files), len(files) + entries


def running_exes():
    return {(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])}


def scan(items=None, running=None):
    running = running_exes() if running is None else running
    out = []
    for i in catalog() if items is None else items:
        size, count = measure(i)
        shared = bool(i.get("dbs"))            # part of a larger file: no honest size to give
        out.append({"id": i["id"], "group": i["group"], "label": i["label"], "note": i["note"],
                    "bytes": size, "count": count,
                    "amount": "" if shared or i.get("clipboard") else
                    f"{format_bytes(size)} in {count} file(s)" if size else f"{count} item(s)",
                    "running": bool(i["exe"]) and i["exe"] in running, "must_close": i["must_close"]})
    return {"items": out, "scope": SCOPE, "supported": IS_WINDOWS}


# ─── Clearing ──────────────────────────────────────────────────
def _remove(path, root):
    """Delete one file that really is inside root. Returns '' or a reason."""
    real_root, real = os.path.realpath(root), os.path.realpath(path)
    if not os.path.normcase(real).startswith(os.path.normcase(real_root) + os.sep):
        return "outside this category's folder"
    try:
        try:
            os.unlink(path)
        except PermissionError:
            os.chmod(path, stat.S_IWRITE)
            os.unlink(path)
        return ""
    except FileNotFoundError:
        return ""
    except OSError:
        return "in use"


def _clear_key(path):
    """Remove the values and subkeys of one listed HKCU key, not the key."""
    removed = 0
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_ALL_ACCESS) as k:
            while winreg.QueryInfoKey(k)[0]:
                sub = winreg.EnumKey(k, 0)
                removed += _clear_key(f"{path}\\{sub}")
                winreg.DeleteKey(k, sub)
            while winreg.QueryInfoKey(k)[1]:
                winreg.DeleteValue(k, winreg.EnumValue(k, 0)[0])
                removed += 1
    except FileNotFoundError:
        pass
    return removed


_CLIPBOARD = ("$t=[Windows.ApplicationModel.DataTransfer.Clipboard,Windows.ApplicationModel.DataTransfer,"
              "ContentType=WindowsRuntime]; if(-not $t::IsHistoryEnabled()){'off'} elseif($t::ClearHistory()){'ok'} "
              "else {'refused'}")


def _clear_clipboard():
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", _CLIPBOARD],
                           capture_output=True, text=True, timeout=30, creationflags=_WIN_NO_WINDOW)
        return (r.stdout or "").strip() or "refused"
    except (OSError, subprocess.SubprocessError):
        return "refused"


def clear_item(item, running):
    """Clear one catalog item. Returns {label, count, bytes, skipped, error}."""
    res = {"label": f"{item['group']}: {item['label']}", "count": 0, "bytes": 0, "skipped": 0, "error": ""}
    if item["must_close"] and item["exe"] in running:
        res["error"] = f"{item['group']} is running, so this was left alone. Close it and try again."
        return res
    folders = []
    targets = list(item.get("files", []))
    for d in item.get("dirs", []):
        files, subs = _tree(d)
        targets += [(p, d) for p in files]
        folders += subs
    for path, root in targets:
        size = _size([path])
        if _remove(path, root):
            res["skipped"] += 1
        else:
            res["count"] += 1
            res["bytes"] += size
    for d in folders:
        try:
            os.rmdir(d)                        # only ever succeeds on an empty folder
        except OSError:
            pass
    for path, change in item.get("dbs", []):
        before = _size([path, path + "-wal"])
        try:
            _edit_db(path, change)
            res["count"] += 1
            res["bytes"] += max(0, before - _size([path, path + "-wal"]))
        except sqlite3.Error as e:
            res["skipped"] += 1
            res["error"] = f"The list is in use or could not be changed ({e})."
    for key in item.get("keys", []):
        try:
            res["count"] += _clear_key(key)
        except OSError as e:
            res["error"] = f"Windows refused: {e.strerror or e}"
    if item.get("clipboard"):
        answer = _clear_clipboard()
        if answer == "ok":
            res["count"] = 1
        else:
            res["error"] = ("Clipboard history is turned off, so there was nothing to clear." if answer == "off"
                            else "Windows did not clear the clipboard history. Use Settings > System > Clipboard.")
    return res


def clear(ids, items=None, running=None, restore_point=None):
    """Clear the selected categories and report each one."""
    by_id = {i["id"]: i for i in (catalog() if items is None else items)}
    running = running_exes() if running is None else running
    op = activity_log.start("privacy_clean")
    activity_log.set_restore_point(op, restore_point or {})
    rows = []
    for i in dict.fromkeys(ids):
        if i not in by_id:
            continue
        r = clear_item(by_id[i], running)
        rows.append(r)
        activity_log.add_section(
            op, r["label"], count=r["count"], bytes_freed=r["bytes"], permanent=True,
            skipped=[{"path": f"{r['skipped']} file(s)", "reason": "in use by a running program"}] if r["skipped"] else [],
            errors=[{"path": r["label"], "error": r["error"]}] if r["error"] else [])
    done = [r for r in rows if r["count"]]
    total = sum(r["bytes"] for r in rows)
    message = f"{len(done)} of {len(rows)} selected item(s) cleared, {format_bytes(total)} freed."
    activity_log.finish(op, "completed" if done or not any(r["error"] for r in rows) else "failed", message)
    log_activity("Privacy cleaner: " + message, "SUCCESS" if done else "WARN")
    return {"status": "ok", "rows": rows, "bytes": total, "bytes_fmt": format_bytes(total), "message": message}
