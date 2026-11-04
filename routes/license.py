"""License / entitlement endpoints. The key itself is never returned."""
from flask import Blueprint, jsonify, request

from core.entitlements import entitlements, set_license_key, clear_license_key
from core.util import log_activity

bp = Blueprint("license", __name__)


@bp.route("/api/entitlements")
def api_entitlements():
    return jsonify(entitlements())


@bp.route("/api/license", methods=["POST"])
def api_license_set():
    key = str((request.get_json(silent=True) or {}).get("key", ""))
    ok, reason = set_license_key(key)
    if not ok:
        return jsonify({"status": "error", "message": reason, **entitlements()}), 400
    log_activity("Pro license activated", "SUCCESS")
    return jsonify({"status": "ok", **entitlements()})


@bp.route("/api/license", methods=["DELETE"])
def api_license_clear():
    clear_license_key()
    log_activity("License key removed", "INFO")
    return jsonify({"status": "ok", **entitlements()})
