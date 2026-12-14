"""Scheduled maintenance (v1.5 #14): one opt-in Windows Scheduled Task."""
from flask import Blueprint, jsonify, request

from cleaners import maintenance

bp = Blueprint("maintenance", __name__)


@bp.route("/api/schedule")
def api_schedule():
    return jsonify(maintenance.status())


@bp.route("/api/schedule/set", methods=["POST"])
def api_schedule_set():
    data = request.get_json(silent=True) or {}
    actions = data.get("actions")
    if not isinstance(actions, list) or not actions or not all(isinstance(a, str) for a in actions):
        return jsonify({"status": "error", "message": "Choose at least one action."}), 400
    if data.get("confirm") is not True:
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    r = maintenance.create(actions, data.get("frequency"), data.get("day"), data.get("time"))
    return jsonify(r), 200 if r["status"] == "ok" else 409


@bp.route("/api/schedule/remove", methods=["POST"])
def api_schedule_remove():
    if (request.get_json(silent=True) or {}).get("confirm") is not True:
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    r = maintenance.remove()
    return jsonify(r), 200 if r["status"] == "ok" else 409
