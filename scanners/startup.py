"""Everything that starts with Windows, from every ordinary source (read-only).

Sources: the Run keys (this user, all users, 32-bit), RunOnce, both Startup
folders and sign-in/boot scheduled tasks. What may be switched off is decided
by the same conservative checks as the background audit: Microsoft, Windows,
security, network, audio, graphics and driver items, and anything that cannot
be identified, are shown but not offered.

Impact is Windows' own last measurement, the data behind Task Manager's
Startup tab. Reading it needs administrator rights, and Windows does not
measure every item. Without it the impact is "Not measured", never a guess.
"""
import json
import os
import subprocess
import xml.etree.ElementTree as ET

from core import startup
from core.appdata import is_elevated
from core.fileinfo import company_of, resolve_command
from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from scanners import background

try:
    import winreg
except ImportError:
    winreg = None

SOURCES = {
    "HKCU": "This user (registry)", "HKLM": "All users (registry)", "HKLM32": "All users (registry, 32-bit)",
    "StartupUser": "This user (Startup folder)", "StartupCommon": "All users (Startup folder)",
    "Task": "Scheduled task at sign-in or startup", "RunOnce": "Runs once, then removes itself",
}
RUN_SOURCES = ("HKCU", "HKLM", "HKLM32")
FOLDER_SOURCES = ("StartupUser", "StartupCommon")
ADMIN_SOURCES = ("HKLM", "HKLM32", "StartupCommon")


# ─── Windows' own impact measurements ──────────────────────────
def impact_level(cpu_us, disk_bytes):
    """The thresholds Microsoft documents for Task Manager's Startup tab."""
    if cpu_us > 1_000_000 or disk_bytes > 3 * 1024 * 1024:
        return "High"
    if cpu_us >= 300_000 or disk_bytes >= 300 * 1024:
        return "Medium"
    return "Low"


def parse_startup_info(data):
    """{normalized exe path: level} from one StartupInfo XML document."""
    out = {}
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return out
    for p in root.iter():
        if p.tag.rsplit("}", 1)[-1] != "Process" or not p.get("Name"):
            continue
        use = {}
        for child in p:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag in ("CpuUsage", "DiskUsage") and (child.text or "").strip().isdigit():
                use[tag] = int(child.text)
        if len(use) == 2:
            key = os.path.normcase(p.get("Name"))
            cpu, disk = out.get(key, (0, 0))
            out[key] = (cpu + use["CpuUsage"], disk + use["DiskUsage"])
    return {k: impact_level(*v) for k, v in out.items()}


def measured_impact(folder=None):
    folder = folder or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WDI\LogFiles\StartupInfo")
    try:
        files = [e.path for e in os.scandir(folder) if e.name.lower().endswith(".xml")]
        with open(max(files, key=os.path.getmtime), "rb") as f:
            return parse_startup_info(f.read())
    except (OSError, ValueError):
        return {}


# ─── Sources ───────────────────────────────────────────────────
def _run_values(hive, path):
    out = []
    try:
        with winreg.OpenKey(hive, path) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, value, _t = winreg.EnumValue(k, i)
                if name and isinstance(value, str) and value.strip():
                    out.append((name, value))
    except OSError:
        pass
    return out


def run_key_items():
    items = []
    for source in RUN_SOURCES:
        hive, path, _approved = startup.location(winreg, source)
        approved = startup.read_approved_states(winreg, source)
        items += [{"name": n, "path": v, "hive": source, "enabled": approved.get(n, True)}
                  for n, v in _run_values(hive, path)]
    return items


def run_once_items():
    return [{"name": n, "path": v, "hive": "RunOnce", "enabled": True}
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
            for n, v in _run_values(hive, startup.RUN_PATH + "Once")]


def startup_folder(source):
    base = os.environ.get("APPDATA" if source == "StartupUser" else "ProgramData", "")
    return os.path.join(base, r"Microsoft\Windows\Start Menu\Programs\Startup")


def shortcut_targets(paths):
    """{path: target} for .lnk files, read by the Windows shell."""
    if not paths:
        return {}
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $s=New-Object -ComObject WScript.Shell; "
              "$o=@{}; foreach($p in ($env:WZ_LNK | ConvertFrom-Json)){ $o[$p]=\"$($s.CreateShortcut($p).TargetPath)\" }; "
              "$o | ConvertTo-Json -Compress")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                           timeout=30, env={**os.environ, "WZ_LNK": json.dumps(list(paths))},
                           creationflags=_WIN_NO_WINDOW)
        return json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def folder_items(folders=None, holding=startup.holding_dir, targets=shortcut_targets, approved=None):
    folders = folders or {s: startup_folder(s) for s in FOLDER_SOURCES}
    items = []
    for source, folder in folders.items():
        flags = startup.read_approved_states(winreg, source) if approved is None else approved
        for where, parked in ((folder, False), (holding(source), True)):
            try:
                names = [e.name for e in os.scandir(where) if e.is_file() and e.name.lower() != "desktop.ini"]
            except OSError:
                continue
            items += [{"name": n, "path": os.path.join(where, n), "hive": source, "parked": parked,
                       "enabled": not parked and flags.get(n, True)} for n in names]
    resolved = targets([i["path"] for i in items if i["path"].lower().endswith(".lnk")])
    for i in items:
        i["target"] = resolved.get(i["path"]) or i["path"]
    return items


def task_items():
    rows, _ok = background.audit_tasks()
    return [{"name": r["name"], "display": r["display"], "path": r["command"], "hive": "Task",
             "enabled": r["enabled"], "publisher": r["publisher"], "exe": r["exe"], "reason": r["reason"]}
            for r in rows if r["logon"]]


# ─── The list ──────────────────────────────────────────────────
def describe(item, company=company_of, impact=None, elevated=None, ours=()):
    """Add publisher, impact and whether the app may switch it."""
    elevated = is_elevated() if elevated is None else elevated
    in_folder = item["hive"] in FOLDER_SOURCES
    caution = background.caution(item["name"])
    out = {"display": os.path.splitext(item["name"])[0] if in_folder else item["name"], **item}
    if item["hive"] == "Task":
        reason = item["reason"]
        if not item["enabled"]:
            reason = "" if f"task:{item['name']}" in ours else "it was disabled outside this app"
    else:
        out["exe"] = resolve_command(f'"{item["target"]}"' if in_folder else item["path"])
        out["publisher"] = company(out["exe"]) if out["exe"] else ""
        reason = background.judge(item["name"], "", out["exe"], out["publisher"])
        if item["hive"] == "RunOnce":
            reason = "it runs once and then removes itself"
        elif not item["enabled"] and reason:
            # Switching an item back on is always allowed, but say it is one-way.
            caution = (f"If you switch it on, this app will not offer to switch it off again ({reason}). "
                       "The undo log or Task Manager still can.")
            reason = ""
    needs_admin = item["hive"] in ADMIN_SOURCES and not elevated
    out.update(source=SOURCES[item["hive"]], system=bool(reason), needs_admin=needs_admin,
               reason=reason or ("requires administrator rights" if needs_admin else ""),
               can_toggle=not reason and not needs_admin,
               caution="" if reason else caution,
               impact=(impact or {}).get(os.path.normcase(out.get("exe") or ""), "Not measured"))
    return out


def list_items(sources=None):
    """Every startup item, or only those of ``sources``."""
    if not IS_WINDOWS:
        return []
    wanted = sources or tuple(SOURCES)
    raw = []
    if set(wanted) & set(RUN_SOURCES):
        raw += run_key_items()
    if set(wanted) & set(FOLDER_SOURCES):
        raw += folder_items()
    if "Task" in wanted:
        raw += task_items()
    if "RunOnce" in wanted:
        raw += run_once_items()
    impact, elevated = measured_impact(), is_elevated()
    ours = {d["key"] for d in background.disabled_by_app()}
    rows = [describe(i, impact=impact, elevated=elevated, ours=ours) for i in raw if i["hive"] in wanted]
    rows.sort(key=lambda r: (r["system"], r["display"].lower()))
    return rows
