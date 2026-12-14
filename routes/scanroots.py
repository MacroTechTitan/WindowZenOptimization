"""Custom scan-root validation, shared by every finder.

The Large File, Duplicate and Zero-length finders all let the user type an
arbitrary folder instead of picking from the suggested list (the OneDrive /
FL Studio mirror case, and testing). This module is the one gate those
custom paths go through before they become scan roots.

It only ever validates — it never scans, and it never deletes. A folder that
passes here is an ordinary root from then on, so the scanners' own
per-directory exclusion walk still applies on top.
"""
import os

from flask import Blueprint, jsonify, request

from core.util import log_activity
from core.safety import is_excluded_path, is_cloud_sync_path
from core.walk import is_drive_root, root_problem, system_roots

bp = Blueprint("scanroots", __name__)


def validate_root(raw, allow_drive=False):
    """(ok, payload) for one candidate scan root."""
    path = (raw or "").strip().strip('"')
    if not path:
        return False, {"message": "Enter a folder path."}

    path = os.path.expandvars(os.path.expanduser(path))
    try:
        path = os.path.abspath(path)
    except (OSError, ValueError):
        return False, {"message": "That path could not be resolved."}

    if not os.path.exists(path):
        return False, {"message": f"{path} does not exist."}
    if not os.path.isdir(path):
        return False, {"message": f"{path} is a file, not a folder."}

    if allow_drive:
        problem = root_problem(path)
        if problem:
            return False, {"message": f"Refused: {problem}."}
    elif is_drive_root(path):
        return False, {"message": "This finder does not scan whole drives. Pick a folder inside the drive instead."}

    norm = os.path.normcase(path)
    for root in system_roots():
        if norm == root or norm.startswith(root + os.sep):
            return False, {"message": (f"Refused — {path} is inside a protected system "
                                       f"location ({root}). Windows, Program Files and "
                                       f"ProgramData are never scanned.")}

    excluded, reason = (False, "") if allow_drive else is_excluded_path(path)
    if excluded:
        return False, {"message": f"Refused — {reason}."}

    synced, _root = is_cloud_sync_path(path)
    return True, {
        "path": path,
        "label": os.path.basename(path.rstrip(os.sep)) or path,
        "cloud_synced": synced,
        "note": ("Cloud-synced folder — it can be scanned, but deleting a synced "
                 "file would propagate to the cloud, so removals stay blocked."
                 if synced else ""),
    }


@bp.route("/api/pick-path", methods=["POST"])
def api_pick_path():
    """Open Windows' own file or folder picker (desktop window only)."""
    import sys
    kind = (request.get_json(silent=True) or {}).get("kind")
    if kind not in ("file", "folder"):
        return jsonify({"status": "error", "message": "kind must be file or folder"}), 400
    webview = sys.modules.get("webview")
    if not webview or not getattr(webview, "windows", None):
        return jsonify({"status": "ok", "available": False, "path": ""})
    kinds = getattr(webview, "FileDialog", None)
    dialog = ((kinds.FOLDER if kind == "folder" else kinds.OPEN) if kinds else
              (webview.FOLDER_DIALOG if kind == "folder" else webview.OPEN_DIALOG))
    picked = webview.windows[0].create_file_dialog(dialog)
    if isinstance(picked, (list, tuple)):
        picked = picked[0] if picked else ""
    return jsonify({"status": "ok", "available": True, "path": picked or ""})


@bp.route("/api/scan-roots/validate", methods=["POST"])
def api_scan_roots_validate():
    """Validate one user-typed folder. Reports only; scans nothing."""
    data = request.get_json(silent=True) or {}
    ok, payload = validate_root(data.get("path"), allow_drive=data.get("kind") in ("largefiles", "duplicates"))
    if not ok:
        log_activity(f"Custom scan folder refused: {data.get('path')!r} — "
                     f"{payload['message']}", "WARN")
        return jsonify({"ok": False, **payload}), 400
    log_activity(f"Custom scan folder accepted: {payload['path']}", "INFO")
    return jsonify({"ok": True, **payload})
