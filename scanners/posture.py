"""Security posture report — READ ONLY.

Everything here is a SIGNAL TO REVIEW, NOT A CONFIRMED THREAT. The module:

* never changes a setting (no remediation, no "fix" buttons),
* never scans for malware signatures and never quarantines,
* never opens, reads, displays, logs or uploads the CONTENTS of any file —
  the secrets finder matches file NAMES only and reports paths,
* never reads secret registry DATA: for auto-logon it only checks whether a
  DefaultPassword value EXISTS (by name), never its value.

Data comes from read-only PowerShell cmdlets (one batched call), the
registry, and psutil. Anything that needs Administrator and is refused is
reported as "unknown", never guessed.
"""
import os
import re
import json
import socket
import threading
import subprocess
from datetime import datetime, timedelta

import psutil

from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import log_activity
from core.safety import is_excluded_path, is_cloud_placeholder

try:
    import winreg
except ImportError:      # non-Windows dev box
    winreg = None

DISCLAIMER = ("Signals to review, not confirmed threats. This report reads settings "
              "only: it changes nothing, does not scan for malware, and never reads "
              "the contents of your files.")

OK, REVIEW, INFO, UNKNOWN = "ok", "review", "info", "unknown"

SIGNATURE_MAX_AGE_DAYS = 7
UPDATE_MAX_AGE_DAYS = 45


# ─── Collection ────────────────────────────────────────────────
# One PowerShell process for every cmdlet-backed check. Each block is in its
# own try/catch so one refused query (e.g. needs admin) cannot sink the rest.
_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$o = @{}
function Try-Get($name, [scriptblock]$sb) {
  try { $o[$name] = & $sb } catch { $o[$name] = @{ error = $_.Exception.Message } }
}
Try-Get 'defender' { Get-MpComputerStatus | Select-Object AMServiceEnabled, AntivirusEnabled,
    RealTimeProtectionEnabled, AntivirusSignatureAge,
    @{n='AntivirusSignatureLastUpdated';e={$_.AntivirusSignatureLastUpdated.ToString('s')}} }
Try-Get 'firewall' { @(Get-NetFirewallProfile | Select-Object Name, Enabled) }
Try-Get 'bitlocker' {
  $sh = New-Object -ComObject Shell.Application
  @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
    @{ drive = $_.DeviceID; protection = $sh.NameSpace($_.DeviceID + '\').Self.ExtendedProperty('System.Volume.BitLockerProtection') } })
}
Try-Get 'last_update' { (Get-HotFix | Where-Object InstalledOn | Sort-Object InstalledOn -Descending |
    Select-Object -First 1 | ForEach-Object { @{ id = $_.HotFixID; date = $_.InstalledOn.ToString('s') } }) }
Try-Get 'users' { @(Get-LocalUser | Select-Object Name, Enabled, PasswordRequired,
    @{n='SID';e={$_.SID.Value}}) }
Try-Get 'admins' {
  try { @(Get-LocalGroupMember -SID 'S-1-5-32-544' | ForEach-Object { $_.Name }) }
  catch {
    $g = (New-Object System.Security.Principal.SecurityIdentifier('S-1-5-32-544')).Translate([System.Security.Principal.NTAccount]).Value.Split('\')[1]
    @(([ADSI]"WinNT://./$g,group").Invoke('Members') | ForEach-Object { $_.GetType().InvokeMember('Name','GetProperty',$null,$_,$null) })
  }
}
Try-Get 'winlogon_names' { @((Get-Item 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon').Property) }
Try-Get 'smb1' { (Get-SmbServerConfiguration).EnableSMB1Protocol }
Try-Get 'shares' { @(Get-CimInstance Win32_Share | Select-Object Name, Path, Type) }
Try-Get 'tasks' { @(Get-ScheduledTask | Where-Object State -ne 'Disabled' | ForEach-Object {
    $t = $_; $t.Actions | Where-Object { $_.Execute } | ForEach-Object {
      @{ path = $t.TaskPath; name = $t.TaskName; execute = $_.Execute; state = "$($t.State)" } } }) }
$o | ConvertTo-Json -Depth 5 -Compress
"""


def run_powershell(script=_PS_SCRIPT, timeout=120):
    if not IS_WINDOWS:
        return {}
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", script],
            capture_output=True, text=True, timeout=timeout,
            creationflags=_WIN_NO_WINDOW)
        return json.loads(proc.stdout or "{}")
    except Exception as e:
        log_activity(f"Security posture: PowerShell query failed: {e}", "WARN")
        return {}


def _reg(hive, path, name):
    """A non-secret registry value, or None."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(hive, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def collect_registry():
    if winreg is None:
        return {}
    HKLM = winreg.HKEY_LOCAL_MACHINE
    pol = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
    return {
        "uac_enable_lua": _reg(HKLM, pol, "EnableLUA"),
        "uac_consent_admin": _reg(HKLM, pol, "ConsentPromptBehaviorAdmin"),
        "uac_secure_desktop": _reg(HKLM, pol, "PromptOnSecureDesktop"),
        "smartscreen_policy": _reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\System",
                                   "EnableSmartScreen"),
        "smartscreen_explorer": _reg(HKLM, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer",
                                     "SmartScreenEnabled"),
        "au_no_auto_update": _reg(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
                                  "NoAutoUpdate"),
        "wuauserv_start": _reg(HKLM, r"SYSTEM\CurrentControlSet\Services\wuauserv", "Start"),
        # AutoAdminLogon is a "0"/"1" flag, not a secret.
        "auto_admin_logon": _reg(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon",
                                 "AutoAdminLogon"),
        "rdp_deny": _reg(HKLM, r"SYSTEM\CurrentControlSet\Control\Terminal Server",
                         "fDenyTSConnections"),
        "rdp_nla": _reg(HKLM, r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp",
                        "UserAuthentication"),
        "smb1_server_reg": _reg(HKLM, r"SYSTEM\CurrentControlSet\Services\LanmanServer\Parameters",
                                "SMB1"),
        "smb1_client_start": _reg(HKLM, r"SYSTEM\CurrentControlSet\Services\mrxsmb10", "Start"),
    }


def collect_listeners():
    """Listening TCP/UDP sockets with the owning process name."""
    out, seen = [], set()
    try:
        conns = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError):
        return out
    for c in conns:
        is_tcp = c.type == socket.SOCK_STREAM
        if is_tcp and c.status != psutil.CONN_LISTEN:
            continue
        if not is_tcp and c.raddr:
            continue
        if not c.laddr:
            continue
        key = (c.laddr.ip, c.laddr.port, is_tcp, c.pid)
        if key in seen:
            continue
        seen.add(key)
        name = ""
        if c.pid:
            try:
                name = psutil.Process(c.pid).name()
            except (psutil.Error, OSError):
                name = ""
        ip = c.laddr.ip
        out.append({"proto": "TCP" if is_tcp else "UDP", "address": ip, "port": c.laddr.port,
                    "pid": c.pid, "process": name,
                    "scope": "local only" if ip in ("127.0.0.1", "::1") else "all/network"})
    return group_udp(out)


def group_udp(rows):
    """Keep every TCP listener; fold UDP sockets into one row per process+scope.
    Some apps hold thousands of UDP sockets, which would bury the TCP rows."""
    tcp = [r for r in rows if r["proto"] == "TCP"]
    groups = {}
    for r in rows:
        if r["proto"] != "UDP":
            continue
        g = groups.setdefault((r["process"], r["pid"], r["scope"]),
                              {**r, "ports": [], "count": 0})
        g["count"] += 1
        g["ports"].append(r["port"])
    udp = []
    for g in groups.values():
        g["ports"].sort()
        g["port"] = g["ports"][0]
        if g["count"] > 1:
            g["address"] = f"{g['count']} sockets"
        udp.append(g)
    tcp.sort(key=lambda r: r["port"])
    udp.sort(key=lambda r: (-r["count"], r["port"]))
    for r in tcp:
        r["count"] = 1
    return tcp + udp


def _run_key_items():
    items = []
    if winreg is None:
        return items
    keys = [
        (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"),
        (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce"),
        (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"),
        (winreg.HKEY_CURRENT_USER, "HKCU", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"),
        (winreg.HKEY_CURRENT_USER, "HKCU", r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce"),
    ]
    for hive, label, path in keys:
        try:
            with winreg.OpenKey(hive, path) as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    name, value, _ = winreg.EnumValue(k, i)
                    items.append({"source": f"{label}\\...\\{path.split(chr(92))[-1]}",
                                  "name": name, "command": str(value)})
        except OSError:
            continue
    return items


def _startup_folder_items():
    """Names only — .lnk files are not opened to resolve their targets."""
    folders = [
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
        os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                     r"Microsoft\Windows\Start Menu\Programs\StartUp"),
    ]
    items = []
    for f in folders:
        try:
            for name in os.listdir(f):
                if name.lower() != "desktop.ini":
                    items.append({"source": "Startup folder", "name": name,
                                  "command": os.path.join(f, name)})
        except OSError:
            continue
    return items


# ─── Evaluation (pure — testable with fake input) ──────────────
def _sig(area, check, status, detail):
    return {"area": area, "check": check, "status": status, "detail": detail}


_EXE_RE = re.compile(r'^\s*"([^"]+)"|^\s*(\S+)')


def executable_of(command):
    m = _EXE_RE.match(command or "")
    if not m:
        return ""
    return os.path.expandvars(m.group(1) or m.group(2))


def location_class(exe_path):
    """Where an autostart executable lives. A description, not a verdict."""
    p = os.path.normcase(exe_path or "")
    if not p:
        return "unknown"
    if not os.path.isabs(p):
        return "on PATH / relative"
    sysroot = os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows"))
    pf = [os.path.normcase(os.environ.get(v, "")) for v in ("ProgramFiles", "ProgramFiles(x86)")]
    if p.startswith(sysroot + os.sep):
        return "Windows"
    if any(x and p.startswith(x + os.sep) for x in pf):
        return "Program Files"
    user_writable = [os.environ.get(v, "") for v in ("TEMP", "TMP", "APPDATA", "LOCALAPPDATA")]
    user_writable += [os.path.join(os.path.expanduser("~"), "Downloads"),
                      os.environ.get("PUBLIC", r"C:\Users\Public")]
    for root in user_writable:
        r = os.path.normcase(root)
        if r and (p == r or p.startswith(r + os.sep)):
            return "user-writable folder"
    if p.startswith(os.path.normcase(os.environ.get("ProgramData", r"C:\ProgramData")) + os.sep):
        return "ProgramData"
    return "other"


UNUSUAL_LOCATIONS = {"user-writable folder", "ProgramData", "other", "unknown"}


def evaluate(ps, reg, listeners, autoruns, now=None):
    now = now or datetime.now()
    sig = []
    err = lambda block: isinstance(block, dict) and "error" in block

    # ── Windows security ──
    d = ps.get("defender")
    if not d or err(d):
        sig.append(_sig("Windows security", "Microsoft Defender", UNKNOWN,
                        "Could not read Defender status (a third-party antivirus may be "
                        "managing protection)."))
    else:
        on = d.get("AntivirusEnabled") and d.get("RealTimeProtectionEnabled")
        sig.append(_sig("Windows security", "Microsoft Defender real-time protection",
                        OK if on else REVIEW,
                        "On." if on else "Antivirus or real-time protection is off."))
        age = d.get("AntivirusSignatureAge")
        if age is not None:
            sig.append(_sig("Windows security", "Defender signatures up to date",
                            OK if int(age) <= SIGNATURE_MAX_AGE_DAYS else REVIEW,
                            f"Last updated {d.get('AntivirusSignatureLastUpdated', '?')} "
                            f"({age} day(s) ago)."))

    fw = ps.get("firewall")
    if not fw or err(fw):
        sig.append(_sig("Windows security", "Firewall", UNKNOWN, "Could not read firewall profiles."))
    else:
        for prof in (fw if isinstance(fw, list) else [fw]):
            enabled = prof.get("Enabled") in (True, 1, "True")
            sig.append(_sig("Windows security", f"Firewall — {prof.get('Name')} profile",
                            OK if enabled else REVIEW, "Enabled." if enabled else "Disabled."))

    bl = ps.get("bitlocker")
    names = {1: "On", 2: "Off", 3: "Encrypting", 4: "Decrypting", 5: "Suspended",
             6: "On (locked)"}
    if not bl or err(bl):
        sig.append(_sig("Windows security", "BitLocker", UNKNOWN, "Could not read BitLocker status."))
    else:
        for v in (bl if isinstance(bl, list) else [bl]):
            prot = v.get("protection")
            text = names.get(prot, "Not available on this edition/drive")
            sig.append(_sig("Windows security", f"BitLocker — {v.get('drive')}",
                            OK if prot in (1, 3, 6) else (REVIEW if prot in (2, 4, 5) else INFO),
                            text + "."))

    lua = reg.get("uac_enable_lua")
    consent = reg.get("uac_consent_admin")
    if lua is None:
        sig.append(_sig("Windows security", "User Account Control", UNKNOWN, "Not readable."))
    elif lua == 0:
        sig.append(_sig("Windows security", "User Account Control", REVIEW, "UAC is disabled."))
    else:
        level = {0: "Never notify", 1: "Always notify (credentials)", 2: "Always notify",
                 5: "Notify for app changes (default)"}.get(consent, f"custom ({consent})")
        weak = consent == 0 or reg.get("uac_secure_desktop") == 0
        sig.append(_sig("Windows security", "User Account Control", REVIEW if weak else OK,
                        f"On — {level}"
                        + ("; prompts not on the secure desktop" if reg.get("uac_secure_desktop") == 0 else "")
                        + "."))

    pol, exp = reg.get("smartscreen_policy"), reg.get("smartscreen_explorer")
    off = pol == 0 or (isinstance(exp, str) and exp.lower() == "off")
    sig.append(_sig("Windows security", "SmartScreen", REVIEW if off else OK,
                    "Turned off." if off else "On (Windows default or policy)."))

    lu = ps.get("last_update")
    if not lu or err(lu):
        sig.append(_sig("Windows security", "Windows Update current", UNKNOWN,
                        "No update install date found."))
    else:
        try:
            when = datetime.fromisoformat(str(lu.get("date"))[:19])
            days = (now - when).days
            sig.append(_sig("Windows security", "Windows Update current",
                            OK if days <= UPDATE_MAX_AGE_DAYS else REVIEW,
                            f"Last update {lu.get('id', '')} installed {when:%Y-%m-%d} ({days} days ago)."))
        except ValueError:
            sig.append(_sig("Windows security", "Windows Update current", UNKNOWN, "Unreadable date."))

    au_off = reg.get("au_no_auto_update") == 1 or reg.get("wuauserv_start") == 4
    sig.append(_sig("Windows security", "Automatic updates", REVIEW if au_off else OK,
                    "Disabled by policy or service." if au_off else "On."))

    # ── Accounts ──
    users = ps.get("users")
    if users and not err(users):
        users = users if isinstance(users, list) else [users]
        nopw = [u["Name"] for u in users if u.get("Enabled") and u.get("PasswordRequired") is False]
        sig.append(_sig("Accounts", "Enabled accounts that may have a blank password",
                        REVIEW if nopw else OK,
                        ("Password not required for: " + ", ".join(nopw)) if nopw
                        else "Every enabled account requires a password."))
        guest = [u for u in users if str(u.get("SID", "")).endswith("-501")]
        g_on = bool(guest and guest[0].get("Enabled"))
        sig.append(_sig("Accounts", "Guest account", REVIEW if g_on else OK,
                        "Enabled." if g_on else "Disabled."))
    else:
        sig.append(_sig("Accounts", "Local accounts", UNKNOWN, "Could not list local accounts."))

    auto = str(reg.get("auto_admin_logon") or "0") == "1"
    names_ = ps.get("winlogon_names") or []
    stored = isinstance(names_, list) and "DefaultPassword" in names_
    sig.append(_sig("Accounts", "Automatic sign-in", REVIEW if auto else OK,
                    ("On" + (" — a sign-in password is stored in the registry" if stored else "")
                     + ".") if auto else "Off."))

    admins = ps.get("admins")
    if admins and not err(admins):
        admins = admins if isinstance(admins, list) else [admins]
        sig.append(_sig("Accounts", "Administrators group members", INFO,
                        f"{len(admins)} member(s): " + ", ".join(map(str, admins))))
    else:
        sig.append(_sig("Accounts", "Administrators group members", UNKNOWN, "Not readable."))

    rdp_on = reg.get("rdp_deny") == 0
    rdp_listen = [l for l in listeners if l["port"] == 3389 and l["proto"] == "TCP"]
    exposed = any(l["scope"] != "local only" for l in rdp_listen)
    sig.append(_sig("Accounts", "Remote Desktop",
                    REVIEW if (rdp_on and exposed) else (INFO if rdp_on else OK),
                    ("Enabled" + (", listening on the network (port 3389)" if exposed else "")
                     + ("" if reg.get("rdp_nla") != 0 else ", Network Level Authentication OFF")
                     + ".") if rdp_on else "Disabled."))

    # ── Network exposure ──
    net_tcp = [l for l in listeners if l["scope"] != "local only" and l["proto"] == "TCP"]
    net_udp = sum(l.get("count", 1) for l in listeners
                  if l["scope"] != "local only" and l["proto"] == "UDP")
    sig.append(_sig("Network exposure", "Listening ports reachable from the network", INFO,
                    f"{len(net_tcp)} TCP port(s) listen on network interfaces; "
                    f"{net_udp} UDP socket(s) are open. See the table below."))
    smb1 = ps.get("smb1")
    if isinstance(smb1, bool):
        smb1_on = smb1
    else:
        smb1_on = reg.get("smb1_server_reg") not in (None, 0) or \
            reg.get("smb1_client_start") not in (None, 4)
    sig.append(_sig("Network exposure", "SMBv1", REVIEW if smb1_on else OK,
                    "Enabled — an obsolete protocol." if smb1_on else "Disabled."))
    shares = ps.get("shares")
    if shares and not err(shares):
        shares = shares if isinstance(shares, list) else [shares]
        user = [s for s in shares if not str(s.get("Name", "")).endswith("$")]
        sig.append(_sig("Network exposure", "Shared folders", REVIEW if user else OK,
                        ("Shared: " + ", ".join(f"{s['Name']} ({s.get('Path') or '-'})" for s in user))
                        if user else "Only the default administrative shares."))
    else:
        sig.append(_sig("Network exposure", "Shared folders", UNKNOWN, "Not readable."))

    # ── Startup / persistence ──
    unusual = [a for a in autoruns if a["location"] in UNUSUAL_LOCATIONS]
    sig.append(_sig("Startup & persistence", "Autostart entries outside Windows/Program Files",
                    REVIEW if unusual else OK,
                    f"{len(unusual)} of {len(autoruns)} start from another location. "
                    f"Many are legitimate (per-user installs); review the list."))
    return sig


def build_autoruns(ps):
    rows = []
    for item in _run_key_items() + _startup_folder_items():
        exe = executable_of(item["command"])
        rows.append({**item, "kind": "boot", "executable": exe, "location": location_class(exe)})
    tasks = ps.get("tasks")
    if tasks and not (isinstance(tasks, dict) and "error" in tasks):
        for t in (tasks if isinstance(tasks, list) else [tasks]):
            exe = os.path.expandvars(str(t.get("execute", "")).strip('"'))
            loc = location_class(exe)
            if loc in ("Windows",) and str(t.get("path", "")).startswith("\\Microsoft\\"):
                continue                 # stock Windows tasks — thousands of rows of noise
            rows.append({"kind": "scheduled task", "source": t.get("path", ""),
                         "name": t.get("name", ""), "command": t.get("execute", ""),
                         "executable": exe, "location": loc})
    rows.sort(key=lambda r: (r["location"] not in UNUSUAL_LOCATIONS, r["kind"], r["name"].lower()))
    return rows


posture_results = {"status": "idle", "disclaimer": DISCLAIMER}
_lock = threading.Lock()


def scan_posture():
    log_activity("Security posture report started (read-only)", "TASK")
    ps = run_powershell()
    reg = collect_registry()
    listeners = collect_listeners()
    autoruns = build_autoruns(ps)
    signals = evaluate(ps, reg, listeners, autoruns)
    counts = {s: sum(1 for x in signals if x["status"] == s) for s in (OK, REVIEW, INFO, UNKNOWN)}
    with _lock:
        posture_results.clear()
        posture_results.update({
            "status": "complete", "disclaimer": DISCLAIMER, "signals": signals,
            "counts": counts, "listeners": listeners, "autoruns": autoruns,
            "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "platform_supported": IS_WINDOWS, "read_only": True,
        })
    log_activity(f"Security posture report complete — {counts[REVIEW]} signal(s) to review",
                 "SUCCESS")
    return dict(posture_results)


# ─── Unencrypted-secrets finder (PATH ONLY) ────────────────────
# Matched on the FILE NAME alone. Files are never opened: no content is
# read, matched, displayed, logged or uploaded.
SECRET_EXACT_NAMES = {
    ".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    ".git-credentials", ".netrc", "_netrc", ".pgpass", ".pypirc", ".npmrc",
    ".dockercfg", "credentials", "credentials.json", "credentials.xml",
    "secrets.json", "secrets.yaml", "secrets.yml", "web.config", "wp-config.php",
    "keystore.jks", "filezilla.xml", "sitemanager.xml", "recentservers.xml",
}
SECRET_EXTS = {".pem", ".ppk", ".pfx", ".p12", ".key", ".kdbx", ".ovpn", ".rdp"}
SECRET_NAME_RE = re.compile(r"(passw(or)?d|credential|secret)", re.I)
SECRET_ENV_RE = re.compile(r"^\.env(\.[\w-]+)?$", re.I)
_SKIP_DIRS = {"node_modules", ".git", "$recycle.bin", "system volume information",
              "__pycache__", ".venv", "venv", "site-packages"}
MAX_SECRET_RESULTS = 2000


def secret_reason(name):
    low = name.lower()
    if SECRET_ENV_RE.match(low):
        return ".env file"
    if low in SECRET_EXACT_NAMES:
        return "known credential/key file name"
    ext = os.path.splitext(low)[1]
    if ext in SECRET_EXTS:
        return f"{ext} key/credential file type"
    if SECRET_NAME_RE.search(low) and ext not in (".exe", ".dll", ".lnk", ".png", ".jpg",
                                                   ".svg", ".ico", ".py", ".js", ".ts",
                                                   ".cs", ".java", ".go", ".html", ".css"):
        return "name mentions password/credential/secret"
    return ""


def find_secret_files(roots):
    """Paths whose NAME suggests an unencrypted secret. Never opens a file."""
    found, skipped = [], []
    for root in roots or []:
        excluded, reason = is_excluded_path(root)
        if excluded or not os.path.isdir(root):
            skipped.append({"path": root, "reason": reason or "not a directory"})
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS
                           and not is_excluded_path(os.path.join(dirpath, d))[0]]
            for name in filenames:
                why = secret_reason(name)
                if not why:
                    continue
                fp = os.path.join(dirpath, name)
                try:
                    st = os.stat(fp, follow_symlinks=False)   # metadata only
                except OSError:
                    continue
                found.append({"path": fp, "name": name, "reason": why,
                              "online_only": is_cloud_placeholder(st),
                              "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")})
                if len(found) >= MAX_SECRET_RESULTS:
                    return {"files": found, "skipped_roots": skipped, "truncated": True}
    return {"files": found, "skipped_roots": skipped, "truncated": False}
