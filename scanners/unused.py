"""Installed apps that have not been opened for a long time (report only).

Last-used comes from what Windows records: UserAssist (programs this user
opened from the Start menu, taskbar or Explorer), Prefetch (readable only as
administrator), and what is running now. The newest record wins, so an app is
flagged only when every record is old. An app Windows has no record for is
reported as "not recorded", never as unused.
"""
import codecs
import os
import re
import struct
import time
from datetime import datetime

import psutil

from core.state import IS_WINDOWS
from core.util import format_bytes
from scanners.apps import _scan_apps_from_registry

try:
    import winreg
except ImportError:
    winreg = None

_UA = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist"
_FOLDERS = {
    "{6D809377-6AF0-444B-8957-A3773F02200E}": "ProgramFiles",
    "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}": "ProgramFiles(x86)",
    "{F38BF404-1D43-42F2-9305-67DE0B28FC23}": "SystemRoot",
    "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}": "LOCALAPPDATA",
}
# Program names shared by many apps: a Prefetch match on these says nothing.
_GENERIC = re.compile(r"^(setup|install|unins|update|launcher|helper|app|main|start|run|python|java|node)", re.I)
NOTE = ("Last opened comes from Windows' own records for your account and can miss apps started in other ways. "
        "Check before you uninstall. Nothing is removed from this list.")


def _from_filetime(ft):
    return ft / 1e7 - 11644473600 if ft else 0.0


def read_userassist():
    """{decoded name: last run (Unix time)}"""
    out = {}
    if winreg is None:
        return out
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _UA) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i) + r"\Count") as k:
                        for j in range(winreg.QueryInfoKey(k)[1]):
                            name, data, _t = winreg.EnumValue(k, j)
                            if isinstance(data, bytes) and len(data) == 72:
                                when = _from_filetime(struct.unpack("<Q", data[60:68])[0])
                                if when > 0:
                                    name = codecs.decode(name, "rot13")
                                    out[name] = max(out.get(name, 0), when)
                except OSError:
                    continue
    except OSError:
        pass
    return out


def _expand(name):
    m = re.match(r"(\{[0-9A-Fa-f-]{36}\})\\(.*)", name)
    if m and m.group(1).upper() in _FOLDERS:
        return os.path.join(os.environ.get(_FOLDERS[m.group(1).upper()], ""), m.group(2))
    return name


def read_prefetch():
    """{EXE NAME: last run}; empty when not running as administrator."""
    folder = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Prefetch")
    out = {}
    try:
        with os.scandir(folder) as it:
            for e in it:
                m = re.match(r"(.+\.EXE)-[0-9A-F]+\.pf$", e.name, re.I)
                if m:
                    out[m.group(1).lower()] = max(out.get(m.group(1).lower(), 0), e.stat().st_mtime)
    except OSError:
        pass
    return out


def _norm(text):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\(.*?\)|\b\d[\d.]*\b|\bversion\b", " ", (text or "").lower()))


def _app_folder(app):
    """The app's own folder, only when it is specific enough to match by."""
    loc = (app.get("install_location") or "").strip().strip('"').rstrip("\\/")
    if not loc:
        icon = (app.get("display_icon") or "").split(",")[0].strip().strip('"')
        loc = os.path.dirname(icon) if icon.lower().endswith(".exe") else ""
    loc = os.path.normcase(loc)
    shared = {os.path.normcase(os.environ.get(v, "")) for v in ("ProgramFiles", "ProgramFiles(x86)", "SystemRoot",
                                                                "LOCALAPPDATA", "ProgramData", "APPDATA")}
    if loc.startswith(os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows"))):
        return ""
    return loc if len(loc) > 3 and loc not in shared else ""


def last_used(app, records, prefetch, running):
    """(timestamp or 0, source)."""
    folder, name = _app_folder(app), _norm(app["name"])
    best, source = 0.0, ""
    for raw, when in records.items():
        path = os.path.normcase(_expand(raw))
        leaf = _norm(os.path.splitext(os.path.basename(path.replace("!", "\\")))[0])
        ident = _norm(raw.split("!")[0])
        hit = (folder and path.startswith(folder + os.sep)) or \
            (len(name) > 3 and len(leaf) > 3 and (leaf in name or name in leaf)) or \
            (os.sep not in raw and len(name) > 3 and (name in ident or (len(ident) > 3 and ident in name)))
        if hit and when > best:
            best, source = when, "opened"
    if folder:
        if any(p.startswith(folder + os.sep) for p in running):
            return time.time(), "running now"
        if prefetch:
            try:
                exes = [e.name.lower() for e in os.scandir(folder) if e.name.lower().endswith(".exe")]
            except OSError:
                exes = []
            for exe in exes:
                if not _GENERIC.match(exe) and prefetch.get(exe, 0) > best:
                    best, source = prefetch[exe], "ran"
    return best, source


def report(months=6, apps=None, records=None, prefetch=None, running=None, now=None):
    now = now or time.time()
    apps = _scan_apps_from_registry() if apps is None else apps
    records = read_userassist() if records is None else records
    prefetch = read_prefetch() if prefetch is None else prefetch
    if running is None:
        running = [os.path.normcase(p.info["exe"]) for p in psutil.process_iter(["exe"]) if p.info["exe"]]
    rows = []
    for a in apps:
        when, source = last_used(a, records, prefetch, running)
        days = int((now - when) / 86400) if when else None
        size = int((a.get("size_mb") or 0) * 1024 * 1024)
        rows.append({
            "name": a["name"], "publisher": a.get("publisher", ""), "uninstall_cmd": a.get("uninstall_cmd", ""),
            "install_date": a.get("install_date", ""), "bytes": size, "size_fmt": format_bytes(size) if size else "",
            "last_used": datetime.fromtimestamp(when).strftime("%Y-%m-%d") if when else "", "source": source,
            "days": days, "unused": days is not None and days >= months * 30,
            "months": days // 30 if days is not None else None})
    rows.sort(key=lambda r: (not r["unused"], r["days"] is None, -r["bytes"]))
    flagged = [r for r in rows if r["unused"]]
    return {"apps": rows, "unused_bytes": sum(r["bytes"] for r in flagged), "unused_count": len(flagged), "months": months, "note": NOTE, "read_only": True,
            "unused_fmt": format_bytes(sum(r["bytes"] for r in flagged)),
            "not_recorded": sum(1 for r in rows if r["days"] is None), "supported": IS_WINDOWS}
