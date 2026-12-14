"""Background service / scheduled-task audit and its reversible switch-off."""
from flask import Blueprint, jsonify, request

from cleaners import background as cb
from core.appdata import is_elevated
from scanners import background as bg

bp = Blueprint("background", __name__)


def _keys():
    data = request.get_json(silent=True) or {}
    keys = data.get("keys")
    if data.get("confirm") is not True:
        return None, "Confirmation required."
    if not isinstance(keys, list) or not keys:
        return None, "Nothing selected."
    return keys, ""


@bp.route("/api/background/scan")
def api_background_scan():
    return jsonify({**bg.audit(), "elevated": is_elevated()})


@bp.route("/api/background/disable", methods=["POST"])
def api_background_disable():
    keys, err = _keys()
    if err:
        return jsonify({"status": "error", "message": err}), 400
    d = bg.audit()                      # decide on a fresh audit, not the browser's copy
    offered = {r["key"]: r for r in d["services"] + d["tasks"]}
    return jsonify(cb.apply(keys, "disable", offered))


@bp.route("/api/background/restore", methods=["POST"])
def api_background_restore():
    keys, err = _keys()
    if err:
        return jsonify({"status": "error", "message": err}), 400
    return jsonify(cb.apply(keys, "restore"))
