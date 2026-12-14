"""The one file walker behind the Large File and Duplicate finders (read-only).

A finder may be pointed at a folder or a whole drive. Wherever it starts, it
never enters Windows, Program Files, ProgramData, system folders, this app's
own data, or folder links, and never reports online-only cloud files.
"""
import os
import sys

from core.safety import is_cloud_placeholder, is_excluded_path
from core.state import BASE_DIR

_SYSTEM_DIRS = {"$recycle.bin", "system volume information", "recovery", "windows.old", "$windows.~bt",
                "$windows.~ws", "$winreagent", "config.msi", "msocache", "perflogs"}
_SYSTEM_FILES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "dumpstack.log", "dumpstack.log.tmp", "bootmgr"}


class Cancelled(Exception):
    """The user stopped the scan."""


def system_roots():
    """Folders a finder never scans, whatever the user types. No exceptions:
    unlike core.safety, a finder has no business in C:\\Windows\\Temp either."""
    drive = os.environ.get("SystemDrive", "C:") + os.sep
    roots = [os.environ.get("SystemRoot") or drive + "Windows",
             os.environ.get("ProgramFiles") or drive + "Program Files",
             os.environ.get("ProgramFiles(x86)") or drive + "Program Files (x86)",
             os.environ.get("ProgramData") or drive + "ProgramData"]
    return [os.path.normcase(os.path.abspath(r)) for r in roots]


def _own_roots():
    from core.appdata import data_dir
    own = [data_dir()] + ([BASE_DIR] if getattr(sys, "frozen", False) else [])
    return [os.path.normcase(os.path.abspath(r)) for r in own]


def _under(norm, roots):
    return next((r for r in roots if norm == r or norm.startswith(r + os.sep)), "")


def is_drive_root(path):
    return os.path.splitdrive(os.path.abspath(path))[1] in ("", os.sep, "/")


def root_problem(path):
    """Why ``path`` cannot be a scan root, or ''. Scanning only reads, so a
    whole drive or the user folder is fine here; deleting one never is."""
    if not path or not os.path.isdir(path):
        return "not a folder"
    norm = os.path.normcase(os.path.abspath(path))
    if _under(norm, system_roots()):
        return "Windows, Program Files and ProgramData are never scanned"
    if _under(norm, _own_roots()):
        return "this app's own data"
    if is_drive_root(path) or norm == os.path.normcase(os.path.expanduser("~")):
        return ""
    excluded, reason = is_excluded_path(path)
    return reason if excluded else ""


def scan_files(roots, skip_dirs=(), tick=None):
    """Yield (path, stat) for every ordinary file under ``roots``, once each.

    ``skip_dirs``: folder names to leave out unless a root is inside one.
    ``tick(count)`` runs every 500 files and may raise Cancelled.
    """
    blocked = system_roots() + _own_roots()
    skip = {d.lower() for d in skip_dirs}
    seen_dirs, count = set(), 0
    for root in roots:
        root = os.path.abspath(root)
        names = _SYSTEM_DIRS | (skip - {p.lower() for p in root.split(os.sep)})
        stack = [root]
        while stack:
            base = stack.pop()
            norm = os.path.normcase(base)
            if norm in seen_dirs:                # overlapping roots
                continue
            seen_dirs.add(norm)
            at_top = is_drive_root(base)
            try:
                with os.scandir(base) as it:
                    entries = list(it)
            except OSError:
                continue
            for e in entries:
                try:
                    if e.is_symlink() or e.is_junction():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name.lower() not in names and not _under(os.path.normcase(e.path), blocked):
                            stack.append(e.path)
                        continue
                    count += 1
                    if tick and count % 500 == 0:
                        tick(count)
                    if not e.is_file(follow_symlinks=False) or (at_top and e.name.lower() in _SYSTEM_FILES):
                        continue
                    # Details come with the folder listing on Windows. A stat
                    # call per file instead makes a whole drive many times slower.
                    st = e.stat(follow_symlinks=False)
                except (OSError, ValueError):
                    continue
                if not is_cloud_placeholder(st):
                    yield e.path, st
