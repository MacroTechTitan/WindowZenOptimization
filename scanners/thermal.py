"""Thermal / throttle watch (#15) — REPORT ONLY.

Sources, each optional, each labelled in the result:
  * GPU: temperature and throttle reasons from nvidia-smi (scanners.gpu).
    Other vendors do not expose temperature to Windows without their tools,
    so their temperature is reported as unavailable, never guessed.
  * CPU temperature: WMI MSAcpi_ThermalZoneTemperature (an ACPI zone — a
    motherboard sensor that may not be the CPU core), or the WMI namespace
    LibreHardwareMonitor / OpenHardwareMonitor publish while running.
  * CPU throttling: the Windows counter "% Performance Limit" — the share of
    rated performance the CPU is currently allowed (100 = not limited). It is
    vendor-neutral and needs no extra tools.
"""
import psutil

from scanners.gpu import gpu_status
from scanners.posture import run_powershell

GOOD, WATCH, LOW, INFO = "good", "watch", "low", "info"
GPU_WATCH_C, GPU_HOT_C = 83, 90
CPU_WATCH_C, CPU_HOT_C = 85, 95
LIMIT_WATCH, LIMIT_LOW = 95, 80

_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$acpi = @(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue |
  ForEach-Object { [pscustomobject]@{ name = $_.InstanceName; c = [math]::Round($_.CurrentTemperature / 10 - 273.15, 1) } })
$hw = @()
foreach ($ns in 'root/LibreHardwareMonitor', 'root/OpenHardwareMonitor') {
  $hw += @(Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction SilentlyContinue |
    Where-Object { $_.SensorType -eq 'Temperature' -and ($_.Identifier -like '*cpu*' -or $_.Name -like 'CPU*' -or $_.Name -like '*Package*' -or $_.Name -like 'Core*') } |
    ForEach-Object { [pscustomobject]@{ name = $_.Name; c = [math]::Round($_.Value, 1); source = $ns.Split('/')[1] } })
}
$cnt = @((Get-Counter '\Processor Information(_Total)\% Processor Performance','\Processor Information(_Total)\% Performance Limit').CounterSamples |
  ForEach-Object { [pscustomobject]@{ p = $_.Path; v = [math]::Round($_.CookedValue, 1) } })
[pscustomobject]@{ acpi = $acpi; hw = $hw; counters = $cnt } | ConvertTo-Json -Compress -Depth 4
"""


def _list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def thermal_report(ps=run_powershell, gpu_report=None, cpu_percent=None):
    raw = ps(_PS, 60) or {}
    gpu_report = gpu_report if gpu_report is not None else gpu_status()
    load = cpu_percent if cpu_percent is not None else psutil.cpu_percent(interval=0.3)
    flags = []

    gpus = []
    for g in gpu_report.get("gpus", []):
        t = g.get("temp_c")
        level, text = INFO, "Temperature is not exposed for this GPU without the vendor's own tools."
        if g.get("thermal_throttle"):
            level, text = LOW, f"Thermal throttling is active now ({t} °C): the GPU is slowing itself down to cool off."
        elif t is not None and t >= GPU_HOT_C:
            level, text = LOW, f"{t} °C — very hot; throttling is likely under sustained load."
        elif t is not None and t >= GPU_WATCH_C:
            level, text = WATCH, f"{t} °C — near its throttle range."
        elif t is not None:
            level, text = GOOD, f"{t} °C — normal."
        gpus.append({"name": g["name"], "temp_c": t, "util_percent": g.get("util_percent"),
                     "throttle_reasons": g.get("throttle_reasons", []), "level": level, "text": text})
        if level in (WATCH, LOW):
            flags.append({"level": level, "text": f"GPU {g['name']}: {text}"})

    temps = []
    for z in _list(raw.get("acpi")):
        if z.get("c") is not None and -20 < z["c"] < 130:
            temps.append({"name": z.get("name") or "ACPI zone", "c": z["c"],
                          "source": "ACPI thermal zone (motherboard sensor; may not be the CPU core)"})
    for s in _list(raw.get("hw")):
        if s.get("c") is not None:
            temps.append({"name": s.get("name"), "c": s["c"], "source": s.get("source")})
    perf = limit = None
    for c in _list(raw.get("counters")):
        p = (c.get("p") or "").lower()
        if p.endswith("% performance limit"):
            limit = c.get("v")
        elif p.endswith("% processor performance"):
            perf = c.get("v")

    hottest = max((t["c"] for t in temps), default=None)
    if hottest is None:
        cpu_temp_text = ("CPU temperature sensors are unavailable on this machine (no ACPI thermal zone "
                         "readable, and no hardware-monitor app publishing sensors). Throttling is still "
                         "detected from the performance-limit counter below.")
        flags.append({"level": INFO, "text": "CPU temperature: sensors unavailable."})
    else:
        cpu_temp_text = f"Hottest CPU reading {hottest} °C."
        if hottest >= CPU_HOT_C:
            flags.append({"level": LOW, "text": f"CPU at {hottest} °C — at its throttle threshold."})
        elif hottest >= CPU_WATCH_C:
            flags.append({"level": WATCH, "text": f"CPU at {hottest} °C — running hot."})

    if limit is None:
        limit_text = "The CPU performance-limit counter is not available here."
    elif limit < LIMIT_LOW:
        limit_text = f"The CPU is being held to {limit}% of its rated performance (power or thermal limit)."
        flags.append({"level": LOW, "text": limit_text})
    elif limit < LIMIT_WATCH:
        limit_text = f"The CPU is limited to {limit}% of its rated performance."
        flags.append({"level": WATCH, "text": limit_text})
    else:
        limit_text = "The CPU is not being limited (performance limit 100%)."

    worst = LOW if any(f["level"] == LOW for f in flags) else (
        WATCH if any(f["level"] == WATCH for f in flags) else GOOD)
    return {"gpus": gpus, "cpu": {"temps": temps, "temp_text": cpu_temp_text,
                                  "performance_percent": perf, "performance_limit": limit,
                                  "limit_text": limit_text, "load_percent": load},
            "flags": flags, "overall": worst,
            "throttling_now": any(f["level"] == LOW for f in flags),
            "note": ("Throttling shows up under load. Check while your job is running; an idle "
                     "machine reads cool." if (load or 0) < 50 else
                     "Machine is under load now — this is a representative reading."),
            "report_only": True}
