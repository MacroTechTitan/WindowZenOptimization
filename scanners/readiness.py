"""AI-readiness report (#19) and pre-run checklist (#20) — REPORT ONLY.

Both compose the scanners already built (GPU, page file, thermal, power,
contention, VRAM holders, disk) — no new source of truth. Deliberately NO
single "readiness score": itemised plain-language flags (good / watch /
low), each with the reason and a link to the page that addresses it, in the
same spirit as the security report's "signals to review".
"""
from datetime import date, datetime

import psutil

from core.util import format_bytes
from scanners.posture import run_powershell

GOOD, WATCH, LOW, INFO = "good", "watch", "low", "info"
PASS, WARN = "pass", "warn"
GIB = 1024 ** 3

_PS_DISKS = r"""
$ErrorActionPreference = 'SilentlyContinue'
[pscustomobject]@{
  parts = @(Get-Partition | Where-Object DriveLetter | ForEach-Object {
            [pscustomobject]@{ letter = "$($_.DriveLetter)"; disk = $_.DiskNumber } });
  disks = @(Get-PhysicalDisk | ForEach-Object {
            [pscustomobject]@{ id = "$($_.DeviceId)"; media = "$($_.MediaType)"; bus = "$($_.BusType)";
                               name = $_.FriendlyName } })
} | ConvertTo-Json -Compress -Depth 4
"""
_RANK = {"NVMe SSD": 3, "SSD": 2, "HDD": 1, "unknown": 0}


def _list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def drive_media(ps=run_powershell, usage=psutil.disk_usage):
    """[{drive, kind (NVMe SSD/SSD/HDD/unknown), free, total}] for lettered drives."""
    raw = ps(_PS_DISKS, 60) or {}
    disks = {d.get("id"): d for d in _list(raw.get("disks"))}
    out = []
    for p in _list(raw.get("parts")):
        letter = (p.get("letter") or "").strip()
        if not letter:
            continue
        d = disks.get(str(p.get("disk"))) or {}
        media, bus = (d.get("media") or "").upper(), (d.get("bus") or "").upper()
        kind = ("NVMe SSD" if bus == "NVME" else "SSD" if media == "SSD" else
                "HDD" if media == "HDD" else "unknown")
        try:
            u = usage(f"{letter}:\\")
        except OSError:
            continue
        out.append({"drive": f"{letter}:", "kind": kind, "model": d.get("name") or "",
                    "free": u.free, "total": u.total, "free_fmt": format_bytes(u.free),
                    "total_fmt": format_bytes(u.total)})
    if not out:   # PowerShell storage cmdlets unavailable: plain psutil, type unknown
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in (part.opts or "").lower():
                continue
            try:
                u = usage(part.mountpoint)
            except OSError:
                continue
            out.append({"drive": part.mountpoint.rstrip("\\"), "kind": "unknown", "model": "",
                        "free": u.free, "total": u.total, "free_fmt": format_bytes(u.free),
                        "total_fmt": format_bytes(u.total)})
    return out


def fastest_drive(drives):
    if not drives:
        return None
    return max(drives, key=lambda d: (_RANK.get(d["kind"], 0), d["free"]))


def _driver_age_days(iso_date, today=None):
    try:
        d = datetime.strptime((iso_date or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    return ((today or date.today()) - d).days


def readiness_report(gpu=None, pagefile=None, thermal=None, drives=None, ram_bytes=None, today=None):
    """Itemised flags. Every input is injectable; by default each is read live."""
    from scanners.gpu import gpu_status
    from scanners.pagefile import pagefile_advice
    from scanners.thermal import thermal_report
    gpu = gpu if gpu is not None else gpu_status()
    drives = drives if drives is not None else drive_media()
    ram = ram_bytes if ram_bytes is not None else psutil.virtual_memory().total
    items = []

    discrete = [g for g in gpu.get("gpus", []) if g.get("kind") == "discrete"]
    best = max(discrete, key=lambda g: g.get("vram_total") or 0) if discrete else None
    if not best:
        items.append({"key": "gpu", "label": "GPU", "value": "No dedicated GPU", "level": INFO,
                      "text": "No dedicated GPU detected — CPU/RAM workloads still apply; frameworks that "
                              "use a GPU will run on the CPU instead.", "page": "aiw-gpu"})
    else:
        v = best.get("vram_total") or 0
        level = GOOD if v >= 12 * GIB else (WATCH if v >= 6 * GIB else LOW)
        items.append({"key": "gpu", "label": "GPU", "value": f"{best['name']} · {format_bytes(v)} VRAM",
                      "level": level,
                      "text": {GOOD: "Enough VRAM for most local models, including mid-size ones.",
                               WATCH: "Fits small and quantised models; larger ones will spill to system RAM.",
                               LOW: "Little VRAM: most models will run partly or fully on the CPU."}[level],
                      "page": "aiw-gpu"})

    # Usable RAM reads a little under the installed size (hardware-reserved
    # memory): 32 GB installed shows ~31 GiB, so compare against 30 / 15.
    level = GOOD if ram >= 30 * GIB else (WATCH if ram >= 15 * GIB else LOW)
    items.append({"key": "ram", "label": "System RAM", "value": format_bytes(ram), "level": level,
                  "text": {GOOD: "Plenty of RAM for loading models and datasets.",
                           WATCH: "Workable; large models or datasets will lean on the page file.",
                           LOW: "Tight for AI work: expect paging and out-of-memory errors on larger jobs."}[level],
                  "page": "aiw-session"})

    nvidia = next((g for g in gpu.get("gpus", []) if g.get("vendor") == "nvidia"), None)
    drv_gpu = nvidia or best
    if drv_gpu:
        age = _driver_age_days(drv_gpu.get("driver_date"), today)
        cuda = gpu.get("cuda_version")
        value = f"Driver {drv_gpu.get('driver_version') or '?'}" + (f" · CUDA {cuda}" if cuda else "")
        if age is None:
            level, text = INFO, "Driver date unknown."
        elif age <= 180:
            level, text = GOOD, f"Driver is {age} days old — current."
        elif age <= 365:
            level, text = WATCH, f"Driver is {age} days old — newer frameworks may want a newer one."
        else:
            level, text = LOW, (f"Driver is {age} days old — over a year. New CUDA/ROCm framework builds "
                                f"often require a recent driver.")
        if nvidia and not cuda:
            text += " CUDA version not reported by nvidia-smi."
        items.append({"key": "driver", "label": "GPU driver", "value": value, "level": level,
                      "text": text + " (Checked by driver date; the app does not look up the latest version online.)",
                      "page": "aiw-gpu"})

    fast = fastest_drive(drives)
    if fast:
        f = fast["free"]
        level = GOOD if f >= 100 * GIB else (WATCH if f >= 30 * GIB else LOW)
        items.append({"key": "disk", "label": "Fastest drive", "level": level,
                      "value": f"{fast['drive']} ({fast['kind']}) · {fast['free_fmt']} free of {fast['total_fmt']}",
                      "text": {GOOD: "Room for models, datasets and checkpoints on your fastest drive.",
                               WATCH: "Getting full — a few large models or checkpoints will fill it.",
                               LOW: "Nearly full — a long run that writes checkpoints may run out of space."}[level]
                              + ("" if fast["kind"] != "HDD" else " It is a spinning disk: model loads will be slow."),
                      "page": "aiw-caches"})

    th = thermal if thermal is not None else thermal_report(gpu_report=gpu)
    items.append({"key": "thermal", "label": "Thermal headroom", "level": th.get("overall", INFO),
                  "value": ("throttling now" if th.get("throttling_now") else "no throttling seen"),
                  "text": "; ".join(f["text"] for f in th.get("flags", []) if f["level"] != INFO)
                          or "No heat or power limits seen right now (check again under load).",
                  "page": "aiw-health"})

    pf = pagefile if pagefile is not None else pagefile_advice(
        largest_vram=(best or {}).get("vram_total"))
    items.append({"key": "pagefile", "label": "Page file", "level": pf.get("overall", INFO),
                  "value": f"RAM + page file {pf.get('commit_limit_fmt', '—')}",
                  "text": "; ".join(f["text"] for f in pf.get("flags", [])) or "—",
                  "page": "aiw-health"})

    return {"items": items, "drives": drives,
            "counts": {lvl: sum(1 for i in items if i["level"] == lvl) for lvl in (GOOD, WATCH, LOW, INFO)},
            "note": "Itemised signals, not a score. Each links to the page that can help.",
            "report_only": True}


def prerun_checklist(drive=None, gpu=None, holders=None, power=None, thermal=None,
                     contention_report=None, usage=psutil.disk_usage, drives=None):
    """'About to start a big run?' — the cheap subset, pass/warn per line.
    Each line names the feature that addresses it. Nothing is changed."""
    from scanners.gpu import gpu_status, contention
    from scanners.power import power_report
    from scanners.thermal import thermal_report
    from cleaners.processes import vram_holders
    gpu = gpu if gpu is not None else gpu_status(include_processes=True)
    lines = []

    # 1. Free disk on the target drive (#17)
    target = drive
    if not target:
        fast = fastest_drive(drives if drives is not None else drive_media())
        target = fast["drive"] if fast else "C:"
    try:
        u = usage(target.rstrip("\\") + "\\")
        need = max(20 * GIB, u.total * 0.10)
        ok = u.free >= need
        lines.append({"key": "disk", "status": PASS if ok else WARN, "fix": 17, "page": "aiw-workload",
                      "label": f"Enough free disk on {target}?",
                      "text": f"{format_bytes(u.free)} free" + ("" if ok else
                              f" — below {format_bytes(need)}; a run writing checkpoints could fill it. "
                              f"Watch the drive with the Disk-Full Guard.")})
    except OSError as e:
        lines.append({"key": "disk", "status": WARN, "fix": 17, "page": "aiw-workload",
                      "label": f"Enough free disk on {target}?", "text": f"Cannot read the drive: {e}"})

    # 2. VRAM mostly clear (#2)
    discrete = [g for g in gpu.get("gpus", []) if g.get("kind") == "discrete"]
    if not discrete:
        lines.append({"key": "vram", "status": PASS, "fix": 2, "page": "aiw-gpu",
                      "label": "VRAM mostly clear?", "text": "No dedicated GPU — nothing to clear."})
    else:
        _, rows = holders if holders is not None else vram_holders(gpu)
        stale = [r for r in rows if r.get("likely_stale")]
        best = max(discrete, key=lambda g: g.get("vram_total") or 0)
        used, total = best.get("vram_used"), best.get("vram_total")
        busy = used is not None and total and used > total * 0.5
        ok = not stale and not busy
        bits = []
        if used is not None and total:
            bits.append(f"{format_bytes(used)} of {format_bytes(total)} in use on {best['name']}")
        if stale:
            bits.append("likely-stale holders: " + ", ".join(f"{r['name']} ({r['vram_fmt']})" for r in stale[:4]))
        lines.append({"key": "vram", "status": PASS if ok else WARN, "fix": 2, "page": "aiw-gpu",
                      "label": "VRAM mostly clear?",
                      "text": ("; ".join(bits) or "Clear.") + ("" if ok else " — see the VRAM Reclaimer.")})

    # 3. Power plan (#12)
    pw = power if power is not None else power_report()
    if pw.get("on_compute_plan"):
        lines.append({"key": "power", "status": PASS, "fix": 12, "page": "aiw-session",
                      "label": "Power plan set to High Performance?",
                      "text": f"{pw['active']['name']} is active."})
    elif not pw.get("high") and not pw.get("ultimate"):
        lines.append({"key": "power", "status": PASS, "fix": 12, "page": "aiw-session",
                      "label": "Power plan set to High Performance?",
                      "text": "No High/Ultimate Performance plan exists on this machine (common on Windows "
                              "Server); nothing to switch."})
    else:
        lines.append({"key": "power", "status": WARN, "fix": 12, "page": "aiw-session",
                      "label": "Power plan set to High Performance?",
                      "text": f"{(pw.get('active') or {}).get('name', 'Unknown')} is active — power saving may "
                              f"slow a long run. Switch (reversibly) in Compute Session."})

    # 4. Temperatures nominal (#15)
    th = thermal if thermal is not None else thermal_report(gpu_report=gpu)
    hot = th.get("throttling_now") or th.get("overall") == LOW
    lines.append({"key": "thermal", "status": WARN if hot else PASS, "fix": 15, "page": "aiw-health",
                  "label": "Temperatures nominal (not already throttling)?",
                  "text": "; ".join(f["text"] for f in th.get("flags", []) if f["level"] in (WATCH, LOW))
                          or "No throttling seen."})

    # 5. No heavy contending apps on the GPU (#3)
    cr = contention_report if contention_report is not None else contention(gpu)
    # "Heavy" for this line: >= 512 MB of VRAM or >= 5% of the GPU. The full
    # contention panel (#3) still lists everything above its lower threshold.
    heavy = [a for a in cr.get("contenders", [])
             if (a.get("vram_bytes") or 0) >= 512 * 1024 * 1024 or (a.get("gpu_util") or 0) >= 5]
    lines.append({"key": "contention", "status": WARN if heavy else PASS, "fix": 3, "page": "aiw-gpu",
                  "label": "No heavy non-AI apps on the GPU?",
                  "text": ("Using the GPU: " + ", ".join(f"{a['name']} ({a['vram_fmt']})" for a in heavy[:5])
                           + " — close them to free VRAM for the run.") if heavy else
                          ("None." if cr.get("measured") else "Per-process GPU data unavailable here.")})

    warns = sum(1 for l in lines if l["status"] == WARN)
    return {"lines": lines, "warnings": warns, "drive": target,
            "summary": ("All clear for a big run." if not warns else
                        f"{warns} item(s) to look at before a big run."),
            "report_only": True}
