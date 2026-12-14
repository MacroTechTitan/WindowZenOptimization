"""Update check, verified download and user-confirmed install."""
from flask import Blueprint, jsonify, request

from core import updater

bp = Blueprint("updates", __name__)


@bp.route("/api/updates/check")
def api_updates_check():
    return jsonify(updater.check())


@bp.route("/api/updates/remind", methods=["POST"])
def api_updates_remind():
    version = str((request.get_json(silent=True) or {}).get("version", ""))
    if not version:
        return jsonify({"status": "error", "message": "No version given."}), 400
    return jsonify({"status": "ok", "until": updater.remind_later(version)})


@bp.route("/api/updates/download", methods=["POST"])
def api_updates_download():
    request.get_json(silent=True)
    if not request.is_json:
        return jsonify({"status": "error", "message": "Bad request."}), 400
    try:
        return jsonify({**updater.start_download(), "ok": True})
    except updater.UpdateError as e:
        return jsonify({"status": "error", "message": str(e)}), 409


@bp.route("/api/updates/status")
def api_updates_status():
    return jsonify(updater.status())


@bp.route("/api/updates/install", methods=["POST"])
def api_updates_install():
    if (request.get_json(silent=True) or {}).get("confirm") is not True:
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    try:
        out = updater.launch()
    except updater.UpdateError as e:
        return jsonify({"status": "error", "message": str(e)}), 409
    except OSError as e:
        return jsonify({"status": "error", "message": f"Windows did not open the installer: {e.strerror or e}"}), 500
    return jsonify({**out, "closing": updater.close_app_soon()})
