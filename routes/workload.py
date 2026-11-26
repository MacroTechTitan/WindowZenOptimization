"""Workload visibility (AI Workstation, Group D: #16–#18).

#16 and #18 are read-only. #17 only raises an in-app alarm while watching a
drive; it never deletes anything.
"""
from flask import Blueprint, jsonify, request

from scanners.ai_ports import ai_ports
from scanners.ai_processes import ai_processes
from scanners.disk_guard import drives, watcher

bp = Blueprint("workload", __name__)


# ─── #16 AI process dashboard (report only) ────────────────────
@bp.route("/api/ai-processes")
def api_ai_processes():
    return jsonify(ai_processes())



# ─── #17 Disk-fills-mid-run guard (alarm only, never deletes) ──
@bp.route("/api/disk-guard")
def api_disk_guard():
    return jsonify({"drives": drives(), "watch": watcher.status(),
                    "note": "Watching only raises an alert — nothing is ever deleted."})


@bp.route("/api/disk-guard/watch", methods=["POST"])
def api_disk_guard_watch():
    data = request.get_json(silent=True) or {}
    wanted = (data.get("drive") or "").strip().rstrip("\\").upper()
    match = next((d for d in drives() if d["drive"].upper() == wanted), None)
    if not match:
        return jsonify({"status": "error", "message": "Pick one of the listed drives."}), 400
    try:
        gb = max(0.1, float(data.get("threshold_gb", 10)))
        pct = min(50.0, max(0.0, float(data.get("threshold_pct", 5))))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Thresholds must be numbers."}), 400
    return jsonify({"status": "ok", "watch": watcher.start(match["mountpoint"], gb, pct)})


@bp.route("/api/disk-guard/stop", methods=["POST"])
def api_disk_guard_stop():
    return jsonify({"status": "ok", "watch": watcher.stop()})



# ─── #18 Local-AI port / endpoint map (report only) ────────────
@bp.route("/api/ai-ports")
def api_ai_ports():
    return jsonify(ai_ports())
