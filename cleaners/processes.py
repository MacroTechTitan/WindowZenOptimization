"""Process actions for the AI Workstation: terminate (#2).

Every action here:
  * takes identity TOKENS ("pid:create_time"), never bare PIDs, and refuses a
    token whose PID now belongs to another program (core.processes);
  * only accepts tokens the server itself listed in its most recent report,
    so a hand-crafted request cannot reach an arbitrary process;
  * re-checks core.processes.protection_reason at action time (system
    processes, this app, session-0 services, other users' processes);
  * requires confirm=True, and records what it did in core.activity_log, the
    undo log, and the activity feed.

Nothing is ever selected automatically.
"""
import time

import psutil

from core import activity_log
from core.state import IS_WINDOWS
from core.util import log_activity, log_undo, format_bytes
from core.processes import (resolve_token, protection_reason, own_pids,
                            current_user, describe, ai_label, fmt_uptime)

TERMINATE_GRACE_S = 5.0
STALE_IDLE_MIN_UPTIME_S = 30 * 60


# Exit codes of the elevated kill script (also used by the tests).
ELEVATED_GONE, ELEVATED_STALE = 3, 2


def elevated_kill_script(pid, create_time):
    """PowerShell run elevated AFTER the UAC prompt is approved.

    The prompt can stay open for minutes; if the selected process exits in
    that time and Windows hands its PID to another program, a bare
    ``taskkill /PID n`` would kill that other program. So the elevated side
    re-checks the start time against the user's token and stops the process
    only on an exact match. Anything it cannot read fails closed (no kill).
    """
    pid, ct = int(pid), float(create_time)
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"try {{ $p = Get-Process -Id {pid} }} catch {{ exit {ELEVATED_GONE} }}\n"
        "$st = ([DateTimeOffset]$p.StartTime).ToUnixTimeMilliseconds() / 1000.0\n"
        f"if ([Math]::Abs($st - {ct:.6f}) -gt 0.01) {{ exit {ELEVATED_STALE} }}\n"
        f"Stop-Process -Id {pid} -Force\n"
        "exit 0\n"
    )


def _powershell_args(script):
    import base64
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return f"-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand {enc}"


def _elevated_taskkill(pid, create_time):
    """Same elevation path as the app uninstaller: ShellExecuteW 'runas',
    which shows the UAC prompt. The elevated command re-verifies the process
    start time before stopping it (see elevated_kill_script).
    Returns (launched, message)."""
    if not IS_WINDOWS:
        return False, "Elevation is Windows-only."
    import ctypes
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "powershell.exe",
            _powershell_args(elevated_kill_script(pid, create_time)), None, 0)
    except Exception as e:
        return False, f"Could not request elevation: {e}"
    if isinstance(ret, int) and ret <= 32:
        return False, ("The UAC prompt was declined." if ret == 5
                       else f"Elevation failed (ShellExecute code {ret}).")
    return True, ("Elevated stop launched — approve the UAC prompt. It only stops the "
                  "process if it is still the same one you selected.")


def _wait_gone(proc, timeout):
    try:
        proc.wait(timeout=timeout)
        return True
    except psutil.TimeoutExpired:
        return False
    except psutil.NoSuchProcess:
        return True


def terminate(tokens, allowed_tokens, confirm=False, elevate=False,
              elevator=_elevated_taskkill, label="VRAM reclaimer"):
    """Terminate the user-selected processes. Returns a result dict.

    ``allowed_tokens`` is the set the server listed most recently; anything
    else is refused. ``elevate`` must be an explicit user choice (UAC).
    """
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true with "
                           "the processes you chose."}, 400
    tokens = [t for t in (tokens or []) if t]
    if not tokens:
        return {"status": "error", "message": "No processes selected."}, 400

    own, me = own_pids(), current_user()
    done, refused, needs_elevation, elevated, errors = [], [], [], [], []
    for token in tokens:
        if token not in allowed_tokens:
            refused.append({"token": token, "reason": "not in the current list — refresh and select again"})
            continue
        proc, why = resolve_token(token)
        if proc is None:
            refused.append({"token": token, "reason": why})
            continue
        reason = protection_reason(proc, own, me)
        info = describe(proc)
        if reason:
            refused.append({"token": token, "name": info["name"], "pid": proc.pid, "reason": reason})
            continue
        try:
            proc.terminate()
            if not _wait_gone(proc, TERMINATE_GRACE_S):
                proc.kill()
                _wait_gone(proc, TERMINATE_GRACE_S)
            done.append(info)
        except psutil.NoSuchProcess:
            done.append(info)
        except psutil.AccessDenied:
            if elevate:
                # Re-verify identity right before elevating: the token's start
                # time must still match the live process at this PID.
                again, why = resolve_token(token)
                if again is None or again.pid != proc.pid:
                    refused.append({"token": token, "name": info["name"], "pid": proc.pid,
                                    "reason": why or "process identity changed — refresh and select again"})
                    continue
                ct = float(str(token).split(":", 1)[1])
                ok, msg = elevator(proc.pid, ct)
                (elevated if ok else errors).append({**info, "message": msg})
            else:
                needs_elevation.append({**info, "message": "Access denied — needs Administrator."})
        except Exception as e:
            errors.append({**info, "message": str(e)})

    op = activity_log.start("process_terminate", label)
    items = [{"path": f"{d['name']} (PID {d['pid']})", "bytes": int(d.get("vram_bytes") or 0),
              "action": "terminated", "destination": "Terminated"} for d in done]
    items += [{"path": f"{d['name']} (PID {d['pid']})", "bytes": 0,
               "action": "elevated", "destination": "Elevated stop requested (start time re-checked)"} for d in elevated]
    activity_log.add_section(
        op, "Terminated processes", count=len(done), items=items,
        skipped=[{"path": r.get("name") or r["token"], "reason": r["reason"]} for r in refused]
        + [{"path": f"{n['name']} (PID {n['pid']})", "reason": n["message"]} for n in needs_elevation],
        errors=[{"path": f"{e['name']} (PID {e['pid']})", "error": e["message"]} for e in errors],
        note="A terminated process cannot be restarted by the app. Restart the program yourself if needed.")
    activity_log.finish(op, status="completed" if (done or elevated) else "blocked",
                        message=f"{len(done)} process(es) terminated.")

    for d in done:
        log_activity(f"{label}: terminated {d['name']} (PID {d['pid']}) — user-selected", "WARN")
    if done:
        log_undo("process_kill", f"Terminated {len(done)} process(es): "
                 + ", ".join(sorted({d['name'] for d in done})),
                 {"processes": [{"name": d["name"], "pid": d["pid"]} for d in done],
                  "revert": None})
    return {"status": "ok", "terminated": done, "elevated": elevated,
            "needs_elevation": needs_elevation, "refused": refused, "errors": errors,
            "log_id": (op or {}).get("id", "")}, 200


# ─── #2 listing: who is holding VRAM, and who looks stale ──────
def _cpu_busy(procs, interval=0.5):
    """{pid: cpu_seconds_used_during_interval} — a cheap idleness probe."""
    before = {}
    for p in procs:
        try:
            t = p.cpu_times()
            before[p.pid] = t.user + t.system
        except (psutil.Error, OSError):
            pass
    time.sleep(interval)
    out = {}
    for p in procs:
        try:
            t = p.cpu_times()
            out[p.pid] = max(0.0, (t.user + t.system) - before.get(p.pid, 0.0))
        except (psutil.Error, OSError):
            pass
    return out


def vram_holders(gpu_report):
    """Rows for the reclaimer from a gpu_status(include_processes=True) report.

    With per-process VRAM data: every process holding VRAM. Without it (no
    GPU, or no counters): recognised AI-tool processes ranked by RAM, labelled
    as such — the spec's GPU-less fallback.
    """
    ppv = gpu_report.get("per_process_vram") or {}
    own, me = own_pids(), current_user()
    rows, procs = [], []
    if ppv.get("available"):
        mode = "vram"
        for r in gpu_report.get("processes") or []:
            if not r.get("vram_bytes"):
                continue
            try:
                p = psutil.Process(r["pid"])
            except (psutil.Error, OSError):
                continue
            procs.append((p, r))
    else:
        mode = "ram"
        for p in psutil.process_iter(["name"]):
            try:
                is_ai, lbl = ai_label(p.info["name"], None)
            except (psutil.Error, OSError):
                continue
            if is_ai:
                procs.append((p, {"vram_bytes": None, "gpu_util": None, "ai_label": lbl}))

    busy = _cpu_busy([p for p, _ in procs])
    for p, r in procs:
        info = describe(p)
        if not info["token"]:
            continue
        try:
            cmd = p.cmdline()
        except (psutil.Error, OSError):
            cmd = None
        is_ai, lbl = ai_label(info["name"], cmd)
        stale = []
        if is_ai and info["parent_alive"] is False:
            stale.append("its parent process has exited (orphaned worker)")
        idle = busy.get(p.pid, 1.0) < 0.01 and not (r.get("gpu_util") or 0)
        if is_ai and idle and (info["uptime_s"] or 0) >= STALE_IDLE_MIN_UPTIME_S:
            stale.append(f"idle (no CPU or GPU activity) and running for {fmt_uptime(info['uptime_s'])}")
        protected = protection_reason(p, own, me)
        rows.append({**info, "vram_bytes": r.get("vram_bytes"),
                     "vram_fmt": format_bytes(r["vram_bytes"]) if r.get("vram_bytes") else "—",
                     "rss_fmt": format_bytes(info["rss"]) if info["rss"] else "—",
                     "uptime": fmt_uptime(info["uptime_s"]),
                     "gpu_util": r.get("gpu_util"), "ai_tool": is_ai, "ai_label": lbl,
                     "likely_stale": bool(stale), "stale_reasons": stale,
                     "protected": bool(protected), "protected_reason": protected})
    key = (lambda x: x["vram_bytes"] or 0) if mode == "vram" else (lambda x: x["rss"] or 0)
    rows.sort(key=key, reverse=True)
    return mode, rows


# ─── #11 RAM / working-set reclaimer ───────────────────────────
# Honest description, shown in the UI and the log.
RAM_TRIM_NOTE = ("Frees inactive memory now; Windows refills it as needed — this is temporary. "
                 "Trimmed programs page their memory back in when they next use it.")

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100


def _empty_working_set(pid):
    """(ok, message) — EmptyWorkingSet on one process. Windows only."""
    if not IS_WINDOWS:
        return False, "Windows only"
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SET_QUOTA, False, int(pid))
    if not h:
        return False, "access denied (needs Administrator for this process)"
    try:
        fn = getattr(k32, "K32EmptyWorkingSet", None) or ctypes.windll.psapi.EmptyWorkingSet
        ok = bool(fn(h))
        return ok, "" if ok else f"EmptyWorkingSet failed (error {k32.GetLastError()})"
    finally:
        k32.CloseHandle(h)


def is_elevated():
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _purge_standby_list():
    """Flush the system standby list (NtSetSystemInformation, class 80,
    MemoryPurgeStandbyList=4). Needs Administrator + the profile privilege."""
    import ctypes
    from ctypes import wintypes
    # Enable SeProfileSingleProcessPrivilege on our token.
    advapi, k32 = ctypes.windll.advapi32, ctypes.windll.kernel32

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Luid", LUID), ("Attributes", wintypes.DWORD)]

    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(k32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)):
        return False, "could not open the process token"
    try:
        luid = LUID()
        if not advapi.LookupPrivilegeValueW(None, "SeProfileSingleProcessPrivilege", ctypes.byref(luid)):
            return False, "privilege lookup failed"
        tp = TOKEN_PRIVILEGES(1, luid, 0x00000002)
        advapi.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
        if k32.GetLastError() != 0:
            return False, "the profile privilege could not be enabled (not elevated?)"
    finally:
        k32.CloseHandle(token)
    command = ctypes.c_int(4)          # MemoryPurgeStandbyList
    status = ctypes.windll.ntdll.NtSetSystemInformation(80, ctypes.byref(command), ctypes.sizeof(command))
    return status == 0, "" if status == 0 else f"NtSetSystemInformation returned 0x{status & 0xFFFFFFFF:08X}"


def ram_processes(limit=40):
    """Largest working sets in the user's own session, with protection noted."""
    own, me = own_pids(), current_user()
    rows = []
    for p in psutil.process_iter(["name"]):
        info = describe(p)
        if not info["token"] or not info["rss"]:
            continue
        reason = protection_reason(p, own, me)
        if reason and ("another user" in reason or "session 0" in reason or "kernel" in reason):
            continue            # not the user's: don't even list it
        rows.append({**info, "rss_fmt": format_bytes(info["rss"]), "uptime": fmt_uptime(info["uptime_s"]),
                     "protected": bool(reason), "protected_reason": reason})
    rows.sort(key=lambda r: r["rss"], reverse=True)
    return rows[:limit]


def trim_ram(tokens, allowed_tokens, confirm=False, standby=False,
             trimmer=_empty_working_set, elevated=is_elevated, purger=_purge_standby_list):
    """Trim the working sets of user-selected processes; optionally flush the
    standby list when elevated. Nothing is undone because nothing needs to be:
    the OS pages memory back in on demand. The action is still recorded."""
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true."}, 400
    tokens = [t for t in (tokens or []) if t]
    if not tokens and not standby:
        return {"status": "error", "message": "Nothing selected."}, 400
    own, me = own_pids(), current_user()
    trimmed, refused, errors, freed = [], [], [], 0
    for token in tokens:
        if token not in allowed_tokens:
            refused.append({"token": token, "reason": "not in the current list — refresh and select again"})
            continue
        proc, why = resolve_token(token)
        if proc is None:
            refused.append({"token": token, "reason": why})
            continue
        reason = protection_reason(proc, own, me)
        if reason:
            refused.append({"token": token, "name": proc.name(), "reason": reason})
            continue
        try:
            before = proc.memory_info().rss
        except (psutil.Error, OSError) as e:
            errors.append({"token": token, "message": str(e)})
            continue
        ok, msg = trimmer(proc.pid)
        if not ok:
            errors.append({"token": token, "name": proc.name(), "message": msg})
            continue
        try:
            after = proc.memory_info().rss
        except (psutil.Error, OSError):
            after = before
        freed += max(0, before - after)
        trimmed.append({"name": proc.name(), "pid": proc.pid, "before": before, "after": after,
                        "before_fmt": format_bytes(before), "after_fmt": format_bytes(after)})
    standby_result = None
    if standby:
        if not elevated():
            standby_result = {"ok": False, "message": "Flushing the standby list needs the app to run "
                                                      "as Administrator — skipped."}
        else:
            ok, msg = purger()
            standby_result = {"ok": ok, "message": msg or "Standby list flushed."}
    op = activity_log.start("ram_trim")
    activity_log.add_section(
        op, "Working sets trimmed", count=len(trimmed), bytes_freed=freed,
        items=[{"path": f"{t['name']} (PID {t['pid']})", "bytes": t["before"] - t["after"],
                "action": "trimmed", "destination": "Working set trimmed"} for t in trimmed],
        skipped=[{"path": r.get("name") or r["token"], "reason": r["reason"]} for r in refused],
        errors=[{"path": e.get("name") or e["token"], "error": e["message"]} for e in errors],
        note=RAM_TRIM_NOTE + (f" Standby list: {standby_result['message']}" if standby_result else ""))
    activity_log.finish(op, message=f"Trimmed {len(trimmed)} process(es) — {format_bytes(freed)} "
                                    f"moved out of working sets (temporary).")
    log_activity(f"RAM reclaimer: trimmed {len(trimmed)} process(es), {format_bytes(freed)} "
                 f"(temporary — Windows refills on demand)"
                 + (f"; standby flush: {standby_result['message']}" if standby_result else ""), "INFO")
    return {"status": "ok", "trimmed": trimmed, "bytes": freed, "bytes_fmt": format_bytes(freed),
            "refused": refused, "errors": errors, "standby": standby_result,
            "note": RAM_TRIM_NOTE, "log_id": (op or {}).get("id", "")}, 200


# ─── #13 Background-app quiet mode (SUSPEND, never kill) ───────
QUIET_KEY = "quiet_suspended"


def quiet_candidates(limit=60):
    """User-session apps that may be suspended, grouped by image name.

    Excluded entirely: protected processes (system, this app and its tree,
    session 0, other users) and recognised AI tools — quieting the machine
    must never pause the work it is quieting it for.
    """
    from core import session_state
    own, me = own_pids(), current_user()
    groups = {}
    for p in psutil.process_iter(["name"]):
        try:
            name = p.info["name"] or ""
        except (psutil.Error, OSError):
            continue
        if protection_reason(p, own, me):
            continue
        try:
            cmd = p.cmdline()
        except (psutil.Error, OSError):
            cmd = None
        if ai_label(name, cmd)[0]:
            continue
        info = describe(p)
        if not info["token"]:
            continue
        g = groups.setdefault(name.lower(), {"name": name, "tokens": [], "pids": [], "rss": 0})
        g["tokens"].append(info["token"])
        g["pids"].append(info["pid"])
        g["rss"] += info["rss"] or 0
    rows = sorted(groups.values(), key=lambda g: g["rss"], reverse=True)[:limit]
    for g in rows:
        g["rss_fmt"] = format_bytes(g["rss"])
        g["count"] = len(g["pids"])
    return {"apps": rows, "suspended": session_state.get(QUIET_KEY) or []}


def quiet_suspend(tokens, allowed_tokens, confirm=False):
    """Suspend the selected processes. Each is RECORDED before it is
    suspended, so a crash can never leave a process frozen and forgotten."""
    from core import session_state
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true."}, 400
    tokens = [t for t in (tokens or []) if t]
    if not tokens:
        return {"status": "error", "message": "No apps selected."}, 400
    own, me = own_pids(), current_user()
    record = list(session_state.get(QUIET_KEY) or [])
    known = {r["token"] for r in record}
    suspended, refused, errors = [], [], []
    for token in tokens:
        if token not in allowed_tokens:
            refused.append({"token": token, "reason": "not in the current list — refresh first"})
            continue
        proc, why = resolve_token(token)
        if proc is None:
            refused.append({"token": token, "reason": why})
            continue
        reason = protection_reason(proc, own, me)
        if reason:
            refused.append({"token": token, "reason": reason})
            continue
        entry = {"token": token, "pid": proc.pid, "name": proc.name()}
        if token not in known:
            record.append(entry)
            known.add(token)
            session_state.update(QUIET_KEY, record)       # record BEFORE suspending
        try:
            proc.suspend()
            suspended.append(entry)
        except psutil.AccessDenied:
            errors.append({**entry, "message": "access denied"})
        except psutil.NoSuchProcess:
            errors.append({**entry, "message": "already exited"})
    # Drop anything we recorded but failed to suspend.
    failed = {e["token"] for e in errors}
    record = [r for r in record if r["token"] not in failed]
    session_state.update(QUIET_KEY, record or None)
    op = activity_log.start("quiet_mode", "Quiet mode — apps suspended")
    activity_log.add_section(op, "Suspended (not closed)", count=len(suspended),
                             items=[{"path": f"{s['name']} (PID {s['pid']})", "bytes": 0,
                                     "action": "suspended", "destination": "Suspended"} for s in suspended],
                             skipped=[{"path": r["token"], "reason": r["reason"]} for r in refused],
                             errors=[{"path": e["name"], "error": e["message"]} for e in errors],
                             note="Resume from AI Workstation → Compute Session, from Undo, or by closing the app.")
    activity_log.finish(op, message=f"{len(suspended)} process(es) suspended.")
    if suspended:
        names = sorted({s["name"] for s in suspended})
        log_activity(f"Quiet mode: suspended {len(suspended)} process(es): {', '.join(names)}", "SUCCESS")
        log_undo("quiet_mode", f"Quiet mode: suspended {', '.join(names)}",
                 {"processes": suspended, "revert": "resume"})
    return {"status": "ok", "suspended": suspended, "refused": refused, "errors": errors,
            "log_id": (op or {}).get("id", "")}, 200


def quiet_resume(confirm=False, only_tokens=None):
    """Resume everything quiet mode suspended (or just ``only_tokens``).
    A process whose PID now belongs to another program is left alone."""
    from core import session_state
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true."}, 400
    record = list(session_state.get(QUIET_KEY) or [])
    if not record:
        return {"status": "ok", "resumed": [], "gone": [], "errors": [], "still_suspended": []}, 200
    wanted = set(only_tokens) if only_tokens else None
    resumed, gone, errors, keep = [], [], [], []
    for r in record:
        if wanted is not None and r["token"] not in wanted:
            keep.append(r)
            continue
        proc, why = resolve_token(r["token"])
        if proc is None:
            gone.append({**r, "reason": why})
            continue
        try:
            proc.resume()
            resumed.append(r)
        except psutil.NoSuchProcess:
            gone.append({**r, "reason": "already exited"})
        except (psutil.Error, OSError) as e:
            errors.append({**r, "message": str(e)})
            keep.append(r)
    session_state.update(QUIET_KEY, keep or None)
    if resumed or gone:
        log_activity(f"Quiet mode: resumed {len(resumed)} process(es)"
                     + (f"; {len(gone)} had already exited" if gone else ""), "SUCCESS")
        op = activity_log.start("quiet_mode", "Quiet mode — apps resumed")
        activity_log.add_section(op, "Resumed", count=len(resumed),
                                 items=[{"path": f"{r['name']} (PID {r['pid']})", "bytes": 0,
                                         "action": "resumed", "destination": "Resumed"} for r in resumed],
                                 skipped=[{"path": g["name"], "reason": g["reason"]} for g in gone],
                                 errors=[{"path": e["name"], "error": e["message"]} for e in errors])
        activity_log.finish(op, message=f"{len(resumed)} process(es) resumed.")
    return {"status": "ok", "resumed": resumed, "gone": gone, "errors": errors,
            "still_suspended": keep}, 200


def resume_all_on_exit():
    """atexit hook: never leave an app frozen after WindowZen closes."""
    try:
        quiet_resume(confirm=True)
    except Exception:
        pass
