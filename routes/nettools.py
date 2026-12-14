"""Network measurement endpoints (read/diagnose only)."""
from flask import Blueprint, jsonify, request

from scanners import nettools

bp = Blueprint("nettools", __name__)


def _err(e, code=409):
    return jsonify({"status": "error", "message": str(e)}), code


@bp.route("/api/net/connection")
def api_net_connection():
    return jsonify(nettools.connection_info())


@bp.route("/api/net/public-ip", methods=["POST"])
def api_net_public_ip():
    if not request.is_json:
        return _err("Bad request.", 400)
    try:
        return jsonify({"status": "ok", **nettools.public_ip()})
    except (OSError, ValueError, nettools.NetToolError):
        return _err("Could not look up your public address. Check your internet connection.", 502)


@bp.route("/api/net/speed-test", methods=["GET"])
def api_net_speed_status():
    return jsonify(nettools.speed_status())


@bp.route("/api/net/speed-test", methods=["POST"])
def api_net_speed_start():
    if not request.is_json:
        return _err("Bad request.", 400)
    try:
        nettools.start_speed_test()
    except nettools.NetToolError as e:
        return _err(e)
    return jsonify({"status": "ok"})


@bp.route("/api/net/probe", methods=["GET"])
def api_net_probe_status():
    return jsonify(nettools.probe_status())


@bp.route("/api/net/probe", methods=["POST"])
def api_net_probe_start():
    data = request.get_json(silent=True) or {}
    if data.get("cancel"):
        nettools.cancel_probe()
        return jsonify({"status": "ok"})
    try:
        nettools.start_probe(str(data.get("kind", "")), str(data.get("host", "")))
    except nettools.NetToolError as e:
        return _err(e, 400)
    return jsonify({"status": "ok"})
