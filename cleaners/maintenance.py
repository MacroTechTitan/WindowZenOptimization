"""Opt-in scheduled maintenance through one Windows Scheduled Task.

Nothing exists until the user creates the schedule. The task itself is the
only record of it, so what the page shows is what Windows will really run, and
removing the schedule deletes the task.

The task starts the installed app with ``--scheduled-maintenance <actions>``
(see desktop_launcher.py), does the chosen actions without a window and exits.
Only the actions below can run; any other word is refused. "backup" is the
v1.7 one-way copy (core/backup.py): it never deletes anything.

It needs administrator rights, so it is only created for a copy under Program
Files: a task with those rights must not start a file any program could replace.
"""
import os
import re
import sys
from datetime import datetime, timedelta
from xml.sax.saxutils import escape

from core import audit
from core.appdata import is_elevated, secure_dir
from core.state import IS_WINDOWS
from core.util import log_activity
from scanners.background import OWN_TASK_PREFIX
from scanners.network import run_cmd
from scanners.posture import run_powershell

TASK = OWN_TASK_PREFIX + " Maintenance"       # also removed by installer.nsi / installer.iss
FLAG = "--scheduled-maintenance"
ACTIONS = {
    "temp": ("Clean temporary and cache files", "Only the temp and cache categories switched on in Settings. "
             "Never personal files."),
    "trim": ("Retrim SSDs", "Windows' own drive optimization. No files are deleted."),
    "bin": ("Empty the Recycle Bin", "Permanent: files in the Recycle Bin cannot be restored afterwards."),
    "backup": ("Back up a folder (one-way copy)", "Copies the folder saved on the Backup page to its destination. "
               "It never deletes anything, here or at the destination."),
}
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")

_PS = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$t = Get-ScheduledTask | Where-Object { $_.TaskPath -eq '\' -and $_.TaskName -eq '%s' }
if (-not $t) { @{ ok=$true; found=$false } | ConvertTo-Json -Compress; exit }
$i = $t | Get-ScheduledTaskInfo
@{ ok=$true; found=$true; enabled=($t.State -ne 'Disabled'); arguments="$($t.Actions[0].Arguments)"
   xml="$(Export-ScheduledTask -TaskPath '\' -TaskName '%s')"; result=[int64]$i.LastTaskResult
   last="$(if ($i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { $i.LastRunTime.ToString('yyyy-MM-dd HH:mm') })"
   next="$(if ($i.NextRunTime) { $i.NextRunTime.ToString('yyyy-MM-dd HH:mm') })" } | ConvertTo-Json -Compress
"""


def _program_files():
    return [os.path.realpath(p) for p in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")) if p]


def unavailable():
    """Why a schedule cannot be created here, or ''."""
    if not IS_WINDOWS:
        return "Windows only."
    exe = os.path.normcase(os.path.realpath(sys.executable))
    if not getattr(sys, "frozen", False) or not any(
            exe.startswith(os.path.normcase(p) + os.sep) for p in _program_files()):
        return "Scheduling needs the installed app under Program Files. This copy runs from another place."
    if not is_elevated():
        return "Scheduling needs administrator rights. Start the app as administrator to create or change it."
    return ""


def parse_actions(text):
    """The allowed action ids in a comma list; ValueError on anything else."""
    wanted = [a for a in str(text).split(",") if a]
    if not wanted or any(a not in ACTIONS for a in wanted):
        raise ValueError("Choose at least one of the listed actions.")
    return [a for a in ACTIONS if a in wanted]


# ─── The task ──────────────────────────────────────────────────
def build_xml(actions, frequency, day, time, sid, command, level="HighestAvailable", now=None):
    """Task definition. Validates every value that goes in."""
    actions = parse_actions(",".join(actions))
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(time)):
        raise ValueError("Choose a time.")
    if frequency == "weekly" and day in DAYS:
        when = f"<ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><{day}/></DaysOfWeek></ScheduleByWeek>"
    elif frequency == "monthly" and str(day).isascii() and str(day).isdigit() and 1 <= int(day) <= 28:
        when = (f"<ScheduleByMonth><DaysOfMonth><Day>{int(day)}</Day></DaysOfMonth><Months>"
                + "".join(f"<{m}/>" for m in MONTHS) + "</Months></ScheduleByMonth>")
    else:
        raise ValueError("Choose weekly or monthly, and a day.")
    if not re.fullmatch(r"S-1-[\d-]+", sid or ""):
        raise ValueError("Windows did not report the current account.")
    start = (now or datetime.now()) - timedelta(days=1)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Maintenance chosen in MTT Windows Infinite Optimizer. Remove it there or here.</Description></RegistrationInfo>
  <Triggers><CalendarTrigger><StartBoundary>{start:%Y-%m-%d}T{time}:00</StartBoundary><Enabled>true</Enabled>{when}</CalendarTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{sid}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>{level}</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries><StartWhenAvailable>true</StartWhenAvailable><ExecutionTimeLimit>PT4H</ExecutionTimeLimit></Settings>
  <Actions Context="Author"><Exec><Command>{escape(command)}</Command><Arguments>{FLAG} {",".join(actions)}</Arguments></Exec></Actions>
</Task>"""


def _sid(run):
    m = re.search(r"S-1-[\d-]+", run(["whoami.exe", "/user", "/fo", "csv", "/nh"], 30)[1] or "")
    return m.group(0) if m else ""


def register(xml, name=TASK, run=run_cmd):
    """Create or replace the task. Returns (ok, output)."""
    path = os.path.join(secure_dir("tasks"), "maintenance.xml")
    with open(path, "w", encoding="utf-16") as f:
        f.write(xml)
    try:
        rc, out = run(["schtasks.exe", "/Create", "/TN", name, "/XML", path, "/F"], 60)
    finally:
        os.remove(path)
    return rc == 0, (out or "").strip()[:200]


def status(ps=run_powershell, name=TASK):
    """What Windows has registered right now."""
    d = ps(_PS % (name, name), 60) or {}
    out = {"known": bool(d.get("ok")), "scheduled": bool(d.get("found")), "unavailable": unavailable(),
           "choices": [{"id": k, "label": v[0], "note": v[1]} for k, v in ACTIONS.items()]}
    if not out["scheduled"]:
        return out
    xml = d.get("xml") or ""
    day = re.search(r"<DaysOfWeek>\s*<(\w+)", xml)
    month_day = re.search(r"<Day>(\d+)</Day>", xml)
    time = re.search(r"<StartBoundary>[^<T]*T(\d\d:\d\d)", xml)
    try:
        actions = parse_actions((d.get("arguments") or "").partition(FLAG)[2].strip())
    except ValueError:
        actions = []
    out.update(actions=actions, frequency="monthly" if month_day else "weekly",
               day=month_day.group(1) if month_day else day.group(1) if day else "",
               time=time.group(1) if time else "", enabled=bool(d.get("enabled")), next=d.get("next") or "",
               last=d.get("last") or "", last_ok=d.get("result") == 0 if d.get("last") else None)
    return out


def create(actions, frequency, day, time, run=run_cmd, ps=run_powershell):
    why = unavailable()
    if why:
        return {"status": "error", "message": why}
    if "backup" in actions:
        from core import backup
        if not backup.load_job():
            return {"status": "error", "message": "Save a backup on the Backup page first, then schedule it."}
    try:
        xml = build_xml(actions, frequency, day, time, _sid(run), sys.executable)
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    ok, out = register(xml, run=run)
    now = status(ps)
    if not ok or not now["scheduled"] or now.get("actions") != parse_actions(",".join(actions)):
        return {"status": "error", "message": f"Windows did not create the schedule. {out if not ok else ''}".strip()}
    message = "Scheduled maintenance saved: " + ", ".join(ACTIONS[a][0] for a in now["actions"]) + "."
    log_activity(message, "SUCCESS")
    audit.record("change", message, "completed", f"Next run {now['next']}")
    return {"status": "ok", "message": message, **{"schedule": now}}


def remove(run=run_cmd, ps=run_powershell, name=TASK):
    before = status(ps, name)
    if before["known"] and not before["scheduled"]:
        return {"status": "ok", "message": "There is no schedule to remove."}
    rc, out = run(["schtasks.exe", "/Delete", "/TN", name, "/F"], 60)
    if rc != 0:
        return {"status": "error", "message": "Windows did not remove the schedule. Start the app as administrator "
                                              f"and try again. {(out or '').strip()[:200]}".strip()}
    log_activity("Scheduled maintenance removed", "SUCCESS")
    audit.record("change", "Scheduled maintenance removed", "completed")
    return {"status": "ok", "message": "Schedule removed. Nothing will run by itself."}


# ─── The unattended run ────────────────────────────────────────
def _temp():
    from cleaners.runner import run_system_clean
    from core.state import cleaning_status
    run_system_clean(scheduled=True)
    return cleaning_status.get("status") == "complete", cleaning_status.get("message", "")


def _trim():
    from scanners import drives
    letters = [d["letter"] for d in drives.report()["drives"] if d["can_retrim"]]
    if not letters:
        return True, "No drive here can be retrimmed."
    drives._run_job("retrim", letters)
    results = drives.job()["results"]
    return all(r["ok"] for r in results), " ".join(r["message"] for r in results)


def _bin():
    from cleaners import recyclebin
    r = recyclebin.empty()
    return r["status"] == "ok", r["message"]


def _backup():
    from core import backup
    return backup.run_scheduled()


def run(argument):
    """Entry point of the task. Returns the process exit code (0 = all done).

    Each action is logged, including one that found nothing to do or failed.
    """
    audit.enable()
    try:
        actions = parse_actions(argument)
    except ValueError:
        audit.record("operation", "Scheduled maintenance", "failed", "Unknown action; nothing was run.")
        return 2
    failed = 0
    for action in actions:
        try:
            ok, message = {"temp": _temp, "trim": _trim, "bin": _bin, "backup": _backup}[action]()
        except Exception as e:                # one failure must not stop the rest
            ok, message = False, f"{type(e).__name__}: {e}"
        failed += not ok
        audit.record("operation", f"Scheduled maintenance: {ACTIONS[action][0]}",
                     "completed" if ok else "failed", message)
    return 1 if failed else 0
