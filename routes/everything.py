"""Scan Everything + One-Click Optimize endpoints (v1.4).

Scan is report-only. Optimize is the separate, explicit second action: it
needs confirm=true and acts only on finding ids from the latest scan, using
the plan recorded server-side for each id (cleaners/everything.py).
"""
import threading

from flask import Blueprint, jsonify, request

from cleaners import everything
from core.util import format_bytes

bp = Blueprint("everything", __name__)


@bp.route("/api/everything/scan", methods=["POST"])
def api_everything_scan():
    if everything.scan_state.get("status") in ("scanning", "starting"):
        return jsonify({"status": "already_running"})
    if everything.optimize_state.get("status") in ("running", "starting"):
        return jsonify({"status": "error", "message": "Optimize is running — wait for it to finish."}), 409
    # "starting" until the worker thread takes over (it refuses a second run
    # only while "scanning"), so a poll right after this never reads "idle".
    everything.scan_state.update({"status": "starting", "progress": 0, "current": "Starting…"})
    threading.Thread(target=everything.run_scan, daemon=True).start()
    return jsonify({"status": "scanning", "read_only": True})


@bp.route("/api/everything/status")
def api_everything_status():
    with everything._lock:
        payload = dict(everything.scan_state)
    if payload.get("status") == "starting":
        payload["status"] = "scanning"
    return jsonify(payload)


@bp.route("/api/optimize", methods=["POST"])
def api_optimize():
    data = request.get_json(silent=True) or {}
    if data.get("confirm") is not True:
        return jsonify({"status": "error",
                        "message": "Confirmation required — review the list, then send confirm=true."}), 400
    ids = data.get("ids") or []
    if not ids:
        return jsonify({"status": "error", "message": "Nothing selected."}), 400
    if everything.scan_state.get("status") in ("scanning", "starting"):
        return jsonify({"status": "error", "message": "A scan is still running."}), 409
    if everything.optimize_state.get("status") in ("running", "starting"):
        return jsonify({"status": "already_running"})
    everything.optimize_state.update({"status": "starting", "progress": 0, "current": "Starting…",
                                      "result": None, "message": ""})
    threading.Thread(target=everything.run_optimize,
                     args=(ids, data.get("proceed_without_restore_point") is True),
                     daemon=True).start()
    return jsonify({"status": "started", "count": len(ids)})


@bp.route("/api/optimize/status")
def api_optimize_status():
    with everything._lock:
        payload = dict(everything.optimize_state)
    if payload.get("status") == "starting":
        payload["status"] = "running"
    r = payload.get("result") or {}
    payload["bytes_total_fmt"] = format_bytes(int(r.get("bytes_total") or 0))
    return jsonify(payload)
