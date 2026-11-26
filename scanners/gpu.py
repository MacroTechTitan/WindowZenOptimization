"""GPU & VRAM monitor — READ ONLY (#1), plus the contention check (#3).

Multi-vendor by design. Detection order:

1. ``nvidia-smi`` (NVIDIA): per-GPU VRAM, utilisation, temperature, power,
   driver and CUDA version, and throttle reasons.
2. WMI ``Win32_VideoController`` for EVERY adapter (NVIDIA, AMD, Intel Arc,
   integrated GPUs, anything else). WMI's AdapterRAM is a 32-bit field that
   caps at 4 GB, so the real dedicated size is read from the display-class
   registry key ``HardwareInformation.qwMemorySize`` of the matching device.
   The registry keeps entries for GPUs that were removed long ago, so only
   keys whose MatchingDeviceId matches a PRESENT adapter's PNP ID are used.

Per-process VRAM: ``nvidia-smi --query-compute-apps`` first. On consumer
cards in WDDM mode (the normal Windows case) it reports ``[N/A]`` for every
process, so the Windows ``GPU Process Memory`` performance counter — the
OS's own per-process dedicated-memory accounting, which works for any
vendor — is used instead and labelled as such. If neither source has data
the column says so; a number is never estimated.

No dedicated GPU (GPU-less desktop, Windows Server): a clean empty state,
never an error. Nothing in this module changes any setting.
"""
import os
import re
import time
import threading
from datetime import datetime

from core.state import IS_WINDOWS
from core.util import format_bytes
from core.processes import ai_label, stem
from scanners.network import run_cmd
from scanners.posture import run_powershell

try:
    import winreg
except ImportError:      # non-Windows dev box
    winreg = None

EMPTY_STATE = "No dedicated GPU detected — CPU/RAM features still apply."

NVIDIA, AMD, INTEL, VIRTUAL, OTHER = "nvidia", "amd", "intel", "virtual", "other"

# nvidia-smi fields, in query order. The throttle-reason field was renamed in
# newer drivers; the older name is tried when the newer is rejected.
_NV_FIELDS = ["index", "name", "memory.total", "memory.used", "memory.free",
              "utilization.gpu", "temperature.gpu", "power.draw", "power.limit",
              "driver_version", "pci.bus_id"]
_NV_REASON_FIELDS = ("clocks_event_reasons.active", "clocks_throttle_reasons.active")

# nvidia-smi clocks event/throttle reason bits (nvml.h).
THROTTLE_BITS = {
    0x0000000000000008: ("hw_slowdown", "hardware slowdown (temperature or power brake)"),
    0x0000000000000020: ("sw_thermal", "software thermal slowdown"),
    0x0000000000000040: ("hw_thermal", "hardware thermal slowdown"),
    0x0000000000000080: ("hw_power_brake", "hardware power brake"),
    0x0000000000000004: ("sw_power_cap", "power cap reached"),
}
THERMAL_BITS = 0x8 | 0x20 | 0x40

_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"

_PS_ADAPTERS = r"""
$ErrorActionPreference = 'SilentlyContinue'
@(Get-CimInstance Win32_VideoController | ForEach-Object {
  [pscustomobject]@{
    name = $_.Name; compat = $_.AdapterCompatibility; adapter_ram = $_.AdapterRAM;
    driver_version = $_.DriverVersion;
    driver_date = $(if ($_.DriverDate) { $_.DriverDate.ToString('s') } else { $null });
    pnp = $_.PNPDeviceID; status = $_.Status; error_code = $_.ConfigManagerErrorCode;
    processor = $_.VideoProcessor
  } }) | ConvertTo-Json -Compress
"""

# GPU Process Memory = per-process dedicated VRAM (WDDM). GPU Engine = per-
# process utilisation by engine. Counter names are English-only on localised
# Windows builds; when they are missing both lists come back empty.
_PS_COUNTERS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$m = @((Get-Counter '\GPU Process Memory(*)\Dedicated Usage').CounterSamples |
  Where-Object { $_.CookedValue -gt 0 } |
  ForEach-Object { [pscustomobject]@{ i = $_.InstanceName; v = [int64]$_.CookedValue } })
$e = @((Get-Counter '\GPU Engine(*)\Utilization Percentage').CounterSamples |
  Where-Object { $_.CookedValue -gt 0 } |
  ForEach-Object { [pscustomobject]@{ i = $_.InstanceName; v = [math]::Round($_.CookedValue, 2) } })
[pscustomobject]@{ mem = $m; eng = $e } | ConvertTo-Json -Compress -Depth 4
"""

_PID_RE = re.compile(r"pid_(\d+)_")
_ENGTYPE_RE = re.compile(r"engtype_([A-Za-z0-9]+)")


# ─── Small parsers ─────────────────────────────────────────────
def _num(v):
    """Float from an nvidia-smi cell; None for [N/A], [Not Supported], etc."""
    v = (v or "").strip()
    if not v or v.startswith("["):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _vendor(name, compat):
    text = f"{name or ''} {compat or ''}".lower()
    if any(k in text for k in ("basic display", "remote display", "hyper-v",
                               "virtual", "parsec", "vmware", "virtualbox",
                               "citrix", "idd ", "indirect display", "spacedesk")):
        return VIRTUAL
    if "nvidia" in text:
        return NVIDIA
    if "advanced micro devices" in text or "amd" in text or "radeon" in text or "ati " in text:
        return AMD
    if "intel" in text:
        return INTEL
    return OTHER


_AMD_DISCRETE = re.compile(r"radeon\s*(\(tm\)\s*)?(rx|pro|vii|r9|r7|hd|instinct|w\d)", re.I)


def _kind(vendor, name, vram_bytes):
    """discrete | integrated | virtual — a heuristic, labelled as such in the UI."""
    n = (name or "").lower()
    if vendor == VIRTUAL:
        return "virtual"
    if vendor == NVIDIA:
        return "discrete"
    if vendor == INTEL:
        # "Intel(R) Arc(TM) A770 Graphics" / "B580" are cards; the bare
        # "Intel(R) Arc(TM) Graphics" is the Core Ultra integrated GPU.
        return "discrete" if re.search(r"\barc\s*(\(tm\)\s*)?[ab]\d", n) else "integrated"
    if vendor == AMD:
        if _AMD_DISCRETE.search(name or ""):
            return "discrete"
        if vram_bytes and vram_bytes >= 3 * 1024 ** 3:
            return "discrete"
        return "integrated"
    return "discrete" if vram_bytes and vram_bytes >= 2 * 1024 ** 3 else "integrated"


def _pnp_tokens(pnp):
    """{'ven_10de', 'dev_2c02', 'subsys_...', 'rev_a1'} from a PNP device ID."""
    head = (pnp or "").lower().split("\\")
    if len(head) < 2:
        return set()
    return set(head[1].split("&"))


def registry_vram(pnp_ids, reader=None):
    """{pnp_id: dedicated_bytes} for the PRESENT adapters only.

    ``reader`` yields (matching_device_id, qwMemorySize) pairs and exists so
    tests can feed a fake registry (including stale entries for removed GPUs).
    """
    rows = list(reader() if reader else _read_display_class())
    out = {}
    for pnp in pnp_ids:
        have = _pnp_tokens(pnp)
        if not have:
            continue
        best = None
        for match_id, size in rows:
            want = _pnp_tokens(match_id)
            if not want or not size:
                continue
            # Every token the registry key names must be on the live device;
            # prefer the most specific (most tokens) match.
            if want <= have and (best is None or len(want) > best[0]):
                best = (len(want), int(size))
        if best:
            out[pnp] = best[1]
    return out


def _read_display_class():
    if winreg is None:
        return
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS)
    except OSError:
        return
    with root:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, sub) as k:
                    mid = winreg.QueryValueEx(k, "MatchingDeviceId")[0]
                    size = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
                    if isinstance(size, bytes):
                        size = int.from_bytes(size[:8], "little")
                    yield mid, size
            except (OSError, ValueError):
                continue


# ─── Collectors (each injectable for tests) ────────────────────
def collect_nvidia(run=run_cmd):
    """{'gpus': [...], 'cuda_version': str|None, 'available': bool, 'error': str}."""
    res = {"available": False, "gpus": [], "cuda_version": None, "error": ""}
    rc, out = None, ""
    reason_field = None
    for rf in _NV_REASON_FIELDS + (None,):
        fields = _NV_FIELDS + ([rf] if rf else [])
        rc, out = run(["nvidia-smi", f"--query-gpu={','.join(fields)}",
                       "--format=csv,noheader,nounits"], 20)
        if rc == 0:
            reason_field = rf
            break
        if rc == -1:      # run_cmd: binary missing, timed out, or not runnable
            res["error"] = ("nvidia-smi not found (no NVIDIA driver on this machine)"
                            if "not found" in (out or "").lower() else (out or "")[:200])
            return res
        if "field" not in (out or "").lower():
            break         # a real failure, not an unknown-field rejection
    if rc != 0:
        res["error"] = (out or "nvidia-smi failed").strip()[:200]
        return res

    for line in (out or "").splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) < len(_NV_FIELDS):
            continue
        row = dict(zip(_NV_FIELDS + ([reason_field] if reason_field else []), cells))
        mib = 1024 * 1024
        total, used, free = (_num(row["memory.total"]), _num(row["memory.used"]),
                             _num(row["memory.free"]))
        reasons_raw = row.get(reason_field) if reason_field else None
        reasons = []
        thermal = False
        try:
            mask = int(reasons_raw, 16) if reasons_raw and reasons_raw.startswith("0x") else None
        except ValueError:
            mask = None
        if mask:
            for bit, (key, label) in THROTTLE_BITS.items():
                if mask & bit:
                    reasons.append({"key": key, "label": label})
            thermal = bool(mask & THERMAL_BITS)
        res["gpus"].append({
            "index": int(_num(row["index"]) or 0),
            "name": row["name"],
            "vendor": NVIDIA,
            "vram_total": int(total * mib) if total is not None else None,
            "vram_used": int(used * mib) if used is not None else None,
            "vram_free": int(free * mib) if free is not None else None,
            "util_percent": _num(row["utilization.gpu"]),
            "temp_c": _num(row["temperature.gpu"]),
            "power_w": _num(row["power.draw"]),
            "power_limit_w": _num(row["power.limit"]),
            "driver_version": row["driver_version"],
            "bus_id": row["pci.bus_id"],
            "throttle_reasons": reasons,
            "thermal_throttle": thermal,
            "throttle_mask": reasons_raw if mask is not None else None,
        })
    res["available"] = bool(res["gpus"])

    rc2, header = run(["nvidia-smi"], 20)
    if rc2 == 0:
        m = re.search(r"CUDA(?: UMD)? Version:\s*([\d.]+)", header or "")
        if m:
            res["cuda_version"] = m.group(1)
    return res


def collect_nvidia_processes(run=run_cmd):
    """[{pid, name, vram_bytes|None}] from nvidia-smi. Empty when unavailable."""
    rc, out = run(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
                   "--format=csv,noheader,nounits"], 20)
    if rc != 0:
        return []
    rows = []
    for line in (out or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        used = _num(parts[-1])
        name = ",".join(parts[1:-1]).strip()
        rows.append({"pid": pid, "name": os.path.basename(name) if not name.startswith("[") else "",
                     "vram_bytes": int(used * 1024 * 1024) if used is not None else None})
    return rows


def collect_adapters(ps=run_powershell, reg_reader=None):
    """Every display adapter WMI reports, with real dedicated VRAM where known."""
    raw = ps(_PS_ADAPTERS, 60) or []
    if isinstance(raw, dict):
        raw = [raw] if raw else []
    vram = registry_vram([a.get("pnp") for a in raw if a.get("pnp")], reg_reader)
    out = []
    for a in raw or []:
        name = a.get("name") or "Unknown adapter"
        vendor = _vendor(name, a.get("compat"))
        dedicated = vram.get(a.get("pnp"))
        source = "registry (qwMemorySize)"
        if dedicated is None and a.get("adapter_ram"):
            dedicated = int(a["adapter_ram"])
            source = "WMI AdapterRAM (capped at 4 GB by Windows)"
        if dedicated is None:
            source = "unknown"
        out.append({
            "name": name, "vendor": vendor,
            "kind": _kind(vendor, name, dedicated),
            "vram_total": dedicated, "vram_source": source,
            "driver_version": a.get("driver_version"),
            "driver_date": (a.get("driver_date") or "")[:10] or None,
            "pnp": a.get("pnp"), "status": a.get("status"),
            "error_code": a.get("error_code"),
        })
    return out


def collect_counters(ps=run_powershell):
    """{pid: {'vram_bytes', 'gpu_util', 'engines'}} from Windows GPU counters."""
    raw = ps(_PS_COUNTERS, 60) or {}
    per = {}
    if not isinstance(raw, dict):
        return per, False
    mem = raw.get("mem") or []
    eng = raw.get("eng") or []
    if isinstance(mem, dict):
        mem = [mem]
    if isinstance(eng, dict):
        eng = [eng]
    for row in mem:
        m = _PID_RE.search(row.get("i") or "")
        if not m:
            continue
        pid = int(m.group(1))
        p = per.setdefault(pid, {"vram_bytes": 0, "gpu_util": 0.0, "engines": set()})
        p["vram_bytes"] += int(row.get("v") or 0)
    for row in eng:
        inst = row.get("i") or ""
        m = _PID_RE.search(inst)
        if not m:
            continue
        pid = int(m.group(1))
        p = per.setdefault(pid, {"vram_bytes": 0, "gpu_util": 0.0, "engines": set()})
        p["gpu_util"] += float(row.get("v") or 0)
        t = _ENGTYPE_RE.search(inst)
        if t:
            p["engines"].add(t.group(1).lower())
    for p in per.values():
        p["gpu_util"] = round(p["gpu_util"], 1)
        p["engines"] = sorted(p["engines"])
    return per, bool(mem or eng)


# ─── Caching (adapters rarely change; counters are slow) ───────
_cache_lock = threading.Lock()
_cache = {"adapters": (0.0, None), "counters": (0.0, None)}
ADAPTER_TTL = 60.0
COUNTER_TTL = 5.0


def _cached(key, ttl, fn):
    with _cache_lock:
        ts, val = _cache[key]
        if val is not None and time.time() - ts < ttl:
            return val
    val = fn()
    with _cache_lock:
        _cache[key] = (time.time(), val)
    return val


def clear_cache():
    with _cache_lock:
        for k in _cache:
            _cache[k] = (0.0, None)


# ─── Public API ────────────────────────────────────────────────
def gpu_status(include_processes=False, run=run_cmd, ps=run_powershell,
               reg_reader=None, use_cache=True):
    """Full GPU report. ``include_processes`` adds the slower per-process join."""
    nv = collect_nvidia(run)
    if use_cache and run is run_cmd and ps is run_powershell:
        adapters = _cached("adapters", ADAPTER_TTL, lambda: collect_adapters(ps, reg_reader))
    else:
        adapters = collect_adapters(ps, reg_reader)

    gpus = []
    nv_names = [g["name"].lower() for g in nv["gpus"]]
    for g in nv["gpus"]:
        match = next((a for a in adapters if a["vendor"] == NVIDIA
                      and a["name"].lower() == g["name"].lower()), None)
        gpus.append({**g, "kind": "discrete",
                     "driver_date": match["driver_date"] if match else None,
                     "detail_source": "nvidia-smi",
                     "depth": "Full detail: VRAM used/free, utilisation, temperature, power."})
    for a in adapters:
        if a["vendor"] == VIRTUAL:
            continue
        if a["vendor"] == NVIDIA and a["name"].lower() in nv_names:
            continue
        depth = {
            NVIDIA: "NVIDIA adapter seen by Windows, but nvidia-smi is unavailable — "
                    "only name and total VRAM are known.",
            AMD: "Name and total VRAM from Windows. Live usage, temperature and power "
                 "need AMD's own tools (rocm-smi is not required and is not used).",
            INTEL: "Name and total VRAM from Windows. Live usage and temperature are "
                   "not exposed for this adapter.",
        }.get(a["vendor"], "Name and total VRAM from Windows only.")
        if a["kind"] == "integrated":
            depth += " Integrated GPU: it borrows system RAM, so its 'VRAM' is shared memory."
        gpus.append({
            "index": None, "name": a["name"], "vendor": a["vendor"], "kind": a["kind"],
            "vram_total": a["vram_total"], "vram_used": None, "vram_free": None,
            "vram_source": a["vram_source"], "util_percent": None, "temp_c": None,
            "power_w": None, "power_limit_w": None,
            "driver_version": a["driver_version"], "driver_date": a["driver_date"],
            "throttle_reasons": [], "thermal_throttle": False,
            "detail_source": "WMI", "depth": depth,
        })
    for g in gpus:
        for k in ("vram_total", "vram_used", "vram_free"):
            g[k + "_fmt"] = format_bytes(g[k]) if g.get(k) is not None else "—"

    dedicated = [g for g in gpus if g["kind"] == "discrete"]
    result = {
        "gpus": gpus,
        "has_gpu": bool(gpus),
        "has_dedicated_gpu": bool(dedicated),
        "nvidia_available": nv["available"],
        "nvidia_note": nv["error"],
        "cuda_version": nv["cuda_version"],
        "empty_state": "" if dedicated else EMPTY_STATE,
        "collected_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "read_only": True,
    }
    if include_processes:
        result.update(gpu_processes(nv["available"], run, ps, use_cache))
    return result


def gpu_processes(nvidia_available=True, run=run_cmd, ps=run_powershell, use_cache=True):
    """Per-process GPU memory/utilisation, with its source stated per row."""
    import psutil
    nv_rows = collect_nvidia_processes(run) if nvidia_available else []
    nv_has_numbers = any(r["vram_bytes"] is not None for r in nv_rows)
    if use_cache and run is run_cmd and ps is run_powershell:
        counters, counters_ok = _cached("counters", COUNTER_TTL, lambda: collect_counters(ps))
    else:
        counters, counters_ok = collect_counters(ps)

    pids = {r["pid"] for r in nv_rows} | set(counters)
    rows = []
    for pid in pids:
        nv = next((r for r in nv_rows if r["pid"] == pid), None)
        c = counters.get(pid)
        vram, source = None, "not reported"
        if nv and nv["vram_bytes"] is not None:
            vram, source = nv["vram_bytes"], "nvidia-smi"
        elif c and c["vram_bytes"]:
            vram, source = c["vram_bytes"], "Windows GPU counter"
        name = (nv or {}).get("name") or ""
        cmdline = None
        try:
            p = psutil.Process(pid)
            name = name or p.name()
            try:
                cmdline = p.cmdline()
            except (psutil.Error, OSError):
                cmdline = None
        except (psutil.Error, OSError):
            if not name:
                continue           # exited between the two queries
        is_ai, label = ai_label(name, cmdline)
        rows.append({
            "pid": pid, "name": name, "vram_bytes": vram,
            "vram_fmt": format_bytes(vram) if vram else "—",
            "vram_source": source,
            "gpu_util": c["gpu_util"] if c else None,
            "engines": c["engines"] if c else [],
            # On WDDM, nvidia-smi's "compute apps" list includes every graphics
            # app, so it cannot define compute work. A compute engine in use
            # (or a recognised AI tool) can.
            "compute": bool(c and "compute" in c["engines"]) or is_ai,
            "ai_tool": is_ai, "ai_label": label,
        })
    rows.sort(key=lambda r: (r["vram_bytes"] or 0, r["gpu_util"] or 0), reverse=True)

    if nv_has_numbers:
        note = "Per-process VRAM from nvidia-smi."
    elif counters_ok:
        note = ("Per-process VRAM from Windows' own GPU memory counters (works for "
                "NVIDIA, AMD and Intel). nvidia-smi does not report per-process VRAM "
                "for consumer cards in WDDM mode." if nvidia_available else
                "Per-process VRAM from Windows' own GPU memory counters.")
    else:
        note = ("Per-process VRAM is not available on this machine: nvidia-smi does not "
                "report it here and the Windows GPU counters are missing. Totals per "
                "GPU are still shown above.")
    return {"processes": rows,
            "per_process_vram": {"available": nv_has_numbers or counters_ok,
                                 "source": ("nvidia-smi" if nv_has_numbers else
                                            "Windows GPU counter" if counters_ok else "none"),
                                 "note": note}}


# ─── #3 GPU contention (advisory only) ─────────────────────────
# Image-name stems of everyday apps that use the GPU. Matching is by name
# only; a match is reported ONLY with measured GPU memory or activity.
CONTENDER_APPS = {
    "Browser": ("chrome", "msedge", "firefox", "brave", "opera", "opera_gx",
                "vivaldi", "arc", "msedgewebview2"),
    "Game launcher": ("steam", "steamwebhelper", "epicgameslauncher",
                      "epicwebhelper", "battle.net", "eadesktop", "galaxyclient",
                      "ubisoftconnect", "riotclientservices", "riotclientux",
                      "xboxpcapp", "gamingservices", "playnite.desktopapp"),
    "Video call / chat": ("teams", "ms-teams", "zoom", "slack", "discord",
                          "webex", "skype"),
    "Streaming / capture": ("obs64", "obs32", "obs", "streamlabs", "xsplit.core",
                            "nvidia share", "nvidia overlay", "gamebar",
                            "medal", "action"),
    "Media": ("vlc", "mpc-hc64", "potplayermini64", "spotify", "netflix"),
}
CONTENDER_MIN_VRAM = 64 * 1024 * 1024        # below this, not worth mentioning


def _contender_category(name):
    s = stem(name)
    for cat, stems in CONTENDER_APPS.items():
        if s in stems:
            return cat
    return None


def contention(report):
    """Which non-AI apps share the GPU with compute work, from a
    gpu_status(include_processes=True) report. Advisory only — no action."""
    from core.processes import own_pids
    own = own_pids()           # the app and its own WebView2 are never contenders
    rows = [r for r in (report.get("processes") or []) if r["pid"] not in own]
    measured = (report.get("per_process_vram") or {}).get("available", False)
    compute = [r for r in rows if r.get("compute")]
    by_app = {}
    for r in rows:
        cat = _contender_category(r["name"])
        if not cat:
            continue
        vram, util = r.get("vram_bytes") or 0, r.get("gpu_util") or 0
        if vram < CONTENDER_MIN_VRAM and util <= 0:
            continue               # running, but not measurably on the GPU
        key = stem(r["name"])
        a = by_app.setdefault(key, {"name": r["name"], "category": cat, "pids": [],
                                    "vram_bytes": 0, "gpu_util": 0.0})
        a["pids"].append(r["pid"])
        a["vram_bytes"] += vram
        a["gpu_util"] = round(a["gpu_util"] + util, 1)
    contenders = sorted(by_app.values(), key=lambda a: (a["vram_bytes"], a["gpu_util"]), reverse=True)
    for a in contenders:
        a["vram_fmt"] = format_bytes(a["vram_bytes"]) if a["vram_bytes"] else "—"

    if not report.get("has_gpu"):
        message = report.get("empty_state") or EMPTY_STATE
    elif not measured:
        message = ("Per-process GPU data is not available on this machine, so contention "
                   "cannot be measured.")
    elif not compute:
        message = ("No compute work is on the GPU right now. Run this check while your job "
                   "is running." + (" Apps currently using the GPU are listed for reference."
                                    if contenders else ""))
    elif contenders:
        message = ("These apps are using the GPU alongside your compute work: "
                   + ", ".join(f"{a['name']} ({a['vram_fmt']})" for a in contenders[:6])
                   + ". Closing them frees VRAM and GPU time for the job.")
    else:
        message = "No everyday apps are competing with your compute work for the GPU."
    return {"compute_present": bool(compute),
            "compute_processes": [{"name": r["name"], "pid": r["pid"],
                                   "label": r.get("ai_label") or "compute engine"} for r in compute],
            "contenders": contenders, "measured": measured,
            "message": message, "advisory_only": True}
