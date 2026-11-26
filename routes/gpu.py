"""GPU & VRAM endpoints (AI Workstation, Group A).

#1 status is read-only. Anything that acts (terminating a VRAM holder,
clearing a compute cache) is a separate POST that requires explicit
confirmation and goes through core.safety / core.processes.
"""
import threading

from flask import Blueprint, jsonify, request

from cleaners.compute_cache import clean as clean_compute_cache
from cleaners.processes import terminate, vram_holders
from scanners.compute_cache import scan as scan_compute_cache
from scanners.gpu import gpu_status, contention

bp = Blueprint("gpu", __name__)

# Tokens the server listed in its latest VRAM-holder report. The terminate
# action only accepts these, so a request cannot target an unlisted process.
_holders_lock = threading.Lock()
_last_holders = {"tokens": set()}


@bp.route("/api/gpu/status")
def api_gpu_status():
    """Per-GPU state. ?processes=1 adds the (slower) per-process join."""
    include = request.args.get("processes") in ("1", "true", "yes")
    try:
        return jsonify(gpu_status(include_processes=include))
    except Exception as e:      # never an error page for a missing GPU
        return jsonify({"gpus": [], "has_gpu": False, "has_dedicated_gpu": False,
                        "empty_state": "GPU information could not be read on this machine "
                                       "— CPU/RAM features still apply.",
                        "error": str(e), "read_only": True})


# ─── #3 GPU contention (advisory) ──────────────────────────────
@bp.route("/api/gpu/contention")
def api_gpu_contention():
    return jsonify(contention(gpu_status(include_processes=True)))


# ─── #4 Stale compute-cache cleaner ────────────────────────────
@bp.route("/api/compute-cache/scan")
def api_compute_cache_scan():
    return jsonify(scan_compute_cache())


@bp.route("/api/compute-cache/clean", methods=["POST"])
def api_compute_cache_clean():
    data = request.get_json(silent=True) or {}
    payload, code = clean_compute_cache(data.get("keys"), confirm=bool(data.get("confirm")))
    return jsonify(payload), code


# ─── #2 VRAM reclaimer ─────────────────────────────────────────
@bp.route("/api/vram/holders")
def api_vram_holders():
    """Report first: who holds VRAM (or, with no GPU data, AI tools by RAM)."""
    report = gpu_status(include_processes=True)
    mode, rows = vram_holders(report)
    with _holders_lock:
        _last_holders["tokens"] = {r["token"] for r in rows if not r["protected"]}
    if mode == "vram":
        note = ("Processes holding GPU memory. Nothing is selected for you; likely-stale "
                "ones are flagged. Terminating frees their VRAM immediately but loses any "
                "unsaved work in them.")
    else:
        note = ((report.get("empty_state") or "Per-process VRAM is not available here.")
                + " Showing AI-tool processes by RAM instead.")
    return jsonify({"mode": mode, "processes": rows, "note": note,
                    "per_process_vram": report.get("per_process_vram"),
                    "empty_state": report.get("empty_state", "")})


@bp.route("/api/vram/terminate", methods=["POST"])
def api_vram_terminate():
    data = request.get_json(silent=True) or {}
    with _holders_lock:
        allowed = set(_last_holders["tokens"])
    payload, code = terminate(data.get("tokens"), allowed,
                              confirm=bool(data.get("confirm")),
                              elevate=bool(data.get("elevate")))
    if code == 200:
        with _holders_lock:
            for d in payload["terminated"]:
                _last_holders["tokens"].discard(d["token"])
    return jsonify(payload), code
