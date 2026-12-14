"""Drive health report and Windows' own retrim."""
from flask import Blueprint, jsonify, request

from scanners import drives

bp = Blueprint("drives", __name__)


@bp.route("/api/drives")
def api_drives():
    return jsonify(drives.report())


@bp.route("/api/drives/job", methods=["GET"])
def api_drives_job():
    return jsonify(drives.job())


@bp.route("/api/drives/job", methods=["POST"])
def api_drives_start():
    data = request.get_json(silent=True) or {}
    action, letters = data.get("action"), data.get("letters")
    if action == "retrim" and data.get("confirm") is not True:
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    if not isinstance(letters, list):
        return jsonify({"status": "error", "message": "No drive selected."}), 400
    try:
        drives.start(action, [str(x) for x in letters])
    except ValueError as e:
        return jsonify({"status": "error", "message": str(e)}), 409
    return jsonify({"status": "ok"})
