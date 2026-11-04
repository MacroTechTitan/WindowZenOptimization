"""Security posture endpoints — READ ONLY.

No endpoint here changes a setting, removes a file, or returns file
contents. The secrets finder returns paths and the reason a NAME matched.
"""
import os
import threading

from flask import Blueprint, jsonify, request

from core.util import log_activity
from routes.scanroots import system_roots
from scanners.posture import (
    scan_posture, posture_results, find_secret_files, DISCLAIMER,
)

bp = Blueprint("posture", __name__)

secrets_results = {"status": "idle", "disclaimer": DISCLAIMER}


def _run_posture():
    try:
        scan_posture()
    except Exception as e:
        posture_results.update({"status": "error", "message": str(e)})
        log_activity(f"Security posture report failed: {e}", "ERROR")


@bp.route("/api/posture/scan", methods=["POST"])
def api_posture_scan():
    if posture_results.get("status") == "scanning":
        return jsonify({"status": "already_running"})
    posture_results.update({"status": "scanning"})
    threading.Thread(target=_run_posture, daemon=True).start()
    return jsonify({"status": "scanning", "read_only": True})


@bp.route("/api/posture/report")
def api_posture_report():
    return jsonify(dict(posture_results))


def _validate_roots(roots):
    """User-selected folders only; never a system root or a whole drive."""
    sys_roots = system_roots()
    ok, refused = [], []
    for r in roots:
        try:
            path = os.path.normcase(os.path.abspath(r))
        except (OSError, ValueError):
            refused.append({"path": r, "reason": "unresolvable path"})
            continue
        drive, tail = os.path.splitdrive(path)
        if tail in ("", os.sep):
            refused.append({"path": r, "reason": "whole drives are not scanned"})
        elif any(path == s or path.startswith(s + os.sep) for s in sys_roots):
            refused.append({"path": r, "reason": "system folder"})
        elif not os.path.isdir(r):
            refused.append({"path": r, "reason": "not a folder"})
        else:
            ok.append(r)
    return ok, refused


def _run_secrets(roots, refused):
    try:
        res = find_secret_files(roots)
        res["skipped_roots"] = refused + res["skipped_roots"]
        secrets_results.clear()
        secrets_results.update(res)
        secrets_results.update({"status": "complete", "roots": roots,
                                "disclaimer": DISCLAIMER, "paths_only": True})
        # Counts only in the app log — not even the paths.
        log_activity(f"Secrets finder: {len(res['files'])} file name(s) to review "
                     f"(paths only, no contents read)", "SUCCESS")
    except Exception as e:
        secrets_results.update({"status": "error", "message": str(e)})
        log_activity(f"Secrets finder failed: {e}", "ERROR")


@bp.route("/api/posture/secrets/scan", methods=["POST"])
def api_posture_secrets_scan():
    data = request.get_json(silent=True) or {}
    roots = [str(r).strip() for r in (data.get("roots") or []) if str(r).strip()]
    if not roots:
        return jsonify({"status": "error",
                        "message": "Choose at least one folder to check."}), 400
    ok, refused = _validate_roots(roots)
    if not ok:
        return jsonify({"status": "error", "skipped_roots": refused,
                        "message": "None of the folders can be scanned: "
                                   + "; ".join(f"{x['path']} ({x['reason']})" for x in refused)}), 400
    if secrets_results.get("status") == "scanning":
        return jsonify({"status": "already_running"})
    secrets_results.clear()
    secrets_results.update({"status": "scanning", "disclaimer": DISCLAIMER})
    threading.Thread(target=_run_secrets, args=(ok, refused), daemon=True).start()
    return jsonify({"status": "scanning", "roots": ok, "skipped_roots": refused})


@bp.route("/api/posture/secrets/report")
def api_posture_secrets_report():
    return jsonify(dict(secrets_results))
