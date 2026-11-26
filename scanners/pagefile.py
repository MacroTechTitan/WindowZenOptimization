"""Page-file / swap advisor (#14) — ADVISE ONLY, never changes anything.

Changing virtual-memory settings needs a reboot and a wrong value can
destabilise the machine, so this module only reads (WMI via PowerShell and
psutil) and returns flags plus the exact manual steps.

Why it matters for AI work: loading a model maps its weights through
system memory, and Windows can only hand out as much memory as RAM plus the
page file (the "commit limit"). A small or missing page file turns a load
that would merely be slow into an out-of-memory failure.
"""
import psutil

from core.util import format_bytes
from scanners.posture import run_powershell

GOOD, WATCH, LOW, INFO = "good", "watch", "low", "info"
MB = 1024 * 1024

_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
[pscustomobject]@{
  usage    = @(Get-CimInstance Win32_PageFileUsage | ForEach-Object {
               [pscustomobject]@{ name = $_.Name; allocated_mb = $_.AllocatedBaseSize;
                                  current_mb = $_.CurrentUsage; peak_mb = $_.PeakUsage } });
  settings = @(Get-CimInstance Win32_PageFileSetting | ForEach-Object {
               [pscustomobject]@{ name = $_.Name; initial_mb = $_.InitialSize; maximum_mb = $_.MaximumSize } });
  automatic = (Get-CimInstance Win32_ComputerSystem).AutomaticManagedPagefile
} | ConvertTo-Json -Compress -Depth 4
"""

MANUAL_STEPS = [
    "Press Win+R, type sysdm.cpl and press Enter.",
    "Open the Advanced tab → Performance → Settings…",
    "Open the Advanced tab → Virtual memory → Change…",
    "Either tick 'Automatically manage paging file size for all drives', or pick the drive, "
    "choose Custom size and enter an Initial and Maximum size in MB (suggested values below).",
    "Click Set, then OK, and restart Windows for the change to take effect.",
]


def _list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def pagefile_advice(ps=run_powershell, ram_bytes=None, largest_vram=None,
                    largest_model_bytes=None, disk_free=None):
    """Flags and suggestions. Every input is injectable for tests."""
    raw = ps(_PS, 60) or {}
    usage = _list(raw.get("usage"))
    settings = _list(raw.get("settings"))
    automatic = bool(raw.get("automatic"))
    ram = ram_bytes if ram_bytes is not None else psutil.virtual_memory().total
    disk_free = disk_free or (lambda drive: psutil.disk_usage(drive + "\\").free)

    files = []
    for u in usage:
        name = u.get("name") or ""
        drive = name[:2] if len(name) >= 2 and name[1] == ":" else ""
        try:
            free = disk_free(drive) if drive else None
        except OSError:
            free = None
        s = next((x for x in settings if (x.get("name") or "").lower() == name.lower()), {})
        files.append({"name": name, "drive": drive,
                      "allocated": int(u.get("allocated_mb") or 0) * MB,
                      "current": int(u.get("current_mb") or 0) * MB,
                      "peak": int(u.get("peak_mb") or 0) * MB,
                      "initial": int(s.get("initial_mb") or 0) * MB,
                      "maximum": int(s.get("maximum_mb") or 0) * MB,
                      "system_managed_file": bool(s) and not s.get("initial_mb") and not s.get("maximum_mb"),
                      "drive_free": free})
    allocated = sum(f["allocated"] for f in files)
    peak = sum(f["peak"] for f in files)
    max_total = sum(f["maximum"] for f in files)
    flags = []

    if not raw:
        flags.append({"level": INFO, "text": "Page-file settings could not be read on this machine."})
    elif not files and not automatic:
        flags.append({"level": LOW, "text": "There is no page file. If a model load needs more memory "
                                            "than your RAM, it will fail instead of slowing down."})
    elif automatic or any(f["system_managed_file"] for f in files):
        flags.append({"level": GOOD, "text": f"Windows manages the page file size automatically "
                                             f"(currently {format_bytes(allocated)}); it can grow when needed."})
        low_free = [f for f in files if f["drive_free"] is not None and f["drive_free"] < ram]
        for f in low_free:
            flags.append({"level": WATCH, "text": f"Drive {f['drive']} has only {format_bytes(f['drive_free'])} free, "
                                                  f"less than your RAM — the page file cannot grow much there."})
    else:
        limit = max_total or allocated
        if limit < ram * 0.5:
            flags.append({"level": LOW, "text": f"The page file is fixed at {format_bytes(limit)}, under half "
                                                f"of your {format_bytes(ram)} RAM."})
        elif limit < ram:
            flags.append({"level": WATCH, "text": f"The page file is fixed at {format_bytes(limit)}, smaller "
                                                  f"than your {format_bytes(ram)} RAM."})
        else:
            flags.append({"level": GOOD, "text": f"The page file is fixed at {format_bytes(limit)} — at least "
                                                 f"the size of your RAM."})
    if allocated and peak >= allocated * 0.8:
        flags.append({"level": WATCH, "text": f"Peak page-file use since boot ({format_bytes(peak)}) reached "
                                              f"{round(100 * peak / allocated)}% of its size."})

    commit_limit = ram + (max(allocated, max_total) if not automatic else allocated)
    biggest = max([b for b in (largest_vram, largest_model_bytes) if b] or [0])
    if biggest and commit_limit and biggest > commit_limit * 0.5:
        flags.append({"level": WATCH, "text": f"Your largest GPU/model ({format_bytes(biggest)}) is more than "
                                              f"half of RAM + page file ({format_bytes(commit_limit)}); loading it "
                                              f"next to other apps may run out of memory."})

    suggested_initial = int(max(ram, 16 * 1024 ** 3) // MB)
    suggested_max = int(max(ram * 2, (biggest or 0) + ram) // MB)
    worst = LOW if any(f["level"] == LOW for f in flags) else (
        WATCH if any(f["level"] == WATCH for f in flags) else GOOD)
    return {"files": [{**f, **{k + "_fmt": format_bytes(f[k]) for k in ("allocated", "current", "peak")},
                       "drive_free_fmt": format_bytes(f["drive_free"]) if f["drive_free"] is not None else "—"}
                      for f in files],
            "automatic": automatic, "ram": ram, "ram_fmt": format_bytes(ram),
            "commit_limit_fmt": format_bytes(commit_limit) if commit_limit else "—",
            "flags": flags, "overall": worst,
            "suggestion": (None if worst == GOOD else
                           {"initial_mb": suggested_initial, "maximum_mb": suggested_max,
                            "text": f"Either let Windows manage it, or set Initial {suggested_initial} MB and "
                                    f"Maximum {suggested_max} MB on a drive with that much free space."}),
            "manual_steps": MANUAL_STEPS, "changes_nothing": True,
            "note": "Advice only. Virtual-memory settings are never changed by this app: a change needs a "
                    "restart and a wrong value can make Windows unstable."}
