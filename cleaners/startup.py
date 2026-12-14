"""Switch one startup item off or on, reversibly, by its own source.

  Run keys        Windows' StartupApproved flag, the switch Task Manager uses.
                  The Run value itself is never edited or removed.
  Startup folder  the shortcut moves to a holding folder and back.
  Task            disabled through cleaners.background, prior state saved.

The server looks the item up itself and applies the denylist; a request can
only name an item.
"""
import os
import shutil

from cleaners import background as cb
from core import startup
from core.startup import ADMIN_REQUIRED_MSG, StartupToggleError
from scanners import startup as scan


def _move_shortcut(name, source, enabled, folder=None, holding=None):
    if os.path.basename(name) != name or name in ("", ".", ".."):
        raise StartupToggleError("Unknown startup item.", 400)
    live = os.path.join(folder or scan.startup_folder(source), name)
    parked = os.path.join(holding or startup.holding_dir(source), name)
    src, dst = (parked, live) if enabled else (live, parked)
    if not os.path.isfile(src):
        raise StartupToggleError(f"“{name}” is no longer there.", 404)
    if os.path.exists(dst):
        raise StartupToggleError(f"An item named “{name}” is already in the destination, so nothing was moved.", 409)
    try:
        shutil.move(src, dst)
    except PermissionError:
        raise StartupToggleError(ADMIN_REQUIRED_MSG, 403)
    except OSError as e:
        raise StartupToggleError(f"“{name}” could not be moved: {e.strerror or e}")
    if os.path.exists(src) or not os.path.exists(dst):
        raise StartupToggleError(f"“{name}” did not move.")


def apply(item, enabled):
    """Make the change for one listed item. Raises StartupToggleError."""
    source, name = item["hive"], item["name"]
    if source in scan.RUN_SOURCES:
        startup.set_startup_enabled(name, source, enabled, item.get("path", "") if enabled else "")
    elif source in scan.FOLDER_SOURCES:
        if enabled and not item.get("parked"):
            startup.set_approved(name, source, True)      # it was switched off in Task Manager
        else:
            _move_shortcut(name, source, enabled)
    elif source == "Task":
        key = f"task:{name}"
        try:
            if enabled:
                cb.restore(key)
            else:
                cb.disable(key, {key: {"offer": item["can_toggle"], "reason": item["reason"],
                                       "display": item["display"]}})
        except cb.ToggleError as e:
            raise StartupToggleError(str(e), 409)
    else:
        raise StartupToggleError("This item cannot be switched.", 400)


def find(name, source):
    return next((r for r in scan.list_items((source,)) if r["name"] == name), None)


def toggle(name, source, enabled):
    """Switch a listed item, enforcing the denylist. Returns the item."""
    if source not in scan.SOURCES:
        raise StartupToggleError(f"Unsupported startup location: {source}", 400)
    item = find(name, source)
    if not item:
        raise StartupToggleError(f"Startup item “{name}” was not found. Refresh the list.", 404)
    if not item["can_toggle"]:
        raise StartupToggleError(f"“{item['display']}” is not offered: {item['reason']}.", 403)
    if item["enabled"] != enabled:
        apply(item, enabled)
    return item


def undo(details):
    """Reverse a logged toggle. Returns the message; raises StartupToggleError."""
    name, source, back = details.get("name", ""), details.get("hive", "HKCU"), not details.get("enabled", True)
    if source in scan.RUN_SOURCES:
        startup.set_startup_enabled(name, source, back, details.get("path", ""))
    else:
        item = find(name, source)
        if not item:
            raise StartupToggleError(f"Startup item “{name}” is no longer there.", 404)
        if item["enabled"] != back:
            apply(item, back)
    return f"Startup item '{name}' {'enabled' if back else 'disabled'} again"
