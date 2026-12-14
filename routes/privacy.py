"""Privacy cleaner (v1.5 #12). Scan is read-only; clearing needs a selection,
confirmation and the shared restore-point gate."""
from flask import Blueprint, jsonify, request

from cleaners.privacy import clear, scan
from core import safety

bp = Blueprint("privacy", __name__)


@bp.route("/api/privacy/scan")
def api_privacy_scan():
    return jsonify(scan())


@bp.route("/api/privacy/clear", methods=["POST"])
def api_privacy_clear():
    data = request.get_json(silent=True) or {}
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids:
        return jsonify({"status": "error", "message": "Nothing selected."}), 400
    if data.get("confirm") is not True:
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    ok, payload = safety.guard_batch(ids, data.get("proceed_without_restore_point") is True,
                                     description="MTT Optimizer — before privacy clean")
    if not ok:
        return jsonify(payload), 409
    return jsonify(clear([str(i) for i in ids], restore_point=payload["restore_point"]))
