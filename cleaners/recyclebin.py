"""Empty the Recycle Bin on every local drive, reporting the measured size.

Emptying is permanent. Callers must have an explicit confirmation (or, for a
scheduled run, the user's explicit choice of this action for the schedule).
"""
import ctypes

from core import activity_log
from core.state import IS_WINDOWS
from core.util import format_bytes, log_activity
from scanners.clutter import recycle_bins

_FLAGS = 0x1 | 0x2 | 0x4          # no confirmation, no progress window, no sound


def measure():
    """(bytes, items, every drive readable)."""
    bins = recycle_bins()
    return sum(b["bytes"] for b in bins), sum(b["items"] for b in bins), all(b["ok"] for b in bins)


def _shell_empty():
    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, _FLAGS)


def empty():
    if not IS_WINDOWS:
        return {"status": "error", "message": "Windows only."}
    before, items, _ok = measure()
    if not items:
        return {"status": "ok", "bytes": 0, "items": 0, "message": "The Recycle Bin is already empty."}
    op = activity_log.start("recycle_bin_empty")
    hr = _shell_empty()
    after, left, _ok = measure()
    freed, gone = max(0, before - after), max(0, items - left)
    errors = [{"path": "Recycle Bin", "error": f"Windows kept {left} item(s) (code {hr & 0xFFFFFFFF:#x})"}] if left else []
    activity_log.add_section(op, "Recycle Bin", count=gone, bytes_freed=freed, permanent=True, errors=errors,
                             note="Emptying the Recycle Bin is permanent.")
    message = f"Recycle Bin emptied: {gone} item(s), {format_bytes(freed)} freed." + (
        f" {left} item(s) could not be removed." if left else "")
    activity_log.finish(op, "completed" if gone else "failed", message)
    log_activity(message, "SUCCESS" if gone else "WARN")
    return {"status": "ok" if gone else "error", "bytes": freed, "items": gone, "message": message}
