"""Small file utilities (v1.7 #3): batch renamer, disk-usage report,
empty-folder cleaner, secure shredder.

* Renamer  — preview first, then rename; never overwrites (os.rename refuses
             an existing target on Windows, and every target is checked
             again just before); one-click undo from a stored mapping.
* Usage    — REPORT ONLY. Reads sizes; deletes nothing.
* Empty    — lists folders that hold nothing at all (no files, no links, no
             non-empty subfolders). Removal: Recycle Bin on drives that have
             one, after a restore point; on drives without a bin (network,
             removable) only with an explicit permanent confirm, and then
             with os.rmdir, which cannot remove a folder that holds anything.
* Shredder — the ONE intentionally destructive tool: one user-picked file,
             overwritten with random data, then deleted. Never a folder or
             a pattern. System folders, cloud-synced files and links refused.
"""
import ctypes
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime

from core import activity_log
from core.appdata import data_dir
from core.safety import (check_deletable, excluded_roots, guard_batch, is_cloud_placeholder,
                         is_cloud_sync_path, send_to_recycle_bin)
from core.state import IS_WINDOWS
from core.util import format_bytes, log_activity, log_undo
from core.walk import _SYSTEM_DIRS, _own_roots, _under, system_roots

FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4


def _attrs(st):
    return getattr(st, "st_file_attributes", 0) or 0


def _is_link_entry(e):
    try:
        return e.is_symlink() or e.is_junction()
    except OSError:
        return True


def _protected_folder(path):
    """'' or why a folder is off limits for renaming in / removing."""
    norm = os.path.normcase(os.path.abspath(path))
    hit = _under(norm, system_roots() + [os.path.normcase(r) for r in excluded_roots()] + _own_roots())
    if hit:
        return f"protected system location ({hit})"
    return ""


# ═══ (a) Batch renamer ═════════════════════════════════════════
MAX_RENAME = 5000
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
CASES = ("none", "lower", "upper", "title")


def name_problem(name):
    if not name or name in (".", ".."):
        return "empty name"
    if _INVALID.search(name):
        return 'contains a character Windows does not allow (< > : " / \\ | ? *)'
    if name[-1] in ". ":
        return "ends with a dot or space"
    if name.split(".")[0].lower() in _RESERVED:
        return "a name Windows reserves"
    if len(name) > 255:
        return "longer than 255 characters"
    return ""


def new_name(name, rules, index):
    """Apply the rules to one file name. The extension is kept as it is."""
    stem, ext = os.path.splitext(name)
    strip = rules.get("strip") or ""
    if strip:
        stem = "".join(ch for ch in stem if ch not in strip)
    find = rules.get("find") or ""
    if find:
        repl = rules.get("replace") or ""
        if rules.get("match_case"):
            stem = stem.replace(find, repl)
        else:
            stem = re.sub(re.escape(find), lambda _m: repl, stem, flags=re.IGNORECASE)
    case = rules.get("case") or "none"
    if case == "lower":
        stem = stem.lower()
    elif case == "upper":
        stem = stem.upper()
    elif case == "title":
        stem = stem.title()
    stem = f"{rules.get('prefix') or ''}{stem}{rules.get('suffix') or ''}"
    num = rules.get("number")
    if num:
        n = str(int(num.get("start", 1)) + index).zfill(int(num.get("pad", 3)))
        sep = num.get("sep", "_")
        stem = f"{n}{sep}{stem}" if num.get("position") == "prefix" else f"{stem}{sep}{n}"
    return stem.strip() + ext


def _check_rules(rules):
    if not isinstance(rules, dict):
        raise ValueError("No rename rules were given.")
    if (rules.get("case") or "none") not in CASES:
        raise ValueError("Unknown case option.")
    num = rules.get("number")
    if num:
        try:
            start, pad = int(num.get("start", 1)), int(num.get("pad", 3))
        except (TypeError, ValueError):
            raise ValueError("Numbering needs whole numbers.")
        if not (0 <= start <= 10 ** 9 and 1 <= pad <= 9):
            raise ValueError("Numbering: start from 0 or more, pad 1 to 9 digits.")
        if num.get("position", "suffix") not in ("prefix", "suffix") or _INVALID.search(str(num.get("sep", "_"))):
            raise ValueError("Numbering: choose prefix or suffix and a separator Windows allows.")
    for key in ("prefix", "suffix", "replace"):
        if _INVALID.search(str(rules.get(key) or "")):
            raise ValueError(f'The {key} contains a character Windows does not allow in file names.')


def list_files(folder, include_hidden=False):
    """Plain files directly in ``folder``, sorted by name, with skip notes."""
    files, skipped = [], []
    with os.scandir(folder) as it:
        entries = sorted(it, key=lambda e: e.name.lower())
    for e in entries:
        if _is_link_entry(e):
            continue
        try:
            if not e.is_file(follow_symlinks=False):
                continue
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        if not include_hidden and (_attrs(st) & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM)
                                   or e.name.lower() in ("desktop.ini", "thumbs.db")):
            skipped.append(e.name)
            continue
        files.append(e.name)
    return files, skipped


def plan_rename(folder, rules, include_hidden=False, collisions="skip"):
    folder = str(folder or "").strip().strip('"')
    if not folder or not os.path.isabs(folder) or not os.path.isdir(folder):
        raise ValueError("Choose a folder.")
    why = _protected_folder(folder)
    if why:
        raise ValueError(f"Files here are not renamed: {why}.")
    _check_rules(rules)
    if collisions not in ("skip", "number"):
        raise ValueError("Unknown collision option.")
    names, hidden = list_files(folder, include_hidden)
    if len(names) > MAX_RENAME:
        raise ValueError(f"That folder has more than {MAX_RENAME:,} files. Choose a smaller folder.")
    existing = {n.lower() for n in os.listdir(folder)}
    taken = set()
    rows = []
    for i, old in enumerate(names):
        new = new_name(old, rules, i)
        row = {"old": old, "new": new, "status": "rename", "note": ""}
        problem = name_problem(new)
        if new == old:
            row.update(status="unchanged")
        elif problem:
            row.update(status="skip", note=problem)
        else:
            clash = (new.lower() in existing and new.lower() != old.lower()) or new.lower() in taken
            if clash and collisions == "number":
                stem, ext = os.path.splitext(new)
                k = 2
                while f"{stem} ({k}){ext}".lower() in existing or f"{stem} ({k}){ext}".lower() in taken:
                    k += 1
                row.update(new=f"{stem} ({k}){ext}", note="numbered: the name was taken")
            elif clash:
                row.update(status="skip", note="a file with that name already exists")
        if row["status"] == "rename":
            taken.add(row["new"].lower())
        rows.append(row)
    counts = {s: sum(r["status"] == s for r in rows) for s in ("rename", "unchanged", "skip")}
    return {"folder": os.path.abspath(folder), "rows": rows, "counts": counts, "hidden_skipped": len(hidden)}


_rename_lock = threading.Lock()
_rename_plans = {}


def preview_rename(folder, rules, include_hidden=False, collisions="skip"):
    plan = plan_rename(folder, rules, include_hidden, collisions)
    pid = secrets.token_hex(8)
    with _rename_lock:
        _rename_plans.clear()
        _rename_plans[pid] = {**plan, "at": time.time()}
    return {**plan, "plan_id": pid}


def _undo_path():
    return os.path.join(data_dir(), "rename_undo.json")


def _load_undo():
    try:
        with open(_undo_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _save_undo(batches):
    tmp = _undo_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(batches[-10:], f)
    os.replace(tmp, _undo_path())


def apply_rename(plan_id):
    with _rename_lock:
        plan = _rename_plans.pop(plan_id, None) if plan_id else None
    if not plan or time.time() - plan["at"] > 3600:
        return {"status": "error", "message": "Preview the renames first, then confirm them."}
    folder, done, failed = plan["folder"], [], []
    for row in plan["rows"]:
        if row["status"] != "rename":
            continue
        src, dst = os.path.join(folder, row["old"]), os.path.join(folder, row["new"])
        case_only = row["old"].lower() == row["new"].lower()
        if not os.path.isfile(src) or os.path.islink(src):
            failed.append({"path": row["old"], "error": "no longer there"})
            continue
        if os.path.lexists(dst) and not case_only:
            failed.append({"path": row["old"], "error": f"{row['new']} exists now; not overwritten"})
            continue
        try:
            os.rename(src, dst)            # Windows: raises instead of overwriting
            done.append([row["old"], row["new"]])
        except OSError as e:
            failed.append({"path": row["old"], "error": e.strerror or str(e)})
    if done:
        batches = _load_undo()
        batches.append({"id": secrets.token_hex(6), "folder": folder,
                        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "pairs": done})
        _save_undo(batches)
        log_undo("rename", f"Renamed {len(done)} file(s) in {folder}", {"count": len(done)})
    msg = f"Renamed {len(done)} file(s)." + (f" {len(failed)} not renamed." if failed else "")
    log_activity(f"Batch rename in {folder}: {msg}", "SUCCESS" if done else "WARN")
    entry = activity_log.start("rename", "Batch rename")
    activity_log.add_section(entry, folder, count=len(done), items=[
        {"path": os.path.join(folder, o), "bytes": 0, "action": "renamed", "destination": n} for o, n in done],
        errors=failed, note="Undo is available on the File Tools page.")
    activity_log.finish(entry, "completed" if done or not failed else "failed", msg)
    return {"status": "ok", "message": msg, "renamed": done, "errors": failed}


def undo_info():
    batches = _load_undo()
    if not batches:
        return None
    b = batches[-1]
    return {"id": b["id"], "folder": b["folder"], "at": b["at"], "count": len(b["pairs"])}


def undo_rename(batch_id):
    batches = _load_undo()
    if not batches or batches[-1]["id"] != batch_id:
        return {"status": "error", "message": "That rename can no longer be undone."}
    b = batches.pop()
    restored, failed = 0, []
    for old, new in reversed(b["pairs"]):
        src, dst = os.path.join(b["folder"], new), os.path.join(b["folder"], old)
        case_only = old.lower() == new.lower()
        if not os.path.isfile(src):
            failed.append({"path": new, "error": "no longer there"})
            continue
        if os.path.lexists(dst) and not case_only:
            failed.append({"path": new, "error": f"{old} exists now; not overwritten"})
            continue
        try:
            os.rename(src, dst)
            restored += 1
        except OSError as e:
            failed.append({"path": new, "error": e.strerror or str(e)})
    _save_undo(batches)
    msg = f"Restored {restored} original name(s)." + (f" {len(failed)} could not be restored." if failed else "")
    log_activity(f"Batch rename undone in {b['folder']}: {msg}", "SUCCESS" if restored else "WARN")
    return {"status": "ok", "message": msg, "restored": restored, "errors": failed}


# ═══ (b) Disk usage (report only) ══════════════════════════════
KEEP_DEPTH = 6                 # folders stored for drill-down below the root
TOP_CHILDREN = 200
_usage_lock = threading.Lock()
_usage = {"status": "idle"}


def usage_job():
    with _usage_lock:
        return {k: v for k, v in _usage.items() if k != "nodes"}


def _scan_sizes(root, tick=None):
    """Bottom-up folder sizes. Never follows links. Returns nodes for drill-down."""
    nodes = {}
    stats = {"files": 0, "unreadable": 0}

    def walk(path, depth):
        total, files_here, nfiles, children = 0, 0, 0, []
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            stats["unreadable"] += 1
            return 0, 0
        for e in entries:
            if _is_link_entry(e):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    size, count = walk(e.path, depth + 1)
                    total += size
                    nfiles += count
                    children.append((e.name, size, count))
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    size = 0 if is_cloud_placeholder(st) else st.st_size
                    files_here += size
                    nfiles += 1
                    stats["files"] += 1
                    if tick and stats["files"] % 2000 == 0:
                        tick(stats["files"])
            except OSError:
                stats["unreadable"] += 1
        total += files_here
        if depth <= KEEP_DEPTH:
            children.sort(key=lambda c: c[1], reverse=True)
            nodes[os.path.normcase(path)] = {
                "path": path, "bytes": total, "files": nfiles, "files_here": files_here,
                "children": [{"name": n, "path": os.path.join(path, n), "bytes": s, "files": c}
                             for n, s, c in children[:TOP_CHILDREN]],
                "more_children": max(0, len(children) - TOP_CHILDREN)}
        return total, nfiles

    import sys
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 10000))
    try:
        walk(root, 0)
    finally:
        sys.setrecursionlimit(old)
    return nodes, stats


def start_usage(path, background=True):
    path = str(path or "").strip().strip('"')
    if not path or not os.path.isabs(path) or not os.path.isdir(path):
        return {"status": "error", "message": "Choose a drive or folder."}
    path = os.path.abspath(path)
    with _usage_lock:
        if _usage.get("status") == "running":
            return {"status": "error", "message": "A scan is already running."}
        _usage.clear()
        _usage.update(status="running", root=path, files=0)

    def tick(n):
        with _usage_lock:
            _usage["files"] = n

    def run():
        try:
            nodes, stats = _scan_sizes(path, tick)
            with _usage_lock:
                _usage.update(status="complete", nodes=nodes, files=stats["files"],
                              unreadable=stats["unreadable"])
        except Exception as e:
            with _usage_lock:
                _usage.update(status="failed", message=f"The scan stopped: {e}")
    if background:
        threading.Thread(target=run, daemon=True).start()
    else:
        run()
    return {"status": "ok"}


def usage_node(path=None):
    with _usage_lock:
        if _usage.get("status") != "complete":
            return None
        nodes, root = _usage["nodes"], _usage["root"]
    node = nodes.get(os.path.normcase(os.path.abspath(path or root)))
    if not node:
        return None
    out = dict(node)
    out["bytes_fmt"] = format_bytes(node["bytes"])
    out["files_here_fmt"] = format_bytes(node["files_here"])
    out["children"] = [{**c, "bytes_fmt": format_bytes(c["bytes"]),
                        "deeper": os.path.normcase(c["path"]) in nodes} for c in node["children"]]
    out["root"] = root
    out["parent"] = (os.path.dirname(node["path"]) if os.path.normcase(node["path"]) != os.path.normcase(root)
                     else None)
    return out


# ═══ (c) Empty folders ═════════════════════════════════════════
_empty_lock = threading.Lock()
_empty = {}


def _skip_dir(path, st, profile):
    name = os.path.basename(path).lower()
    if name in _SYSTEM_DIRS or _attrs(st) & FILE_ATTRIBUTE_SYSTEM:
        return True
    norm = os.path.normcase(path)
    if os.path.normcase(os.path.dirname(path)) == profile:     # Desktop, Music, Contacts... keep the profile shape
        return True
    return bool(_protected_folder(path)) or norm == profile


def find_empty(root):
    """Top-most folders under ``root`` that hold nothing at all."""
    profile = os.path.normcase(os.path.expanduser("~"))
    found = []

    def walk(path):
        """True when ``path`` is empty (recursively). Records top-most empties."""
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            return False
        empties, empty = [], True
        for e in entries:
            if _is_link_entry(e):
                empty = False
                continue
            try:
                is_dir = e.is_dir(follow_symlinks=False)
                st = e.stat(follow_symlinks=False) if is_dir else None
            except OSError:
                empty = False
                continue
            if not is_dir or _skip_dir(e.path, st, profile):
                empty = False
                if is_dir and not _protected_folder(e.path):
                    walk_only(e.path)
                continue
            if walk(e.path):
                empties.append(e.path)
            else:
                empty = False
        if not empty:
            found.extend(empties)
        return empty

    def walk_only(path):
        """A skipped folder (e.g. Documents) is never listed, but what is inside it can be."""
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            return
        for e in entries:
            try:
                if _is_link_entry(e) or not e.is_dir(follow_symlinks=False):
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if _skip_dir(e.path, st, profile):
                if not _protected_folder(e.path):
                    walk_only(e.path)
            elif walk(e.path):
                found.append(e.path)

    walk_only(root)                 # the chosen root itself is never offered
    return sorted(set(found), key=str.lower)


def is_empty_tree(path):
    """Re-check right before removal: nothing but empty folders, no links."""
    try:
        with os.scandir(path) as it:
            for e in it:
                if _is_link_entry(e) or not e.is_dir(follow_symlinks=False) or not is_empty_tree(e.path):
                    return False
    except OSError:
        return False
    return True


def scan_empty(root):
    root = str(root or "").strip().strip('"')
    if not root or not os.path.isabs(root) or not os.path.isdir(root):
        return {"status": "error", "message": "Choose a folder."}
    root = os.path.abspath(root)
    why = _protected_folder(root)
    if why:
        return {"status": "error", "message": f"This folder is not scanned: {why}."}
    items = []
    for p in find_empty(root):
        ok, reason = check_deletable(p)
        items.append({"path": p, "removable": ok, "reason": reason, "has_bin": has_recycle_bin(p)})
    with _empty_lock:
        _empty.clear()
        _empty.update(root=root, paths={os.path.normcase(i["path"]) for i in items if i["removable"]})
    return {"status": "ok", "root": root, "items": items}


DRIVE_FIXED = 3


def has_recycle_bin(path):
    """Fixed local drives have a Recycle Bin; network and removable drives do not."""
    if not IS_WINDOWS:
        return True
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if not drive or drive.startswith("\\\\"):
        return False
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == DRIVE_FIXED
    except Exception:
        return False


def _rmdir_tree(path):
    """Remove an empty folder tree bottom-up with os.rmdir, which fails on anything that holds a file."""
    with os.scandir(path) as it:
        subs = [e.path for e in it]
    for s in subs:
        _rmdir_tree(s)
    os.rmdir(path)


def remove_empty(paths, proceed_without_restore_point=False, allow_permanent=False):
    with _empty_lock:
        known = set(_empty.get("paths") or ())
    allowed, blocked = [], []
    for p in paths or []:
        if not isinstance(p, str) or os.path.normcase(os.path.abspath(p)) not in known:
            blocked.append({"path": str(p), "reason": "Blocked — not in the last scan's results"})
        elif not os.path.isdir(p) or not is_empty_tree(p):
            blocked.append({"path": p, "reason": "Blocked — the folder is not empty now"})
        else:
            ok, reason = check_deletable(p)
            (allowed.append(p) if ok else blocked.append({"path": p, "reason": reason}))
    if not allowed:
        return 200, {"status": "ok", "removed": [], "blocked": blocked,
                     "message": "No selected folder could be removed."}
    to_bin = [p for p in allowed if has_recycle_bin(p)]
    no_bin = [p for p in allowed if p not in to_bin]
    if no_bin and not allow_permanent:
        return 409, {"status": "needs_permanent", "paths": no_bin, "blocked": blocked,
                     "message": f"{len(no_bin)} folder(s) are on a drive without a Recycle Bin (network or "
                                "removable). Removing them is permanent. Confirm to remove them permanently, "
                                "or deselect them."}
    ok, payload = guard_batch(allowed, proceed_without_restore_point,
                              description="MTT Optimizer — before empty-folder removal")
    if not ok:
        payload["blocked"] = blocked
        return 409, payload
    result = send_to_recycle_bin(to_bin, total_bytes=0) if to_bin else {
        "recycled": [], "errors": [], "blocked": [], "permanent": False, "message": ""}
    permanent, errors = [], list(result["errors"])
    for p in no_bin:
        try:
            if not is_empty_tree(p):
                raise OSError("the folder is not empty now")
            _rmdir_tree(p)
            permanent.append(p)
            log_activity(f"  permanently removed empty folder: {p}", "INFO")
        except OSError as e:
            errors.append({"path": p, "error": getattr(e, "strerror", None) or str(e)})
    entry = activity_log.start("empty_folders", "Empty-folder removal")
    activity_log.set_restore_point(entry, payload["restore_point"])
    items = ([{"path": p, "bytes": 0, "action": "recycled", "destination": "Recycle Bin"} for p in result["recycled"]]
             + [{"path": p, "bytes": 0, "action": "permanent", "destination": "Permanently deleted"} for p in permanent])
    activity_log.add_section(entry, "Empty folders", count=len(items), items=items,
                             skipped=blocked + result.get("blocked", []), errors=errors, permanent=bool(permanent))
    msg = (f"Removed {len(items)} empty folder(s)"
           + (f": {len(result['recycled'])} to the Recycle Bin" if result["recycled"] else "")
           + (f", {len(permanent)} permanently" if permanent else "") + ".")
    activity_log.finish(entry, "completed", msg)
    if result["recycled"]:
        log_undo("recycle", f"Removed {len(result['recycled'])} empty folder(s)",
                 {"count": len(result["recycled"]), "bytes": 0, "recoverable": True})
    return 200, {"status": "ok", "removed": result["recycled"] + permanent, "recycled": result["recycled"],
                 "permanent": permanent, "errors": errors, "blocked": blocked + result.get("blocked", []),
                 "message": msg, "restore_point": payload["restore_point"], "log_id": entry["id"]}


# ═══ (d) Secure shredder ═══════════════════════════════════════
SHRED_WARNING = "This permanently destroys the file. It cannot be recovered, and it does NOT go to the Recycle Bin."
SHRED_NOTE = ("On SSDs, and where Windows keeps shadow copies (restore points, File History) or the file was "
              "synced or backed up, older copies of the data may still exist elsewhere. Shredding destroys "
              "this file, not those copies.")
MAX_SHRED = 2 * 1024 ** 3
_SYSTEM_FILES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr", "ntuser.dat", "ntuser.dat.log1",
                 "ntuser.dat.log2", "usrclass.dat"}


def shred_check(path):
    """(ok, message or info). Touches nothing."""
    path = str(path or "").strip().strip('"')
    if not path or not os.path.isabs(path):
        return False, "Choose one file."
    if os.path.islink(path) or (IS_WINDOWS and os.path.lexists(path) and _is_junction(path)):
        return False, "That is a link, not a file. Links are never shredded."
    if os.path.isdir(path):
        return False, "That is a folder. Only single files can be shredded."
    if not os.path.isfile(path):
        return False, "That file was not found."
    path = os.path.abspath(path)
    norm = os.path.normcase(path)
    hit = _under(norm, system_roots() + [os.path.normcase(r) for r in excluded_roots()] + _own_roots())
    if hit:
        return False, f"Files in system and program folders ({hit}) are never shredded."
    if os.path.basename(norm) in _SYSTEM_FILES:
        return False, "That is a Windows system file. It is never shredded."
    synced, root = is_cloud_sync_path(path)
    if synced:
        return False, (f"That file is in a cloud-synced folder ({root}). The cloud keeps its own copies, so "
                       "shredding here could not make it unrecoverable. Delete it in the cloud service instead.")
    if is_cloud_placeholder(path):
        return False, "That is an online-only cloud file. It is never shredded."
    size = os.path.getsize(path)
    if size > MAX_SHRED:
        return False, f"Files over {format_bytes(MAX_SHRED)} are not shredded in this version."
    return True, {"path": path, "name": os.path.basename(path), "size": size, "size_fmt": format_bytes(size),
                  "warning": SHRED_WARNING, "note": SHRED_NOTE}


def _is_junction(path):
    try:
        return os.path.isjunction(path)
    except (AttributeError, OSError):
        return False


def shred(path, confirm_name):
    ok, info = shred_check(path)
    if not ok:
        return {"status": "error", "message": info}
    if confirm_name != info["name"]:
        return {"status": "error", "message": "Type the file's exact name to confirm."}
    path, size = info["path"], info["size"]
    try:
        os.chmod(path, 0o600)                           # clear read-only; the user chose this file
        with open(path, "r+b", buffering=0) as f:
            left = size
            while left > 0:
                n = min(left, 1024 * 1024)
                f.write(os.urandom(n))
                left -= n
            f.flush()
            os.fsync(f.fileno())
        hidden = os.path.join(os.path.dirname(path), secrets.token_hex(8))
        os.rename(path, hidden)                         # the old name does not survive in the folder
        os.remove(hidden)
    except OSError as e:
        msg = f"The file could not be shredded: {e.strerror or e}."
        log_activity(f"Shred FAILED: {path} — {msg}", "ERROR")
        return {"status": "error", "message": msg}
    msg = f"{info['name']} ({info['size_fmt']}) was overwritten and permanently deleted."
    log_activity(f"Shredded (overwritten + permanently deleted): {path}", "WARN")
    entry = activity_log.start("shred", "Secure file shred")
    activity_log.add_section(entry, "Shredded file", count=1, bytes_freed=size, permanent=True, items=[
        {"path": path, "bytes": size, "action": "shredded", "destination": "Overwritten and permanently deleted"}])
    activity_log.finish(entry, "completed", msg)
    return {"status": "ok", "message": msg}
