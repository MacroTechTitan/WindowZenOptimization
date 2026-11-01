"""Clutter Finder endpoints.

Scan/report are read-only. The single action — disable hibernation — needs
explicit confirmation of the Fast Startup trade-off.
"""
import os
import threading

from flask import Blueprint, jsonify, request

from core.util import log_activity
from core.safety import is_excluded_path
from scanners.clutter import scan_clutter, clutter_results, SECTIONS, default_downloads
from cleaners.hibernation import disable_hibernation

bp = Blueprint("clutter", __name__)


def _run(sections, downloads_dir):
    try:
        scan_clutter(sections, downloads_dir)
    except Exception as e:
        clutter_results.update({"status": "error", "message": str(e)})
        log_activity(f"Clutter scan failed: {e}", "ERROR")


@bp.route("/api/clutter/scan", methods=["POST"])
def api_clutter_scan():
    data = request.get_json(silent=True) or {}
    sections = data.get("sections") or list(SECTIONS)
    downloads_dir = (data.get("downloads_dir") or "").strip() or None
    if downloads_dir:
        excluded, reason = is_excluded_path(downloads_dir)
        if excluded or not os.path.isdir(downloads_dir):
            return jsonify({"status": "error",
                            "message": reason or "That folder does not exist."}), 400
    if clutter_results.get("status") == "scanning":
        return jsonify({"status": "already_running"})
    clutter_results.update({"status": "scanning"})
    threading.Thread(target=_run, args=(sections, downloads_dir), daemon=True).start()
    return jsonify({"status": "scanning", "sections": sections, "read_only": True})


@bp.route("/api/clutter/report")
def api_clutter_report():
    payload = dict(clutter_results)
    payload["default_downloads"] = default_downloads()
    return jsonify(payload)


@bp.route("/api/clutter/hibernation/disable", methods=["POST"])
def api_clutter_disable_hibernation():
    data = request.get_json(silent=True) or {}
    body, code = disable_hibernation(
        confirm=data.get("confirm") is True,
        acknowledge_fast_startup=data.get("acknowledge_fast_startup") is True)
    return jsonify(body), code
