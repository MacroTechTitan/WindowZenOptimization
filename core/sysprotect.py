"""System Protection helper (v1.7 #5a).

When Windows refuses to make a restore point, say WHY and offer the one
step that fixes it, instead of a generic failure:

* protection_off — System Protection is off for the system drive. Offer
  "Turn on System Protection": Windows' own Enable-ComputerRestore for that
  drive, run elevated (UAC). Then the caller retries the restore point.
* not_admin      — WindowZen is not elevated, and Windows only makes restore
  points for elevated apps. Offer "Restart WindowZen as administrator".
* recent_exists  — Windows made one in the last 24 hours and allows one a
  day. That recent point covers this change; continuing is fine.
* policy         — an administrator policy turned System Restore off. Say
  so; WindowZen does not override policies.
* unknown        — Windows' own message, unedited.

THIS MODULE NEVER TURNS SYSTEM PROTECTION OFF AND NEVER DELETES A RESTORE
POINT. WindowZen relies on restore points for its own safety model. The only
change it can make is turning protection ON, after the user asks.
"""
import ctypes
import os
import re
import sys
import threading
from ctypes import wintypes

from core.appdata import is_elevated
from core.state import IS_WINDOWS
from core.util import log_activity

# The one script this module runs elevated. It only ever enables.
ENABLE_SCRIPT = "Enable-ComputerRestore -Drive '{drive}\\' -ErrorAction Stop"
_SR_CLIENT = "{09F7EDC5-294E-4180-AF6A-FB0E6A0E9513}"     # System Restore's entry under SPP\Clients

_lock = threading.Lock()
_last = {}                       # the most recent failed attempt: {reason, detail}


def system_drive():
    return os.environ.get("SystemDrive", "C:").rstrip("\\")


def _reg(path, name, hive=None):
    if not IS_WINDOWS:
        return None
    import winreg
    try:
        with winreg.OpenKey(hive or winreg.HKEY_LOCAL_MACHINE, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def policy_disabled():
    """True when a Group Policy turned System Restore off."""
    v = _reg(r"SOFTWARE\Policies\Microsoft\Windows NT\SystemRestore", "DisableSR")
    return v == 1


def protection_on(drive=None, reg=_reg):
    """True / False / None (could not tell) for System Protection on ``drive``.

    Elevated: SPP\\Clients lists each protected volume, like
    '\\\\?\\Volume{...}\\:(C%3A)'. Not elevated, that key is unreadable, so
    fall back to RPSessionInterval, which Windows sets to 0 when protection
    is off on every drive.
    """
    drive = (drive or system_drive()).rstrip("\\").upper()
    clients = reg(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\SPP\Clients", _SR_CLIENT)
    if isinstance(clients, (list, tuple)):
        tag = f"({drive[0]}%3A)"
        return any(tag in str(entry).upper() for entry in clients)
    interval = reg(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore", "RPSessionInterval")
    if interval == 0:
        return False
    return None


_RECENT = re.compile(r"1440|already been created|within the past", re.I)
_DENIED = re.compile(r"access is denied|access denied|requires elevation|administrator", re.I)
_OFF = re.compile(r"system restore is (turned off|disabled)|service cannot be started|is disabled", re.I)


def diagnose(output="", rc=None, elevated=None, protected=None, policy=None):
    """Classify a failed Checkpoint-Computer. Locale-independent signals
    (exit code 3 = the frequency warning, elevation, registry) come first;
    Windows' English wording is only a fallback."""
    elevated = is_elevated() if elevated is None else elevated
    protected = protection_on() if protected is None else protected
    policy = policy_disabled() if policy is None else policy
    text = output or ""
    if policy:
        reason = "policy"
    elif rc == 3 or _RECENT.search(text):
        reason = "recent_exists"
    elif protected is False or (protected is None and _OFF.search(text)):
        reason = "protection_off"
    elif not elevated or _DENIED.search(text):
        reason = "not_admin"
    else:
        reason = "unknown"
    return {"reason": reason, "elevated": bool(elevated), "protection_on": protected, "policy": bool(policy),
            "drive": system_drive(), "can_enable": reason == "protection_off" or protected is False,
            "can_relaunch": not elevated and reason != "policy"}


def message(diag, detail=""):
    drive = diag["drive"]
    msg = {
        "protection_off": (f"System Protection is turned off for {drive}, so Windows cannot make a restore point. "
                           "Turn it on (Windows asks for administrator permission), then the restore point is "
                           "tried again."),
        "not_admin": ("Windows only makes restore points for apps running as administrator, and WindowZen is not "
                      "running as administrator now. Restart WindowZen as administrator, then try again."),
        "recent_exists": ("Windows already made a restore point in the last 24 hours and makes at most one a day, "
                          "so it did not make another. That recent restore point already covers this change: "
                          "continuing is fine."),
        "policy": ("System Restore is turned off by a policy on this PC (set by an administrator or your "
                   "organization). WindowZen does not change that policy."),
    }.get(diag["reason"], f"Windows did not make a restore point: {detail or 'no reason was given'}.")
    if diag["reason"] == "protection_off" and not diag["elevated"]:
        msg += " Restore points also need WindowZen to run as administrator."
    return msg


def remember(diag, detail=""):
    with _lock:
        _last.clear()
        _last.update(reason=diag["reason"], detail=detail)


def clear():
    with _lock:
        _last.clear()


def status():
    """Live state for the UI, plus the reason of the last failed attempt."""
    with _lock:
        last = dict(_last)
    diag = diagnose(rc=3 if last.get("reason") == "recent_exists" else None, output=last.get("detail", ""))
    return {**diag, "message": message(diag, last.get("detail", "")), "last_failure": last or None}


# ─── Elevated actions (UAC) ────────────────────────────────────
SEE_MASK_NOCLOSEPROCESS = 0x40
ERROR_CANCELLED = 1223


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def _run_elevated_wait(exe, params, timeout_ms=120000):
    """Start ``exe`` elevated (UAC prompt) and wait. Returns (code, error):
    code is the exit code, or None with error 'declined' / a message."""
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile, info.lpParameters, info.nShow = "runas", exe, params, 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        return None, "declined" if err == ERROR_CANCELLED else f"Windows error {err}"
    k32 = ctypes.windll.kernel32
    try:
        if k32.WaitForSingleObject(info.hProcess, timeout_ms) != 0:
            return None, "it did not finish in time"
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value, ""
    finally:
        k32.CloseHandle(info.hProcess)


def enable_script(drive):
    if not re.fullmatch(r"[A-Za-z]:", drive or ""):
        raise ValueError("bad drive")
    return ENABLE_SCRIPT.format(drive=drive.upper())


def enable(drive=None, runner=None, check=None):
    """Turn System Protection ON for ``drive`` (default: the system drive).
    Never turns anything off. Returns a result dict for the UI."""
    from core import audit
    drive = (drive or system_drive()).rstrip("\\")
    if not IS_WINDOWS and runner is None:
        return {"status": "error", "message": "System Protection is Windows-only."}
    if policy_disabled():
        return {"status": "error", "message": "A policy on this PC turns System Restore off; WindowZen does not "
                                              "change it."}
    script = enable_script(drive)
    runner = runner or _run_elevated_wait
    check = check or protection_on
    import base64
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    code, err = runner("powershell.exe", f"-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand {enc}")
    if err == "declined":
        log_activity(f"Turning on System Protection for {drive}: the administrator prompt was declined", "INFO")
        return {"status": "declined", "message": "You declined the administrator prompt. Nothing was changed."}
    if code != 0:
        why = err or f"exit code {code}"
        log_activity(f"Turning on System Protection for {drive} FAILED: {why}", "WARN")
        audit.record("change", f"Turn on System Protection for {drive}", "failed", why)
        return {"status": "error", "message": f"Windows did not turn on System Protection ({why})."}
    now = check(drive)
    if now is False:
        audit.record("change", f"Turn on System Protection for {drive}", "failed", "still off afterwards")
        return {"status": "error", "message": "Windows reported success, but System Protection still reads as off."}
    clear()
    log_activity(f"System Protection turned on for {drive} (was off)", "SUCCESS")
    audit.record("change", f"System Protection turned on for {drive}", "completed", "Previous state: off")
    return {"status": "ok", "message": f"System Protection is on for {drive}. Trying the restore point again.",
            "previous": "off"}


def relaunch_command():
    """(exe, params) that starts this app again, ~3 s from now, elevated.
    The delay lets this instance exit and free its port first."""
    if getattr(sys, "frozen", False):
        target = f'"{sys.executable}"'
    else:
        launcher = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "desktop_launcher.py")
        target = f'"{sys.executable}" "{launcher}"'
    return "cmd.exe", f'/c ping -n 4 127.0.0.1 >nul & start "" {target}'


def relaunch_as_admin(shell=None, exit_after=None):
    if not IS_WINDOWS and shell is None:
        return {"status": "error", "message": "Windows only."}
    if is_elevated():
        return {"status": "error", "message": "WindowZen is already running as administrator."}
    exe, params = relaunch_command()
    shell = shell or (lambda e, p: ctypes.windll.shell32.ShellExecuteW(None, "runas", e, p, None, 0))
    ret = shell(exe, params)
    if isinstance(ret, int) and ret <= 32:
        return {"status": "declined" if ret == 5 else "error",
                "message": "You declined the administrator prompt. WindowZen keeps running as it is."
                if ret == 5 else f"WindowZen could not restart (code {ret})."}
    log_activity("Restarting WindowZen as administrator (user request)", "INFO")
    (exit_after or (lambda: threading.Timer(1.0, os._exit, (0,)).start()))()
    return {"status": "ok", "message": "WindowZen is restarting as administrator. It opens again in a few seconds."}
