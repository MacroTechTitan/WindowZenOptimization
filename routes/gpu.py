"""GPU & VRAM endpoints (AI Workstation, Group A).

#1 status is read-only. Anything that acts (terminating a VRAM holder,
clearing a compute cache) is a separate POST that requires explicit
confirmation and goes through core.safety / core.processes.
"""
from flask import Blueprint, jsonify, request

from scanners.gpu import gpu_status

bp = Blueprint("gpu", __name__)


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
