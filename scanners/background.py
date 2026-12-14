"""Non-Microsoft background services and scheduled tasks (read-only audit).

An item is offered for disabling only when every check passes. Anything that
is Microsoft's, security, network, audio, graphics, driver or remote-access
related, anything another service depends on, and anything whose publisher
cannot be read is shown for information but NOT offered. When unsure, it is
not offered.
"""
import os
import re

import psutil

from core.appdata import state_get
from core.fileinfo import company_of, resolve_command
from core.state import IS_WINDOWS
from core.util import format_bytes
from scanners.posture import run_powershell

try:
    import winreg
except ImportError:
    winreg = None

PRIOR_KEY = "background_prior"
OWN_TASK_PREFIX = "MTT WindowZen"

# Windows' own services are already excluded by publisher and location. These
# names are refused even if those checks were ever fooled.
CRITICAL_SERVICES = frozenset(n.lower() for n in (
    "wuauserv UsoSvc WaaSMedicSvc BITS CryptSvc TrustedInstaller msiserver WinDefend WdNisSvc Sense "
    "SecurityHealthService wscsvc mpssvc BFE RpcSs RpcEptMapper DcomLaunch LSM SamSs EventLog EventSystem "
    "PlugPlay Power ProfSvc UserManager Schedule SENS Themes Winmgmt W32Time VSS swprv SysMain WSearch "
    "Audiosrv AudioEndpointBuilder Dhcp Dnscache NlaSvc nsi netprofm Netman WlanSvc WwanSvc dot3svc "
    "LanmanServer LanmanWorkstation iphlpsvc WinHttpAutoProxySvc RasMan TermService BthServ bthserv "
    "Spooler ShellHWDetection FontCache gpsvc CoreMessagingRegistrar BrokerInfrastructure SystemEventsBroker "
    "StateRepository AppXSvc ClipSVC sppsvc StorSvc TimeBrokerSvc DeviceInstall DispBrokerDesktopSvc "
    "KeyIso VaultSvc Wcmsvc camsvc tiledatamodelsvc TokenBroker vds EFS BDESVC").split())

_PROTECTED = (
    ("security software", r"antivir|anti-?malware|anti-?virus|security|defend|firewall|endpoint|protect|norton|"
     r"symantec|gendigital|mcafee|trellix|kaspersky|avast|avg tech|avira|bitdefender|\beset\b|sophos|crowdstrike|"
     r"sentinel|malwarebytes|trend ?micro|webroot|f-secure|withsecure|panda|cylance|carbon ?black|palo alto|"
     r"fortinet|forti|zscaler|check ?point|huntress|comodo|emsisoft|\bedr\b|1password|bitwarden|yubi"),
    ("network or VPN component", r"\bvpn|openvpn|wireguard|tailscale|zerotier|nord|express ?vpn|proton|cisco|"
     r"anyconnect|globalprotect|netskope|cloudflare|\bwarp\b|killer|network|wireless|wi-?fi|wlan|ethernet|"
     r"bluetooth|\blan\b|npcap|bonjour|mdns"),
    ("audio component", r"audio|sound|realtek|nahimic|dolby|\bdts\b|waves|sonic|voicemeeter"),
    ("graphics or display component", r"nvidia|\bnv[a-z]*container|nvdisplay|radeon|\bamd\b|advanced micro|"
     r"graphics|display|\bgpu\b|intel"),
    ("driver or hardware component", r"driver|chipset|synaptics|\belan\b|touchpad|touch ?pad|hotkey|fingerprint|"
     r"biometric|goodix|thermal|\bfan\b|firmware|bios|battery|power ?manag|\braid\b|storage|sensor|"
     r"smart ?card|wacom|accessib|lenovo|dell|hewlett|\bhp\b|\basus|acer|msi\b|logitech|corsair"),
    ("backup or disk component", r"backup|veeam|acronis|macrium|carbonite|backblaze|crashplan|encrypt|veracrypt"),
    ("remote-access component", r"teamviewer|anydesk|remote|rustdesk|splashtop|logmein|screenconnect|\bvnc|parsec|"
     r"\brmm\b|ninja|atera|datto|kaseya|intune|manage ?engine"),
    ("virtualization component", r"vmware|virtualbox|hyper-?v|qemu"),
)
_PROTECTED_RE = [(label, re.compile(rx, re.I)) for label, rx in _PROTECTED]


def protected_label(*texts):
    """Which protected group any of these texts belongs to, or ''."""
    joined = " | ".join(t for t in texts if t)
    return next((label for label, rx in _PROTECTED_RE if rx.search(joined)), "")


_UPDATER_RE = re.compile(r"updat|upgrade", re.I)


def caution(*texts):
    """A consequence worth knowing before switching an item off, or ''."""
    if any(_UPDATER_RE.search(t or "") for t in texts):
        return "Updates its app, including security fixes. If you disable it, update that app yourself."
    return ""


def in_windows(path):
    root = os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")) + os.sep
    return os.path.normcase(path or "").startswith(root)


def is_microsoft(company):
    return "microsoft" in (company or "").lower()


def judge(name, display, exe, company):
    """Why this item is not offered for disabling, or ''."""
    if not exe:
        return "its program could not be identified"
    if in_windows(exe) or is_microsoft(company):
        return "part of Windows or published by Microsoft"
    if not company:
        return "its publisher could not be read, so it is left alone"
    label = protected_label(name, display, company, exe)
    return f"{label}, not recommended to disable" if label else ""


# ─── Services ──────────────────────────────────────────────────
_SVC = r"SYSTEM\CurrentControlSet\Services"


def service_registry(name):
    """{start, delayed, depends} straight from the registry, or None."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{_SVC}\\{name}") as k:
            def val(v, default=None):
                try:
                    return winreg.QueryValueEx(k, v)[0]
                except OSError:
                    return default
            return {"start": val("Start"), "delayed": bool(val("DelayedAutostart", 0)),
                    "depends": [str(d).lower() for d in (val("DependOnService") or [])]}
    except (OSError, AttributeError):
        return None


def _services():
    rows = []
    for s in psutil.win_service_iter():
        try:
            info = {"name": s.name(), "display": s.display_name(), "command": s.binpath(),
                    "status": s.status(), "pid": s.pid()}
        except (psutil.Error, OSError):
            continue
        info["reg"] = service_registry(info["name"]) or {}
        rows.append(info)
    return rows


def audit_services(raw=None, company=company_of):
    raw = _services() if raw is None else raw
    needed = {d for s in raw if s["reg"].get("start") in (0, 1, 2) for d in s["reg"].get("depends", [])}
    out = []
    for s in raw:
        exe = resolve_command(s["command"])
        who = company(exe) if exe else ""
        if in_windows(exe) or is_microsoft(who):
            continue                       # not listed: the audit is about installed apps
        start = s["reg"].get("start")
        reason = judge(s["name"], s["display"], exe, who)
        if s["name"].lower() in CRITICAL_SERVICES:
            reason = "critical Windows service"
        elif not reason and s["name"].lower() in needed:
            reason = "another automatic service depends on it"
        elif not reason and start != 2:
            reason = "does not start automatically"
        rss = None
        if s.get("pid"):
            try:
                rss = psutil.Process(s["pid"]).memory_info().rss
            except (psutil.Error, OSError):
                pass
        out.append({
            "key": f"service:{s['name']}", "kind": "service", "name": s["name"], "display": s["display"],
            "publisher": who, "exe": exe, "running": s["status"] == "running",
            "start": {2: "Automatic (delayed)" if s["reg"].get("delayed") else "Automatic",
                      3: "Manual", 4: "Disabled"}.get(start, "Unknown"),
            "delayed": bool(s["reg"].get("delayed")), "memory": rss,
            "memory_fmt": format_bytes(rss) if rss else "", "offer": not reason, "reason": reason,
            "caution": "" if reason else caution(s["name"], s["display"], exe)})
    out.sort(key=lambda r: (not r["offer"], -(r["memory"] or 0), r["display"].lower()))
    return out


# ─── Scheduled tasks ───────────────────────────────────────────
_PS_TASKS = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$rows = @(Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' } | ForEach-Object {
  $i = $_ | Get-ScheduledTaskInfo
  @{ name="$($_.TaskName)"; path="$($_.TaskPath)"; state="$($_.State)"; author="$($_.Author)"
     hidden=[bool]$_.Settings.Hidden
     execute="$(@($_.Actions)[0].Execute)"; arguments="$(@($_.Actions)[0].Arguments)"; actions=@($_.Actions).Count
     triggers=@($_.Triggers | ForEach-Object { $_.CimClass.CimClassName })
     last="$(if ($i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { $i.LastRunTime.ToString('yyyy-MM-dd HH:mm') })"
     next="$(if ($i.NextRunTime) { $i.NextRunTime.ToString('yyyy-MM-dd HH:mm') })" }
})
@{ ok=$true; tasks=$rows } | ConvertTo-Json -Depth 4 -Compress
"""
_TRIGGERS = {"MSFT_TaskLogonTrigger": "at sign-in", "MSFT_TaskBootTrigger": "at startup",
             "MSFT_TaskDailyTrigger": "daily", "MSFT_TaskWeeklyTrigger": "weekly",
             "MSFT_TaskTimeTrigger": "at a set time", "MSFT_TaskIdleTrigger": "when idle",
             "MSFT_TaskEventTrigger": "on an event", "MSFT_TaskRegistrationTrigger": "when registered",
             "MSFT_TaskSessionStateChangeTrigger": "on lock/unlock"}


def audit_tasks(ps=run_powershell, company=company_of):
    """(rows, readable). Rows carry ``logon`` for the Startup Manager."""
    data = ps(_PS_TASKS, 120) or {}
    raw = data.get("tasks") or []
    if isinstance(raw, dict):
        raw = [raw]
    out = []
    for t in raw:
        full = t["path"] + t["name"]
        command = t.get("execute") or ""
        exe = resolve_command(f'"{command}"' if command and '"' not in command else command)
        who = company(exe) if exe else ""
        reason = judge(t["name"], t.get("author", ""), exe, who)
        enabled = t.get("state") != "Disabled"
        if t["name"].startswith(OWN_TASK_PREFIX):
            reason = "created by this app; manage it under Scheduled Maintenance"
        elif not reason and t.get("actions", 1) != 1:
            reason = "runs several programs, so it is left alone"
        elif not reason and not enabled:
            reason = "already disabled"
        kinds = t.get("triggers") or []
        kinds = [kinds] if isinstance(kinds, str) else kinds
        out.append({
            "key": f"task:{full}", "kind": "task", "name": full, "display": t["name"],
            "publisher": who or t.get("author", ""), "exe": exe,
            "command": f"{command} {t.get('arguments') or ''}".strip(), "enabled": enabled,
            "running": t.get("state") == "Running",
            "start": ", ".join(dict.fromkeys(_TRIGGERS.get(k, "other") for k in kinds)) or "on demand",
            "logon": any(k in ("MSFT_TaskLogonTrigger", "MSFT_TaskBootTrigger") for k in kinds),
            "last_run": t.get("last") or "", "next_run": t.get("next") or "",
            "offer": not reason, "reason": reason,
            "caution": "" if reason else caution(t["name"], exe)})
    out.sort(key=lambda r: (not r["offer"], r["display"].lower()))
    return out, bool(data.get("ok"))


NOTE = ("These run in the background and start automatically. Disabling unneeded ones frees memory and "
        "reduces startup load. Nothing is deleted: a service is set to Manual, a task is switched off, and "
        "both can be put back exactly as they were.")


def audit():
    if not IS_WINDOWS:
        return {"services": [], "tasks": [], "note": NOTE, "tasks_ok": False, "disabled": []}
    tasks, ok = audit_tasks()
    return {"services": audit_services(), "tasks": tasks, "tasks_ok": ok, "note": NOTE,
            "disabled": disabled_by_app()}


def disabled_by_app():
    return [dict(v, key=k) for k, v in (state_get(PRIOR_KEY) or {}).items()]
