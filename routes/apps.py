"""App & Bloat Manager endpoints plus startup-item inventory and scoring."""
import os
import subprocess

from flask import Blueprint, jsonify, request, current_app

from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import log_activity, log_undo
from core import activity_log
from core.startup import StartupToggleError
from cleaners.startup import toggle
from scanners import startup as scan
from scanners.apps import (
    _scan_apps_from_registry, _build_uninstall_invocation, _registry_has_display_name,
)

bp = Blueprint("apps", __name__)


# ══════════════════════════════════════════════════════════════════════════════
# APP & BLOAT MANAGER
# ══════════════════════════════════════════════════════════════════════════════


@bp.route("/api/apps/list")
def api_apps_list():
    try:
        apps = _scan_apps_from_registry()
    except Exception as e:
        log_activity(f"App Manager: registry scan failed: {e}", "ERROR")
        return jsonify({"ok": False, "error": f"Could not read installed apps from the registry: {e}"}), 500
    return jsonify({"ok": True, "apps": apps, "demo": not IS_WINDOWS})


@bp.route("/api/apps/export", methods=["POST"])
def api_apps_export():
    try:
        apps = _scan_apps_from_registry()
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not read installed apps: {e}"}), 500
    import csv
    import io
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["name", "publisher", "version", "install_date", "size_mb", "tag", "uninstall_cmd"])
    writer.writeheader()
    for a in apps:
        writer.writerow({k: a.get(k, "") for k in writer.fieldnames})
    return current_app.response_class(buf.getvalue(), mimetype="text/csv",
                               headers={"Content-Disposition": "attachment;filename=installed_apps.csv"})


@bp.route("/api/apps/uninstall", methods=["POST"])
def api_apps_uninstall():
    data = request.get_json() or {}
    name = data.get("name", "")
    cmd = data.get("uninstall_cmd", "")
    if not cmd:
        return jsonify({"ok": False, "error": "No uninstall command provided."})
    log_activity(f"App Manager: launching uninstaller for '{name}'", "WARN")
    if not IS_WINDOWS:
        return jsonify({"ok": True, "demo": True, "msg": f"[DEMO] Would run: {cmd}"})

    import ctypes
    try:
        exe, args = _build_uninstall_invocation(cmd)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not parse the uninstall command: {e}"})

    working_dir = None
    try:
        exe_dir = os.path.dirname(exe)
        if exe_dir and os.path.isdir(exe_dir):
            working_dir = exe_dir
    except Exception:
        working_dir = None

    # ShellExecuteW with the "runas" verb triggers a UAC elevation prompt, and
    # SW_SHOWNORMAL (1) keeps the uninstaller's own UI visible.
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args or None, working_dir, 1)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Failed to launch the uninstaller: {e}"})

    if isinstance(ret, int) and ret <= 32:
        errors = {
            2:  "The uninstaller could not be found. The app may already be removed.",
            3:  "The uninstaller path is invalid.",
            5:  "Access denied — the UAC elevation prompt was declined.",
            31: "No application is associated with this uninstaller.",
        }
        msg = errors.get(ret, f"Could not launch the uninstaller (ShellExecute code {ret}).")
        log_activity(f"App Manager: uninstaller for '{name}' failed (code {ret})", "ERROR")
        return jsonify({"ok": False, "error": msg})

    return jsonify({"ok": True, "msg": f"Uninstaller launched for {name}. Follow the prompts, then click Verify."})


@bp.route("/api/apps/verify-uninstall", methods=["POST"])
def api_apps_verify_uninstall():
    """Re-read the registry to confirm whether an app is still installed."""
    data = request.get_json() or {}
    name = data.get("name", "")
    if not name:
        return jsonify({"ok": False, "error": "No app name provided."})
    if not IS_WINDOWS:
        return jsonify({"ok": True, "demo": True, "still_present": False})
    try:
        present = _registry_has_display_name(name)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not read the registry: {e}"})
    if not present:
        log_activity(f"App Manager: confirmed '{name}' removed", "SUCCESS")
    return jsonify({"ok": True, "still_present": present})


@bp.route("/api/apps/open-folder", methods=["POST"])
def api_apps_open_folder():
    data = request.get_json() or {}
    path = data.get("path", "")
    if not path or not os.path.isdir(path):
        return jsonify({"ok": False, "error": "Folder does not exist or path not provided."})
    if IS_WINDOWS:
        subprocess.Popen(["explorer", path])
    return jsonify({"ok": True})


# ══════════════════════════════════════════════════════════════════════════════
# STARTUP ITEMS
# ══════════════════════════════════════════════════════════════════════════════

@bp.route("/api/startup-items")
def api_startup():
    ok, items, error = list_startup_items()
    if not ok:
        return jsonify({"ok": False, "error": error}), 500
    return jsonify({"ok": True, "items": items, "demo": not IS_WINDOWS})


def list_startup_items(sources=None):
    """(ok, items, error). Read-only; shared by the Startup Manager and Scan
    Everything. ``category`` system_related items are never offered."""
    if not IS_WINDOWS:
        items = [{**i, "display": i["name"], "can_toggle": True, "system": False, "impact": "Not measured"}
                 for i in _get_demo_startup_items()]
    else:
        try:
            items = scan.list_items(sources)
        except Exception as e:
            log_activity(f"Startup scan failed: {e}", "ERROR")
            return False, [], f"Startup items could not be read: {e}"
    for item in items:
        item["category"], item["recommendation"] = _startup_advice(item)
    return True, items, ""


def _get_demo_startup_items():
    return [
        {"name": "OneDrive", "path": "C:\\Program Files\\Microsoft OneDrive\\OneDrive.exe", "hive": "HKCU", "enabled": True},
        {"name": "SecurityHealth", "path": "C:\\Windows\\System32\\SecurityHealthSystray.exe", "hive": "HKLM", "enabled": True},
        {"name": "Discord", "path": "C:\\Users\\User\\AppData\\Local\\Discord\\Update.exe --processStart Discord.exe", "hive": "HKCU", "enabled": True},
        {"name": "Spotify", "path": "C:\\Users\\User\\AppData\\Roaming\\Spotify\\Spotify.exe /minimized", "hive": "HKCU", "enabled": True},
        {"name": "Steam", "path": "C:\\Program Files (x86)\\Steam\\steam.exe -silent", "hive": "HKCU", "enabled": True},
        {"name": "NVIDIA Settings", "path": "C:\\Program Files\\NVIDIA Corporation\\Display.NvContainer\\NVDisplay.Container.exe", "hive": "HKLM", "enabled": True},
        {"name": "RealTek Audio", "path": "C:\\Program Files\\Realtek\\Audio\\HDA\\RtkNGUI64.exe", "hive": "HKLM", "enabled": True},
    ]


@bp.route("/api/startup-items/toggle", methods=["POST"])
def api_startup_toggle():
    data = request.get_json(silent=True) or {}
    name, hive, enabled = data.get("name"), data.get("hive", "HKCU"), data.get("enabled", True)
    if not isinstance(name, str) or not name or not isinstance(enabled, bool):
        return jsonify({"status": "error", "message": "Name is required"}), 400
    path = ""
    if IS_WINDOWS:
        try:
            # The item and its command come from a fresh listing, not the request.
            path = toggle(name, hive, enabled).get("path", "")
        except StartupToggleError as e:
            log_activity(f"Startup toggle failed for {name} ({hive}): {e.message}", "ERROR")
            return jsonify({"status": "error", "message": e.message}), e.status
        log_activity(f"{'Enabled' if enabled else 'Disabled'} startup item: {name} ({hive})", "SUCCESS")
    else:
        log_activity(f"Simulated toggle startup item: {name}", "INFO")
    if hive != "Task":                    # cleaners.background logs tasks with their saved state
        log_undo("startup_toggle", f"{'Enabled' if enabled else 'Disabled'} startup item: {name}",
                 {"name": name, "hive": hive, "enabled": enabled, "path": path})
    op = activity_log.start("startup_change")
    activity_log.add_section(op, "Startup items", count=1, items=activity_log.make_items([name], {}, "changed"),
                             note="Setting changed, nothing uninstalled.")
    activity_log.finish(op, message=f"{name} {'enabled' if enabled else 'disabled'}.")
    return jsonify({"status": "ok", "name": name, "hive": hive, "enabled": enabled})


# What a well-known program loses when it does not start with Windows.
_STARTUP_KNOWN = {
    "discord": "Chat notifications wait until you open Discord.",
    "spotify": "Spotify starts when you open it.",
    "steam": "Steam and its updates wait until you open it or a game.",
    "epicgameslauncher": "Game updates wait until you open the launcher.",
    "dropbox": "Files sync only after you open Dropbox.",
    "googledrive": "Files sync only after you open Google Drive.",
    "google drive": "Files sync only after you open Google Drive.",
    "zoom": "Zoom starts when you open it or join a meeting.",
    "slack": "Message notifications wait until you open Slack.",
    "docker": "Containers are not available until you open Docker Desktop.",
    "ccleaner": "CCleaner starts when you open it.",
    "itunes": "iTunes starts when you open it.",
    "torrent": "Transfers wait until you open the program.",
}


def _startup_advice(item):
    if item.get("system"):
        return "system_related", f"System (not recommended to disable): {item.get('reason', '')}."
    text = f"{item['name']} {item.get('path', '')}".lower()
    known = next((v for k, v in _STARTUP_KNOWN.items() if k in text), "")
    return ("safe_to_disable" if known else "review",
            known or "Not known to this app. Disable it only if you recognize it and don't need it at sign-in.")


@bp.route("/api/startup-items/export")
def api_startup_export():
    """Export startup items to JSON."""
    items_resp = api_startup()
    return current_app.response_class(
        items_resp.get_data(as_text=True),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment;filename=startup_items.json"}
    )
