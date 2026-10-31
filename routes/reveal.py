"""Open location — reveal a path in Explorer.

Shared by the Large File Finder rows and the post-cleanup summary. It only
opens an Explorer window: it never reads, moves or deletes anything.

* The path still exists  -> ``explorer /select,"<path>"`` (file highlighted).
* Only its folder exists -> Explorer opens the nearest existing parent.
* Nothing exists         -> 404, so the UI can say the item is gone.
"""
import os
import subprocess

from flask import Blueprint, jsonify, request

from core.state import IS_WINDOWS
from core.util import log_activity

bp = Blueprint("reveal", __name__)


def nearest_existing(path):
    """``path`` if it exists, else the closest existing ancestor, else ''."""
    p = os.path.abspath(path)
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            return ""
        p = parent
    return p


def reveal_in_explorer(path):
    """(ok, mode, target). mode is 'select' | 'folder' | 'missing'."""
    if not path or "\0" in path or '"' in path:
        return False, "missing", ""
    target = nearest_existing(path)
    if not target:
        return False, "missing", ""
    exact = os.path.normcase(target) == os.path.normcase(os.path.abspath(path))
    mode = "select" if exact else "folder"
    if IS_WINDOWS:
        if mode == "select":
            # A single command string: explorer parses its own command line
            # and wants /select,"path" with the quotes around the path only.
            subprocess.Popen(f'explorer /select,"{target}"')
        else:
            subprocess.Popen(["explorer", target])
    return True, mode, target


@bp.route("/api/reveal", methods=["POST"])
def api_reveal():
    data = request.get_json(silent=True) or {}
    path = str(data.get("path") or "").strip()
    ok, mode, target = reveal_in_explorer(path)
    if not ok:
        return jsonify({"ok": False, "mode": mode,
                        "message": "That location no longer exists."}), 404
    log_activity(f"Opened location in Explorer: {target}", "INFO")
    return jsonify({"ok": True, "mode": mode, "target": target,
                    "preview": not IS_WINDOWS})


@bp.route("/api/reveal/exists", methods=["POST"])
def api_reveal_exists():
    """Which of the given paths still exist (for showing "Open location")."""
    data = request.get_json(silent=True) or {}
    paths = [str(p) for p in (data.get("paths") or [])][:2000]
    return jsonify({"exists": {p: os.path.exists(p) for p in paths}})
