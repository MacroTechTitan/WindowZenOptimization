"""Drive health, free space and TRIM status, plus Windows' own retrim.

Reports what Windows reports. A value Windows does not give (wear and
temperature need administrator rights, USB drives often report nothing) is
shown as not reported, never filled in.
"""
import re
import subprocess
import threading

from core import activity_log
from core.appdata import is_elevated
from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import format_bytes, log_activity
from scanners.network import run_cmd
from scanners.posture import run_powershell

_PS = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$phys=@{}; Get-PhysicalDisk | ForEach-Object { $phys["$($_.DeviceId)"]=$_ }
$rows=@(Get-Partition | Where-Object { "$($_.DriveLetter)" -match '[A-Z]' } | ForEach-Object {
  $v=Get-Volume -DriveLetter $_.DriveLetter; $d=$phys["$($_.DiskNumber)"]
  $r=if($d){ $d | Get-StorageReliabilityCounter }
  @{ letter="$($_.DriveLetter)"; label="$($v.FileSystemLabel)"; fs="$($v.FileSystemType)"; drive_type="$($v.DriveType)"
     size=[int64]$v.Size; free=[int64]$v.SizeRemaining; disk="$($_.DiskNumber)"; model="$($d.FriendlyName)"
     media="$($d.MediaType)"; bus="$($d.BusType)"; health="$($d.HealthStatus)"; operational="$($d.OperationalStatus)"
     wear=$r.Wear; temperature=$r.Temperature; hours=$r.PowerOnHours }
})
@{ ok=$true; drives=$rows } | ConvertTo-Json -Depth 3 -Compress
"""

NOTE = ("Runs Windows' own drive optimization: the same retrim Windows does on its weekly schedule. It tells "
        "the SSD which blocks are free. It does not delete files.")


def trim_enabled(run=run_cmd):
    """Windows' TRIM setting: True, False, or None when it cannot be read."""
    rc, out = run(["fsutil", "behavior", "query", "DisableDeleteNotify"], 15)
    m = re.search(r"(?:NTFS\s+)?DisableDeleteNotify\s*=\s*([01])", out) if rc == 0 else None
    return None if not m else m.group(1) == "0"


def report(ps=run_powershell, run=run_cmd):
    if not IS_WINDOWS:
        return {"drives": [], "ok": False, "note": NOTE, "elevated": False}
    data = ps(_PS, 90) or {}
    raw = data.get("drives") or []
    raw = [raw] if isinstance(raw, dict) else raw
    trim = trim_enabled(run)
    out = []
    for d in raw:
        media = d.get("media") or ""
        size, free = int(d.get("size") or 0), int(d.get("free") or 0)
        health = d.get("health") or ""
        ssd = media == "SSD"
        out.append({
            "letter": d["letter"], "label": d.get("label") or "", "model": d.get("model") or "Unknown drive",
            "type": media if media in ("SSD", "HDD") else "Not reported", "bus": d.get("bus") or "",
            "fs": d.get("fs") or "", "size_fmt": format_bytes(size), "free_fmt": format_bytes(free),
            "used_percent": round((size - free) * 100 / size) if size else None,
            "low_space": bool(size) and free / size < 0.1,
            "health": {"Healthy": "OK", "Warning": "Warning", "Unhealthy": "Failing"}.get(health, "Not reported"),
            "wear_percent": d.get("wear") if ssd else None,
            "temperature_c": d.get("temperature") or None, "power_on_hours": d.get("hours") or None,
            "trim": ({True: "On", False: "Off", None: "Could not be read"}[trim] if ssd else "Not applicable"),
            "can_retrim": ssd and trim is True and d.get("fs") in ("NTFS", "ReFS"),
            "can_analyze": media == "HDD" and d.get("fs") == "NTFS",
        })
    out.sort(key=lambda r: r["letter"])
    return {"drives": out, "ok": bool(data.get("ok")), "note": NOTE, "elevated": is_elevated()}


# ─── Retrim / analyze ──────────────────────────────────────────
_lock = threading.Lock()
_job = {"status": "idle", "message": "", "results": []}

_RETRIM = "$ErrorActionPreference='Stop'; Optimize-Volume -DriveLetter {0} -ReTrim"
_ANALYZE = ("$ErrorActionPreference='Stop'; $r=Get-CimInstance Win32_Volume -Filter \"DriveLetter='{0}:'\" | "
            "Invoke-CimMethod -MethodName DefragAnalysis; if($r.ReturnValue -ne 0)"
            "{{throw \"code $($r.ReturnValue)\"}}; $r.DefragAnalysis.TotalPercentFragmentation")


def _powershell(script, timeout=3600):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                       text=True, errors="replace", timeout=timeout, creationflags=_WIN_NO_WINDOW)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def retrim(letter, execute=_powershell):
    """Ask Windows to retrim one SSD volume. Returns (ok, message)."""
    if not re.fullmatch("[A-Z]", letter or ""):
        return False, "Unknown drive."
    try:
        rc, _out, err = execute(_RETRIM.format(letter))
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"Drive {letter}: did not finish ({type(e).__name__})."
    if rc == 0:
        return True, f"Drive {letter}: Windows finished the retrim."
    if "denied" in err.lower():
        return False, f"Drive {letter}: needs administrator rights."
    return False, f"Drive {letter}: Windows reported: {(err.splitlines() or ['an error'])[0][:200]}"


def analyze(letter, execute=_powershell):
    """Fragmentation of one hard disk volume. Reads only."""
    if not re.fullmatch("[A-Z]", letter or ""):
        return False, "Unknown drive."
    try:
        rc, out, err = execute(_ANALYZE.format(letter))
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"Drive {letter}: did not finish ({type(e).__name__})."
    if rc == 0 and re.fullmatch(r"\d+", out):
        return True, f"Drive {letter}: {out}% fragmented. Windows defragments hard disks on its own schedule."
    return False, f"Drive {letter}: could not be analyzed. This needs administrator rights."


def job():
    return dict(_job)


def _run_job(action, letters):
    fn = {"retrim": retrim, "analyze": analyze}[action]
    results = []
    for letter in letters:
        _job["message"] = f"{'Retrimming' if action == 'retrim' else 'Analyzing'} drive {letter}…"
        ok, msg = fn(letter)
        results.append({"letter": letter, "ok": ok, "message": msg})
        log_activity(msg, "SUCCESS" if ok else "WARN")
    good = sum(r["ok"] for r in results)
    if action == "retrim":
        op = activity_log.start("retrim")
        activity_log.add_section(op, "SSD retrim", note="Windows' own drive optimization. No files were deleted.",
                                 items=[{"path": r["message"], "bytes": 0, "action": "retrim", "destination": ""}
                                        for r in results if r["ok"]], count=good,
                                 errors=[{"path": f"{r['letter']}:", "error": r["message"]}
                                         for r in results if not r["ok"]])
        activity_log.finish(op, "completed" if good else "failed", " ".join(r["message"] for r in results))
    _job.update(status="done", results=results, message="Finished." if good == len(results) else "Finished with errors.")


def start(action, letters, rep=None):
    """Start a job for drives the report says it applies to. Raises ValueError."""
    flag = {"retrim": "can_retrim", "analyze": "can_analyze"}.get(action)
    if not flag:
        raise ValueError("Unknown action.")
    allowed = {d["letter"] for d in (rep or report())["drives"] if d[flag]}
    letters = [x for x in dict.fromkeys(letters or []) if x in allowed]
    if not letters:
        raise ValueError("That does not apply to the selected drive.")
    with _lock:
        if _job["status"] == "running":
            raise ValueError("A drive task is already running.")
        _job.update(status="running", message="Starting…", results=[])

    def work():
        try:
            _run_job(action, letters)
        except Exception as e:
            _job.update(status="failed", message=str(e))
    threading.Thread(target=work, daemon=True).start()
