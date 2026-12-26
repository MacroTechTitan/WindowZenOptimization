"""System Protection helper (v1.7 #5a). See core/sysprotect.py.

There is deliberately no route that turns System Protection off or deletes
a restore point.
"""
from flask import Blueprint, jsonify, request

from core import sysprotect

bp = Blueprint("sysprotect", __name__)


def _confirmed():
    return (request.get_json(silent=True) or {}).get("confirm") is True


@bp.route("/api/system-protection/status")
def api_sp_status():
    return jsonify(sysprotect.status())


@bp.route("/api/system-protection/enable", methods=["POST"])
def api_sp_enable():
    if not _confirmed():
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    r = sysprotect.enable()
    return jsonify(r), 200 if r["status"] in ("ok", "declined") else 409


@bp.route("/api/system-protection/relaunch-admin", methods=["POST"])
def api_sp_relaunch():
    if not _confirmed():
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    r = sysprotect.relaunch_as_admin()
    return jsonify(r), 200 if r["status"] in ("ok", "declined") else 409
