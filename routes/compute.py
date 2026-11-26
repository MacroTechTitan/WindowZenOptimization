"""System state for compute (AI Workstation, Group C: #11–#15).

Report first. Actions (trim RAM, switch power plan, suspend background apps)
need confirm=true, only touch what the server listed, and are recorded; the
two persistent toggles (#12, #13) store prior state for an exact restore and
register an undo entry.
"""
import threading

from flask import Blueprint, jsonify, request

from cleaners.processes import ram_processes, trim_ram, is_elevated, RAM_TRIM_NOTE

bp = Blueprint("compute", __name__)

_lock = threading.Lock()
_last = {"ram": set()}


# ─── #11 RAM / working-set reclaimer ───────────────────────────
@bp.route("/api/ram/processes")
def api_ram_processes():
    rows = ram_processes()
    with _lock:
        _last["ram"] = {r["token"] for r in rows if not r["protected"]}
    return jsonify({"processes": rows, "elevated": is_elevated(), "note": RAM_TRIM_NOTE})


@bp.route("/api/ram/trim", methods=["POST"])
def api_ram_trim():
    data = request.get_json(silent=True) or {}
    with _lock:
        allowed = set(_last["ram"])
    payload, code = trim_ram(data.get("tokens"), allowed, confirm=bool(data.get("confirm")),
                             standby=bool(data.get("standby")))
    return jsonify(payload), code
