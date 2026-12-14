"""Reversible switch-off for background services and scheduled tasks.

Service: start type Automatic -> Manual. Task: disabled. Nothing is deleted or
stopped. The prior state is written to disk BEFORE the change, so a restore is
exact even after the app or the PC restarts, and every change is read back
before it is reported as done.

The server decides what may be changed: the item must be offered by a fresh
audit (scanners/background.py), whatever the request says.
"""
from datetime import datetime

from core import activity_log
from core.appdata import state_get, state_set
from core.util import log_activity, log_undo, register_undo
from scanners import background as bg
from scanners.network import run_cmd

NEEDS_ADMIN = "Windows refused the change. Run the app as administrator to change this item."


class ToggleError(Exception):
    pass


def _remember(key, row):
    prior = state_get(bg.PRIOR_KEY) or {}
    prior[key] = row
    state_set(bg.PRIOR_KEY, prior)


def _forget(key):
    prior = state_get(bg.PRIOR_KEY) or {}
    prior.pop(key, None)
    state_set(bg.PRIOR_KEY, prior or None)


def _failed(out):
    denied = "denied" in out.lower() or "FAILED 5" in out
    return ToggleError(NEEDS_ADMIN if denied else (out.splitlines()[0][:200] if out else "Windows refused the change."))


# ─── Services ──────────────────────────────────────────────────
def _config_service(name, start, expect, run):
    rc, out = run(["sc.exe", "config", name, "start=", start], 30)
    if rc != 0:
        raise _failed(out)
    now = bg.service_registry(name) or {}
    if now.get("start") != expect:
        raise ToggleError("The change did not take effect.")


# ─── Tasks ─────────────────────────────────────────────────────
def task_enabled(full_name, run=run_cmd):
    """True/False from the task's own definition, None when it is gone."""
    rc, out = run(["schtasks.exe", "/Query", "/TN", full_name, "/XML"], 30)
    if rc != 0:
        return None
    settings = out.partition("<Settings>")[2].partition("</Settings>")[0]
    return "<Enabled>false</Enabled>" not in settings


def _switch_task(full_name, enable, run):
    rc, out = run(["schtasks.exe", "/Change", "/TN", full_name, "/ENABLE" if enable else "/DISABLE"], 30)
    if rc != 0:
        raise _failed(out)
    if task_enabled(full_name, run) is not enable:
        raise ToggleError("The change did not take effect.")


# ─── Disable / restore ─────────────────────────────────────────
def disable(key, offered, run=run_cmd):
    """Switch one item off. ``offered`` is {key: row} from a fresh audit."""
    row = offered.get(key)
    if not row or not row["offer"]:
        raise ToggleError("Not offered: " + ((row or {}).get("reason") or "it is not in the current list."))
    kind, _, name = key.partition(":")
    if kind == "service":
        reg = bg.service_registry(name)
        if not reg or reg["start"] != 2:
            raise ToggleError("Its start type changed since the list was made. Refresh and try again.")
        prior = {"start": "delayed-auto" if reg["delayed"] else "auto"}
    else:
        prior = {"enabled": True}
    _remember(key, {"kind": kind, "name": name, "display": row["display"], "prior": prior,
                    "changed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    try:
        if kind == "service":
            _config_service(name, "demand", 3, run)
        else:
            _switch_task(name, False, run)
    except ToggleError:
        _forget(key)
        raise
    what = "service set to Manual" if kind == "service" else "scheduled task disabled"
    log_activity(f"Background {what}: {row['display']}", "SUCCESS")
    log_undo("background", f"Background {what}: {row['display']}", {"key": key})
    return row


def restore(key, run=run_cmd):
    """Put one item back exactly as it was before this app changed it."""
    row = (state_get(bg.PRIOR_KEY) or {}).get(key)
    if not row:
        raise ToggleError("This app has not changed that item.")
    if row["kind"] == "service":
        if bg.service_registry(row["name"]) is None:
            _forget(key)
            raise ToggleError(f"{row['display']} is no longer installed.")
        _config_service(row["name"], row["prior"]["start"], 2, run)
    else:
        if task_enabled(row["name"], run) is None:
            _forget(key)
            raise ToggleError(f"{row['display']} no longer exists.")
        _switch_task(row["name"], True, run)
    _forget(key)
    log_activity(f"Background item restored: {row['display']}", "SUCCESS")
    return row


@register_undo("background")
def _undo(details):
    if details.get("key") not in (state_get(bg.PRIOR_KEY) or {}):
        return True, "That item was already restored"
    try:
        return True, f"{restore(details.get('key', ''))['display']} is back to how it was"
    except ToggleError as e:
        return False, str(e)


def apply(keys, action, offered=None, run=run_cmd):
    """Change several user-selected items; each succeeds or fails alone."""
    done, errors = [], []
    for key in dict.fromkeys(str(k) for k in keys):
        try:
            row = disable(key, offered, run) if action == "disable" else restore(key, run)
            done.append(row["display"])
        except (ToggleError, OSError) as e:
            errors.append({"path": key.partition(":")[2], "error": str(e)})
    op = activity_log.start(f"background_{action}")
    activity_log.add_section(op, "Background items", count=len(done),
                             items=activity_log.make_items(done, {}, "changed"), errors=errors,
                             note="Settings changed, nothing deleted. Prior state saved for restore.")
    verb = "disabled" if action == "disable" else "restored"
    message = f"{len(done)} item(s) {verb}." + (f" {len(errors)} not changed." if errors else "")
    activity_log.finish(op, "completed" if done else "failed", message)
    return {"status": "ok" if done else "error", "done": done, "errors": errors, "message": message}
