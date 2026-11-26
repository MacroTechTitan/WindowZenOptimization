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


def _elevated_taskkill(pid):
    """Same elevation path as the app uninstaller: ShellExecuteW 'runas',
    which shows the UAC prompt. Returns (launched, message)."""
    if not IS_WINDOWS:
        return False, "Elevation is Windows-only."
    import ctypes
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "taskkill.exe", f"/PID {int(pid)} /F", None, 0)
    except Exception as e:
        return False, f"Could not request elevation: {e}"
    if isinstance(ret, int) and ret <= 32:
        return False, ("The UAC prompt was declined." if ret == 5
                       else f"Elevation failed (ShellExecute code {ret}).")
    return True, "Elevated taskkill launched — approve the UAC prompt."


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
                ok, msg = elevator(proc.pid)
                (elevated if ok else errors).append({**info, "message": msg})
            else:
                needs_elevation.append({**info, "message": "Access denied — needs Administrator."})
        except Exception as e:
            errors.append({**info, "message": str(e)})

    op = activity_log.start("process_terminate", label)
    items = [{"path": f"{d['name']} (PID {d['pid']})", "bytes": int(d.get("vram_bytes") or 0),
              "action": "terminated", "destination": "Terminated"} for d in done]
    items += [{"path": f"{d['name']} (PID {d['pid']})", "bytes": 0,
               "action": "elevated", "destination": "Elevated taskkill requested"} for d in elevated]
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
