"""Disable hibernation to reclaim hiberfil.sys — the only clutter action.

``powercfg /hibernate off`` is Windows' own switch: Windows deletes
hiberfil.sys itself. This module never touches the file directly. It runs
only after the caller passes BOTH confirm=True and
acknowledge_fast_startup=True (the UI shows the Fast Startup warning before
either can be sent). Fully reversible with ``powercfg /hibernate on``.
"""
import subprocess

from core import activity_log
from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import log_activity, log_undo, format_bytes
from scanners.clutter import hibernation_info


def disable_hibernation(confirm=False, acknowledge_fast_startup=False, run=subprocess.run):
    if not (confirm and acknowledge_fast_startup):
        return {"status": "error", "requires": ["confirm", "acknowledge_fast_startup"],
                "message": ("Explicit confirmation required: send confirm=true and "
                            "acknowledge_fast_startup=true. Disabling hibernation also "
                            "turns off Fast Startup.")}, 400
    before = hibernation_info()
    if not before["present"] and not before["hibernate_enabled"]:
        return {"status": "ok", "already_off": True, "bytes": 0,
                "message": "Hibernation is already off."}, 200
    if not IS_WINDOWS:
        return {"status": "ok", "preview": True, "bytes": 0,
                "message": "Preview mode (non-Windows): nothing changed."}, 200

    op = activity_log.start("hibernation")
    try:
        proc = run(["powercfg.exe", "/hibernate", "off"], capture_output=True,
                   text=True, timeout=60, creationflags=_WIN_NO_WINDOW)
        ok = proc.returncode == 0
        detail = ((proc.stdout or "") + (proc.stderr or "")).strip()
    except Exception as e:
        ok, detail = False, str(e)

    after = hibernation_info()
    freed = before["bytes"] if (ok and not after["present"]) else 0
    note = ("Windows removed hiberfil.sys. Re-enable any time with "
            "'powercfg /hibernate on'." if ok else
            f"powercfg failed — Administrator is required. {detail}".strip())
    activity_log.add_section(op, "Hibernation file (hiberfil.sys)",
                             count=1 if freed else 0, bytes_freed=freed,
                             items=activity_log.make_items(
                                 [before["path"]] if freed else [],
                                 {before["path"]: freed}, "permanent"),
                             permanent=True, note=note)
    activity_log.finish(op, status="completed" if ok else "failed",
                        message=f"Hibernation disabled — {format_bytes(freed)} freed."
                        if ok else note)
    if ok:
        log_activity(f"Hibernation disabled by user — {format_bytes(freed)} freed; "
                     f"Fast Startup is now off", "SUCCESS")
        log_undo("setting", "Hibernation disabled (powercfg /hibernate off)",
                 {"bytes": freed, "revert": "powercfg /hibernate on"})
        return {"status": "ok", "bytes": freed, "bytes_fmt": format_bytes(freed),
                "message": note, "log_id": (op or {}).get("id", "")}, 200
    log_activity(f"Disable hibernation failed: {detail}", "WARN")
    return {"status": "error", "message": note, "log_id": (op or {}).get("id", "")}, 500
