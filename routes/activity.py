"""What's using this PC: processes by memory/CPU and their connections."""
import threading

from flask import Blueprint, jsonify, request

from cleaners.processes import terminate
from scanners import activity

bp = Blueprint("activity", __name__)

# Tokens from the latest list. End-task accepts only these, and terminate()
# re-checks identity, ownership and the critical-process denylist.
_lock = threading.Lock()
_listed = set()


@bp.route("/api/usage/processes")
def api_usage_processes():
    sort = "cpu" if request.args.get("sort") == "cpu" else "rss"
    data = activity.top_processes(sort=sort)
    with _lock:
        _listed.clear()
        _listed.update(p["token"] for p in data["processes"] if p["token"] and not p["protected"])
    return jsonify(data)


@bp.route("/api/usage/network")
def api_usage_network():
    return jsonify(activity.network_activity())


@bp.route("/api/usage/end-task", methods=["POST"])
def api_usage_end_task():
    """End ONE process the user picked. Never by name, never a batch."""
    data = request.get_json(silent=True) or {}
    with _lock:
        allowed = set(_listed)
    payload, code = terminate([str(data.get("token") or "")], allowed,
                              confirm=data.get("confirm") is True, label="Activity monitor")
    return jsonify(payload), code
