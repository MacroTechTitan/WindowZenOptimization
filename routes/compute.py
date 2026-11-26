"""System state for compute (AI Workstation, Group C: #11–#15).

Report first. Actions (trim RAM, switch power plan, suspend background apps)
need confirm=true, only touch what the server listed, and are recorded; the
two persistent toggles (#12, #13) store prior state for an exact restore and
register an undo entry.
"""
import atexit
import threading

from flask import Blueprint, jsonify, request

from cleaners.power import set_compute_plan, restore_plan
from cleaners.processes import (ram_processes, trim_ram, is_elevated, RAM_TRIM_NOTE,
                                quiet_candidates, quiet_suspend, quiet_resume,
                                resume_all_on_exit)
from scanners.power import power_report

bp = Blueprint("compute", __name__)

_lock = threading.Lock()
_last = {"ram": set(), "quiet": set()}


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


# ─── #12 Power-plan switch (reversible) ────────────────────────
@bp.route("/api/power-plan")
def api_power_plan():
    return jsonify(power_report())


@bp.route("/api/power-plan/set", methods=["POST"])
def api_power_plan_set():
    data = request.get_json(silent=True) or {}
    payload, code = set_compute_plan(data.get("target"), confirm=bool(data.get("confirm")))
    return jsonify(payload), code


@bp.route("/api/power-plan/restore", methods=["POST"])
def api_power_plan_restore():
    data = request.get_json(silent=True) or {}
    payload, code = restore_plan(confirm=bool(data.get("confirm")))
    return jsonify(payload), code


# ─── #13 Background-app quiet mode (suspend, never kill) ───────
# Never leave an app frozen after WindowZen exits normally.
atexit.register(resume_all_on_exit)


@bp.route("/api/quiet/candidates")
def api_quiet_candidates():
    report = quiet_candidates()
    with _lock:
        _last["quiet"] = {t for a in report["apps"] for t in a["tokens"]}
    return jsonify({**report,
                    "note": "Suspended apps are paused, not closed: they keep their memory and "
                            "windows and continue exactly where they were when resumed."})


@bp.route("/api/quiet/suspend", methods=["POST"])
def api_quiet_suspend():
    data = request.get_json(silent=True) or {}
    with _lock:
        allowed = set(_last["quiet"])
    payload, code = quiet_suspend(data.get("tokens"), allowed, confirm=bool(data.get("confirm")))
    return jsonify(payload), code


@bp.route("/api/quiet/resume", methods=["POST"])
def api_quiet_resume():
    data = request.get_json(silent=True) or {}
    payload, code = quiet_resume(confirm=bool(data.get("confirm")))
    return jsonify(payload), code
