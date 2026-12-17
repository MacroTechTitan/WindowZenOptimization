"""Deep Clean apply phase.

The restore-point gate covers the whole run: guard_batch is called once
before any target is touched, and the run is refused unless it succeeds or
the user explicitly confirmed proceeding without one.

File-removing targets (modes "contents", "files", "patterns", "tree") are
gated by core.safety:
  * every item passes check_deletable (Windows core / Program Files /
    Package Cache / cloud-sync roots are refused),
  * removal goes through send_to_recycle_bin, which uses SHFileOperationW
    with FOF_ALLOWUNDO so the delete is undoable, and refuses the batch
    outright rather than silently permanent-deleting when it would overflow
    the bin — unless the caller passed allow_permanent, which the UI has to
    surface to the user per action,
  * before/after paths and bytes are written to the activity log.

Three modes do NOT delete files and so are not gated that way:
  * "recycle_bin" runs Clear-RecycleBin. Emptying the bin is permanent by
    definition — there is nowhere further to recycle to. It only ever runs
    when the user ticks that specific target.
  * "dism" shells out to DISM /StartComponentCleanup. It is a subprocess
    that manages the component store itself; this module deletes nothing
    for it and cannot make it undoable.
  * "command" runs a declared subprocess — ipconfig /flushdns, wsreset.exe.
    The tool owns whatever it clears; this module removes nothing itself.
  * "cleanmgr" drives Windows' own Disk Cleanup handler for the target
    (e.g. "Update Cleanup"): StateFlags<N>=2 is set on that handler ONLY,
    ``cleanmgr /sagerun:<N>`` runs elevated, and the flag is removed again.
    Stale flags from an interrupted earlier run are cleared from every
    handler first, so a sagerun can never clean more than was selected.
    Bytes are the free-space change on the system drive.

Two kinds of target delete permanently, and which deleter a target uses is a property
of the TARGET, not of the caller:
  * "system_permanent" (font_cache, memory_dumps) uses permanent_delete(),
    guarded by deepclean_system_roots() — an allowlist computed from the
    system_permanent rows of DEEPCLEAN_TARGETS in the scanner module, not
    from any caller-supplied dict. Anything outside it raises
    PermanentDeleteRefused. These are system files the Recycle Bin cannot
    meaningfully hold: a 16 GB MEMORY.DMP moved to C:\\$Recycle.Bin frees
    nothing, and the font cache is regenerated on the next boot.

  * "regenerable": True (v1.4 — user_temp, windows_temp, browser_caches,
    directx_shader_cache, delivery_optimization, temporary_internet_files)
    marks a cache that apps and Windows recreate on demand. These also go
    through permanent_delete behind the same allowlist (their roots are
    added to it), so the space is freed immediately instead of sitting in
    the Recycle Bin. permanent_delete removes directories file by file and
    reports only what really left the disk; files in use are skipped and
    counted.

Everything else — including every target that touches user-profile files,
such as jump_lists — keeps the send_to_recycle_bin route. Sprint 3's rule
(RECYCLE BIN, NOT PERMANENT) governs anything a user could plausibly want
back. Both paths still run behind guard_batch and per-item check_deletable.

"report_dirs" (leftover_programs) is report-only and is refused by the
apply phase outright, whatever the client sends.

The apply phase only ever runs for targets the user explicitly selected in
the UI after seeing the report.
"""
import os
import glob
import shutil
import subprocess
import threading
from datetime import datetime

from core import activity_log
from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import log_activity, log_undo, format_bytes
from core.safety import send_to_recycle_bin, guard_batch, check_deletable
from core.linksafe import is_link, walk_no_links, glob_no_links, tree_size
from scanners.deepclean import (
    DEEPCLEAN_TARGETS, recycle_bin_size, VOLUME_CACHES_KEY, SAGERUN_ID,
    cleanmgr_handler_present,
)

try:
    import winreg
except ImportError:      # non-Windows dev box
    winreg = None

_lock = threading.Lock()


# ─── Permanent-delete allowlist for system_permanent targets ───
class PermanentDeleteRefused(ValueError):
    """Raised when the permanent deleter is handed a path it does not own.
    Always a caller bug — never swallow it silently upstream."""


def is_permanent_target(target):
    """A target is permanently deleted when it is a system-only target or a
    declared REGENERABLE cache (temp files, browser/shader/internet caches,
    Delivery Optimization). Everything else is recycled."""
    return target.get("mode") == "system_permanent" or bool(target.get("regenerable"))


def deepclean_system_roots():
    """Every root a ``system_permanent`` target may delete inside.

    Computed from the ``system_permanent`` rows of DEEPCLEAN_TARGETS in the
    scanner module — NOT from a caller-supplied dict — which is what makes
    this a guard rather than a restatement of the caller's intent.
    """
    roots = []
    for key, target in DEEPCLEAN_TARGETS.items():
        if not is_permanent_target(target):
            continue
        try:
            paths = target["paths_fn"]()
        except Exception:
            continue
        for p in paths:
            if not p:
                continue
            try:
                roots.append(os.path.normcase(os.path.abspath(p)))
            except (OSError, ValueError):
                pass
    return roots


def is_deepclean_system_path(path, allowlist=None):
    if allowlist is None:
        allowlist = deepclean_system_roots()
    if not path:
        return False
    try:
        target = os.path.normcase(os.path.abspath(path))
    except (OSError, ValueError):
        return False
    drive, tail = os.path.splitdrive(target)
    if tail in ("", os.sep, "/"):
        return False
    for root in allowlist:
        if target == root or target.startswith(root + os.sep):
            return True
    return False


def _is_in_use(err):
    """True for a sharing/lock violation (a running program holds the file)."""
    return getattr(err, "winerror", None) in (32, 33)


def _skip(stats, path, err):
    if stats is None:
        return
    if _is_in_use(err):
        stats["in_use"] = stats.get("in_use", 0) + 1
    else:
        stats["denied"] = stats.get("denied", 0) + 1
        if len(stats.setdefault("errors", [])) < 25:
            stats["errors"].append({"path": path, "error": str(err)})


def permanent_delete(path, allowlist=None, stats=None):
    """The ONLY permanent deleter in this module.

    Refuses anything outside the permanent-delete allowlist. Returns
    (deleted, bytes_freed) where bytes_freed is what REALLY left the disk:
    a directory is removed file by file, and a file another program holds
    open is skipped (counted in ``stats["in_use"]``), never counted as freed.
    ``stats`` (optional dict) also receives ``files`` (files removed),
    ``denied`` and a capped ``errors`` list.

    A single file that cannot be removed raises OSError as before, so
    callers that handle per-file failures keep working. Raises
    PermanentDeleteRefused for a disallowed path — a caller bug, so it is
    deliberately not folded into the OSError path.

    User files never reach this function: they go to
    core.safety.send_to_recycle_bin, which is recoverable.
    """
    if not is_deepclean_system_path(path, allowlist):
        raise PermanentDeleteRefused(
            f"Refusing to permanently delete {path!r} — it is not inside any "
            f"declared Deep Clean permanent-delete root. User files must go "
            f"through core.safety.send_to_recycle_bin instead.")
    if is_link(path):
        # A symlink or junction: remove the link itself, never what it points
        # at. os.rmdir removes a folder link without entering it.
        try:
            if os.path.isdir(path):
                os.rmdir(path)
            else:
                os.remove(path)
        except OSError as e:
            if stats is not None and _is_in_use(e):
                stats["in_use"] = stats.get("in_use", 0) + 1
            raise
        return True, 0
    if os.path.isfile(path):
        fsize = os.path.getsize(path)
        try:
            os.remove(path)
        except OSError as e:
            if stats is not None and _is_in_use(e):
                stats["in_use"] = stats.get("in_use", 0) + 1
            raise
        if stats is not None:
            stats["files"] = stats.get("files", 0) + 1
        return True, fsize
    if os.path.isdir(path):
        freed = files = 0
        # Never enters a symlink or junction: os.walk does enter junctions
        # and would delete whatever one points at. Links found inside are
        # left in place, so their folder simply stays.
        for dirpath, dirnames, filenames in walk_no_links(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    fsize = os.path.getsize(fp)
                    os.remove(fp)
                    freed += fsize
                    files += 1
                except OSError as e:
                    _skip(stats, fp, e)
            for d in dirnames:
                dp = os.path.join(dirpath, d)
                try:
                    if not is_link(dp):
                        os.rmdir(dp)
                except OSError:
                    pass        # not empty: something inside was skipped
        try:
            os.rmdir(path)
        except OSError:
            pass
        if stats is not None:
            stats["files"] = stats.get("files", 0) + files
        return True, freed
    return False, 0


deepclean_state = {
    "status": "idle",          # idle | running | complete | blocked
    "current": "",
    "progress": 0,
    "results": [],
    "bytes_freed": 0,
    "started_at": None,
    "completed_at": None,
    "restore_point": None,
    "message": "",
}


def _service(action, name):
    """net stop/start a Windows service. Returns (ok, output)."""
    if not IS_WINDOWS:
        return True, f"[preview] would {action} {name}"
    try:
        proc = subprocess.run(["net", action, name], capture_output=True, text=True,
                              timeout=120, creationflags=_WIN_NO_WINDOW)
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        return proc.returncode == 0, out
    except Exception as e:
        return False, str(e)


def _collect_paths(key, target):
    """Concrete filesystem entries this target would remove."""
    mode = target.get("mode", "contents")
    try:
        roots = target["paths_fn"]()
    except Exception:
        roots = []

    if mode == "files":
        return [p for p in roots if os.path.isfile(p)]

    if mode == "patterns":
        out = []
        for base in roots:
            if not os.path.isdir(base):
                continue
            for pattern in target.get("file_patterns", []):
                out.extend(glob_no_links(base, pattern))
        return out

    if mode == "tree":
        return [p for p in roots if os.path.exists(p)]

    if mode == "system_permanent":
        # Expand a declared directory into its children so the directory
        # itself survives — Windows expects FontCache and LiveKernelReports
        # to exist, just to be empty. Declared files are taken as they are.
        out = []
        for p in roots:
            if os.path.isfile(p):
                out.append(p)
            elif os.path.isdir(p):
                try:
                    out.extend(os.path.join(p, name) for name in os.listdir(p))
                except (OSError, PermissionError):
                    pass
        return out

    # "contents" — remove what is inside the directory, keep the directory.
    out = []
    for base in roots:
        if not os.path.isdir(base):
            continue
        try:
            out.extend(os.path.join(base, name) for name in os.listdir(base))
        except (OSError, PermissionError):
            pass
    return out


def _bytes_of(paths):
    total = 0
    for p in paths:
        try:
            if os.path.isfile(p):
                total += os.path.getsize(p)
            elif os.path.isdir(p) and not is_link(p):
                total += tree_size(p)[1]
        except (OSError, PermissionError):
            pass
    return total


def _empty_recycle_bin():
    """Explicit, user-selected, and permanent by definition."""
    count, size = recycle_bin_size()
    if not IS_WINDOWS:
        return {"bytes": 0, "count": 0, "note": "Preview mode — Recycle Bin not emptied."}
    log_activity(f"Emptying Recycle Bin — {count} item(s), {format_bytes(size)} "
                 f"(permanent, user-selected)", "WARN")
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                               "Clear-RecycleBin -Force -ErrorAction Stop"],
                              capture_output=True, text=True, timeout=300,
                              creationflags=_WIN_NO_WINDOW)
        # Report what actually left the bin, measured, not what was in it.
        after_count, after_size = recycle_bin_size()
        freed, removed = max(0, size - after_size), max(0, count - after_count)
        note = ("Recycle Bin emptied." if not after_count else
                f"Recycle Bin partly emptied — {after_count} item(s) remain"
                + (f" ({(proc.stderr or '').strip()[:200]})" if proc.returncode else "") + ".")
        log_activity(f"Recycle Bin: {removed} item(s), {format_bytes(freed)} removed", "SUCCESS")
        return {"bytes": freed, "count": removed, "note": note}
    except Exception as e:
        log_activity(f"Could not empty Recycle Bin: {e}", "ERROR")
        return {"bytes": 0, "count": 0, "note": f"Failed: {e}"}


def _run_dism_cleanup():
    """DISM StartComponentCleanup — a subprocess, not a file delete."""
    entry = {"bytes": 0, "count": 0, "note": "", "output": ""}
    if not IS_WINDOWS:
        entry["note"] = "Preview mode — DISM not run."
        return entry
    log_activity("Running DISM /Online /Cleanup-Image /StartComponentCleanup "
                 "(this can take 10-30 minutes)", "TASK")
    try:
        proc = subprocess.run(
            ["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"],
            capture_output=True, text=True, timeout=3600,
            creationflags=_WIN_NO_WINDOW)
        entry["output"] = ((proc.stdout or "") + (proc.stderr or ""))[-4000:]
        if proc.returncode == 0:
            entry["note"] = "DISM component cleanup completed."
            log_activity("DISM component store cleanup completed", "SUCCESS")
        else:
            entry["note"] = f"DISM exited with code {proc.returncode}. Administrator required."
            log_activity(f"DISM cleanup exit code {proc.returncode}", "WARN")
    except subprocess.TimeoutExpired:
        entry["note"] = "DISM timed out after 60 minutes."
        log_activity("DISM cleanup timed out", "ERROR")
    except Exception as e:
        entry["note"] = f"DISM failed: {e}"
        log_activity(f"DISM cleanup failed: {e}", "ERROR")
    return entry


def _run_command(target):
    """A target whose work is a subprocess, not a file delete."""
    cmd = target.get("command", [])
    entry = {"bytes": 0, "count": 0, "note": "", "output": ""}
    if not cmd:
        entry["note"] = "No command defined."
        return entry
    if not IS_WINDOWS:
        entry["note"] = f"Preview mode — '{' '.join(cmd)}' not run."
        return entry
    log_activity(f"Deep Clean: running {' '.join(cmd)}", "TASK")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300,
                              creationflags=_WIN_NO_WINDOW)
        entry["output"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
        if proc.returncode == 0:
            entry["note"] = f"{' '.join(cmd)} completed."
            log_activity(f"Deep Clean: {' '.join(cmd)} completed", "SUCCESS")
        else:
            entry["note"] = (f"{' '.join(cmd)} exited with code {proc.returncode}. "
                             f"Administrator may be required.")
            log_activity(f"Deep Clean: {' '.join(cmd)} exit code {proc.returncode}", "WARN")
    except subprocess.TimeoutExpired:
        entry["note"] = f"{' '.join(cmd)} timed out."
        log_activity(f"Deep Clean: {' '.join(cmd)} timed out", "ERROR")
    except Exception as e:
        entry["note"] = f"{' '.join(cmd)} failed: {e}"
        log_activity(f"Deep Clean: {' '.join(cmd)} failed: {e}", "ERROR")
    return entry


# ─── Windows Disk Cleanup handlers ─────────────────────────────
def _stateflags_name():
    return f"StateFlags{SAGERUN_ID:04d}"


def _clear_stateflags():
    """Remove our StateFlags value from EVERY handler. Returns count removed.

    Run before and after each sagerun: if an earlier run died between
    setting and clearing, a leftover flag would make the next sagerun clean
    a category the user never selected.
    """
    if winreg is None:
        return 0
    removed = 0
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES_KEY) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                name = winreg.EnumKey(root, i)
                try:
                    with winreg.OpenKey(root, name, 0,
                                        winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as sub:
                        winreg.DeleteValue(sub, _stateflags_name())
                        removed += 1
                except OSError:
                    continue
    except OSError:
        pass
    return removed


def _set_stateflag(handler):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES_KEY + "\\" + handler,
                        0, winreg.KEY_SET_VALUE) as sub:
        winreg.SetValueEx(sub, _stateflags_name(), 0, winreg.REG_DWORD, 2)


def _system_free_bytes():
    try:
        return shutil.disk_usage(os.environ.get("SystemDrive", "C:") + os.sep).free
    except OSError:
        return 0


def _run_cleanmgr(target):
    """Run Windows' Disk Cleanup for exactly this target's handler(s)."""
    entry = {"bytes": 0, "count": 0, "note": "", "output": ""}
    handlers = [h for h in target.get("handlers", []) if cleanmgr_handler_present(h)]
    if not IS_WINDOWS or winreg is None:
        entry["note"] = "Preview mode — Disk Cleanup not run."
        return entry
    if not handlers:
        entry["note"] = "This Windows build has no matching Disk Cleanup handler."
        return entry

    _clear_stateflags()
    try:
        for h in handlers:
            _set_stateflag(h)
    except PermissionError:
        _clear_stateflags()
        entry["note"] = "Administrator required to run Windows Disk Cleanup handlers."
        log_activity(f"Deep Clean: {target['label']} — needs Administrator", "WARN")
        return entry
    except OSError as e:
        _clear_stateflags()
        entry["note"] = f"Could not prepare Disk Cleanup: {e}"
        return entry

    before = _system_free_bytes()
    log_activity(f"Deep Clean: running cleanmgr /sagerun:{SAGERUN_ID} for "
                 f"{', '.join(handlers)}", "TASK")
    try:
        proc = subprocess.run(["cleanmgr.exe", f"/sagerun:{SAGERUN_ID}"],
                              capture_output=True, text=True, timeout=3600,
                              creationflags=_WIN_NO_WINDOW)
        entry["output"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
        after = _system_free_bytes()
        entry["bytes"] = max(0, after - before) if before and after else 0
        entry["note"] = (f"Windows Disk Cleanup ({', '.join(handlers)}) completed. "
                         f"Freed space is the system-drive change during the run, so "
                         f"other disk activity can skew it slightly.")
        log_activity(f"Deep Clean: {target['label']} — about "
                     f"{format_bytes(entry['bytes'])} freed by Disk Cleanup", "SUCCESS")
    except subprocess.TimeoutExpired:
        entry["note"] = "Disk Cleanup timed out after 60 minutes."
        log_activity("Deep Clean: cleanmgr timed out", "ERROR")
    except Exception as e:
        entry["note"] = f"Disk Cleanup failed: {e}"
        log_activity(f"Deep Clean: cleanmgr failed: {e}", "ERROR")
    finally:
        _clear_stateflags()
    return entry


def _apply_system_permanent(key, target, entry, log_items=None):
    """Allowlist-guarded permanent delete for system-only targets.

    These are files the Recycle Bin cannot meaningfully hold: a 16 GB
    MEMORY.DMP moved to C:\\$Recycle.Bin frees nothing at all, and the font
    cache is regenerated by Windows on the next boot. Everything a user
    could plausibly want back still goes through send_to_recycle_bin.
    """
    allowlist = deepclean_system_roots()
    paths = _collect_paths(key, target)

    safe_paths = []
    for p in paths:
        allowed, reason = check_deletable(p)
        if not allowed:
            entry["blocked"].append({"path": p, "reason": reason})
            continue
        if not is_deepclean_system_path(p, allowlist):
            entry["blocked"].append({
                "path": p, "reason": "outside the Deep Clean system-target allowlist"})
            continue
        safe_paths.append(p)

    planned = _bytes_of(safe_paths)
    log_activity(f"Deep Clean: {target['label']} — {len(safe_paths)} item(s), "
                 f"{format_bytes(planned)} before (permanent, system target)", "WARN")

    freed = 0
    stats = {}
    for p in safe_paths:
        try:
            deleted, fsize = permanent_delete(p, allowlist, stats=stats)
            if deleted and fsize and log_items is not None:
                log_items.append({"path": p, "bytes": fsize, "action": "permanent"})
            freed += fsize if deleted else 0
        except PermanentDeleteRefused as e:
            # A caller bug, not a per-file error — surface it loudly.
            entry["blocked"].append({"path": p, "reason": str(e)})
            log_activity(f"Deep Clean: {e}", "ERROR")
        except (OSError, PermissionError) as e:
            if not _is_in_use(e):
                entry["errors"].append({"path": p, "error": str(e)})

    count = int(stats.get("files", 0))
    entry["bytes"] = freed
    entry["count"] = count
    entry["planned_bytes"] = planned
    entry["in_use"] = int(stats.get("in_use", 0))
    entry["denied"] = int(stats.get("denied", 0))
    entry["errors"].extend(stats.get("errors", []))
    entry["permanent"] = True
    entry["destination"] = "permanent"
    note = ("Deleted permanently — these regenerate automatically, so the space is "
            "freed right away." if target.get("regenerable") else
            "Deleted permanently — the Recycle Bin cannot usefully hold "
            "these and Windows regenerates them.")
    skipped = entry["in_use"] + entry["denied"]
    if skipped:
        note += (f" {skipped:,} file(s) skipped — in use by a running program or "
                 f"access denied. Close the program and clean again to remove them.")
    entry["note"] = note
    log_activity(f"Deep Clean: {target['label']} — {format_bytes(freed)} reclaimed "
                 f"permanently from {count} item(s)", "SUCCESS")
    return entry


def apply_deepclean(keys, proceed_without_restore_point=False, allow_permanent=False,
                    restore_point=None):
    """Run the apply phase for the explicitly selected target keys.

    ``restore_point`` is for a caller (One-Click Optimize) that already ran
    the restore-point gate for the whole batch it belongs to: its outcome is
    recorded and the gate is not run a second time. Returns the final
    deepclean_state dict.
    """
    with _lock:
        if deepclean_state["status"] == "running":
            return dict(deepclean_state)
        deepclean_state.update({
            "status": "running", "current": "", "progress": 0, "results": [],
            "bytes_freed": 0, "message": "",
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "completed_at": None, "restore_point": None, "summary": None, "log_id": "",
        })

    selected = [k for k in (keys or []) if k in DEEPCLEAN_TARGETS]
    # Report-only targets can never be applied, whatever the client sends.
    refused = [k for k in selected if DEEPCLEAN_TARGETS[k].get("report_only")]
    for k in refused:
        log_activity(f"Deep Clean: '{k}' is report-only and was not cleaned", "INFO")
    selected = [k for k in selected if not DEEPCLEAN_TARGETS[k].get("report_only")]

    if not selected:
        with _lock:
            deepclean_state.update({
                "status": "complete", "message": "No cleanable targets were selected.",
                "completed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        return dict(deepclean_state)

    log_activity(f"Deep Clean apply requested for: {', '.join(selected)}", "TASK")

    # Activity log for this run. It only observes: every deletion decision
    # below is unchanged, and a logging failure cannot stop a cleanup.
    op = activity_log.start("deep_clean")
    for k in refused:
        activity_log.add_section(op, DEEPCLEAN_TARGETS[k]["label"], key=k,
                                 note="Report-only target — not cleaned.")

    # ── Restore point gate (once, before the whole batch) ──────
    if restore_point is not None:
        ok, payload = True, {"restore_point": restore_point}
    else:
        ok, payload = guard_batch(
            selected, proceed_without_restore_point,
            description="MTT Optimizer — before Deep Clean")
    activity_log.set_restore_point(op, payload.get("restore_point") or {})
    if not ok:
        activity_log.finish(op, status="blocked", message=payload["message"])
        with _lock:
            deepclean_state.update({
                "status": "blocked",
                "message": payload["message"],
                "restore_point": payload["restore_point"],
                "completed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        log_activity("Deep Clean BLOCKED — no restore point and no explicit "
                     "confirmation to proceed without one", "WARN")
        return dict(deepclean_state)

    with _lock:
        deepclean_state["restore_point"] = payload["restore_point"]

    results = []
    total_freed = 0
    stopped_services = []

    for i, key in enumerate(selected):
        target = DEEPCLEAN_TARGETS[key]
        with _lock:
            deepclean_state["current"] = target["label"]
            deepclean_state["progress"] = int(i / len(selected) * 100)

        entry = {"key": key, "label": target["label"], "bytes": 0, "count": 0,
                 "blocked": [], "errors": [], "note": ""}
        mode = target.get("mode", "contents")

        if mode == "recycle_bin":
            r = _empty_recycle_bin()
            entry.update(bytes=r["bytes"], count=r["count"], note=r["note"], permanent=True)
            results.append(entry)
            total_freed += r["bytes"]
            # Emptying the bin is permanent by definition and reports no
            # per-item paths — only the count and size it held.
            activity_log.add_section(op, target["label"], key=key,
                                     count=r["count"], bytes_freed=r["bytes"],
                                     permanent=True, note=r["note"])
            continue

        if mode == "dism":
            r = _run_dism_cleanup()
            entry.update(note=r["note"], output=r.get("output", ""))
            results.append(entry)
            activity_log.add_section(op, target["label"], key=key, note=r["note"])
            continue

        if mode == "command":
            r = _run_command(target)
            entry.update(bytes=r["bytes"], count=r["count"], note=r["note"],
                         output=r.get("output", ""))
            results.append(entry)
            total_freed += r["bytes"]
            activity_log.add_section(op, target["label"], key=key,
                                     count=r["count"], bytes_freed=r["bytes"],
                                     note=r["note"])
            continue

        if mode == "cleanmgr":
            r = _run_cleanmgr(target)
            entry.update(bytes=r["bytes"], count=r["count"], note=r["note"],
                         output=r.get("output", ""), permanent=True)
            results.append(entry)
            total_freed += r["bytes"]
            activity_log.add_section(op, target["label"], key=key,
                                     count=r["count"], bytes_freed=r["bytes"],
                                     permanent=True, note=r["note"])
            if r["bytes"]:
                log_undo("permanent", f"Deep Clean: {target['label']}",
                         {"target": key, "bytes": r["bytes"], "recoverable": False})
            continue

        # Stop dependent services first (Windows Update cache, font cache).
        services = target.get("services", [])
        for svc in services:
            ok_stop, out = _service("stop", svc)
            log_activity(f"Deep Clean: stopping {svc} — "
                         f"{'ok' if ok_stop else 'failed'}", "INFO" if ok_stop else "WARN")
            if ok_stop:
                stopped_services.append(svc)

        # Which deleter a target uses is a property of the TARGET, not of the
        # caller: system-only caches are permanently deleted behind an
        # allowlist, everything a user could want back is recycled.
        if is_permanent_target(target):
            permanent_items = []
            _apply_system_permanent(key, target, entry, permanent_items)
            activity_log.add_section(
                op, target["label"], key=key, count=entry["count"],
                bytes_freed=entry["bytes"], items=permanent_items,
                skipped=entry["blocked"], errors=entry["errors"],
                permanent=True, note=entry["note"])
            if entry["count"]:
                log_undo("permanent", f"Deep Clean: {target['label']}",
                         {"target": key, "count": entry["count"],
                          "bytes": entry["bytes"], "recoverable": False})
            total_freed += entry["bytes"]
            results.append(entry)
            for svc in services:
                ok_start, _ = _service("start", svc)
                log_activity(f"Deep Clean: restarting {svc} — "
                             f"{'ok' if ok_start else 'failed'}",
                             "INFO" if ok_start else "WARN")
                if svc in stopped_services:
                    stopped_services.remove(svc)
            continue

        paths = _collect_paths(key, target)
        # Belt-and-braces: re-check every single path at apply time.
        safe_paths = []
        for p in paths:
            allowed, reason = check_deletable(p)
            if allowed:
                safe_paths.append(p)
            else:
                entry["blocked"].append({"path": p, "reason": reason})

        # Sized per path rather than in one call: the totals are identical
        # (_bytes_of sums over the same paths), and the per-path figures are
        # what the activity log records for each removed item. They must be
        # read here, before the delete.
        planned_sizes = {p: _bytes_of([p]) for p in safe_paths}
        planned_bytes = sum(planned_sizes.values())
        log_activity(f"Deep Clean: {target['label']} — {len(safe_paths)} item(s), "
                     f"{format_bytes(planned_bytes)} before", "INFO")

        r = send_to_recycle_bin(safe_paths, allow_permanent=allow_permanent,
                                total_bytes=planned_bytes, sizes=planned_sizes)
        # Bytes and count come from what actually left the disk, not the plan.
        entry["bytes"] = r["bytes"]
        entry["count"] = len(r["recycled"])
        entry["planned_bytes"] = planned_bytes
        entry["in_use"] = r.get("in_use", 0)
        entry["blocked"].extend(r["blocked"])
        entry["errors"] = r["errors"]
        entry["permanent"] = r["permanent"]
        if r["message"]:
            entry["note"] = r["message"]
        elif entry["in_use"]:
            entry["note"] = (f"{entry['in_use']} item(s) skipped — in use by a running "
                             f"program. Close it and clean again to remove them.")

        activity_log.add_section(
            op, target["label"], key=key, count=entry["count"],
            bytes_freed=entry["bytes"],
            items=activity_log.make_items(
                r["recycled"], planned_sizes,
                "permanent" if r["permanent"] else "recycled"),
            skipped=entry["blocked"], errors=entry["errors"],
            permanent=r["permanent"], note=entry["note"])

        remaining = _bytes_of([p for p in safe_paths if os.path.exists(p)])
        log_activity(f"Deep Clean: {target['label']} — after: {format_bytes(remaining)} "
                     f"remaining, {format_bytes(entry['bytes'])} reclaimed", "SUCCESS")
        if entry["count"]:
            log_undo("recycle", f"Deep Clean: {target['label']}",
                     {"target": key, "count": entry["count"], "bytes": entry["bytes"],
                      "recoverable": not r["permanent"]})

        total_freed += entry["bytes"]
        results.append(entry)

        # Restart anything we stopped for this target.
        for svc in services:
            ok_start, out = _service("start", svc)
            log_activity(f"Deep Clean: restarting {svc} — "
                         f"{'ok' if ok_start else 'failed'}", "INFO" if ok_start else "WARN")
            if svc in stopped_services:
                stopped_services.remove(svc)

    # Safety net: never leave a service we stopped in a stopped state.
    for svc in list(stopped_services):
        _service("start", svc)
        log_activity(f"Deep Clean: restarted {svc} during cleanup", "INFO")

    summary = summarize_results(results)
    with _lock:
        deepclean_state.update({
            "status": "complete", "current": "", "progress": 100,
            "results": results, "bytes_freed": total_freed,
            "completed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "message": summary["message"], "summary": summary,
            "log_id": (op or {}).get("id", ""),
        })
    activity_log.finish(op, message=summary["message"])
    log_activity(f"Deep Clean complete — {summary['message']}", "SUCCESS")
    return dict(deepclean_state)


def summarize_results(results):
    """Honest totals for the result panel, from what each target REALLY did.

    Recycled bytes are reported separately: moving a file to the Recycle Bin
    does not free disk space until the bin is emptied, so it is never called
    "freed".
    """
    for e in results:
        if "destination" not in e:
            e["destination"] = ("permanent" if e.get("permanent") else
                                "recycle_bin" if e.get("count") else "none")
    count = sum(int(e.get("count") or 0) for e in results)
    recycled = sum(int(e.get("bytes") or 0) for e in results if e["destination"] == "recycle_bin")
    permanent = sum(int(e.get("bytes") or 0) for e in results if e["destination"] == "permanent")
    in_use = sum(int(e.get("in_use") or 0) for e in results)
    errors = sum(len(e.get("errors") or []) for e in results)
    parts = []
    if permanent:
        parts.append(f"{format_bytes(permanent)} freed (permanently deleted)")
    if recycled:
        parts.append(f"{format_bytes(recycled)} moved to the Recycle Bin — the space is "
                     f"released when you empty the Recycle Bin")
    if count or parts:
        message = f"Removed {count:,} item(s): " + "; ".join(parts or ["0 B"]) + "."
    elif in_use or errors:
        message = (f"Nothing could be removed — {in_use or errors} item(s) are in use or "
                   f"access was denied. Close the programs using them and try again.")
    else:
        message = "Nothing to clean — the selected areas are already tidy."
    if count and in_use:
        message += f" {in_use} item(s) were skipped because they are in use."
    return {"count": count, "bytes_recycled": recycled, "bytes_permanent": permanent,
            "bytes_total": recycled + permanent, "in_use": in_use, "errors": errors,
            "message": message}
