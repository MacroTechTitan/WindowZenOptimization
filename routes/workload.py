"""Workload visibility (AI Workstation, Group D: #16–#18).

#16 and #18 are read-only. #17 only raises an in-app alarm while watching a
drive; it never deletes anything.
"""
from flask import Blueprint, jsonify

from scanners.ai_processes import ai_processes

bp = Blueprint("workload", __name__)


# ─── #16 AI process dashboard (report only) ────────────────────
@bp.route("/api/ai-processes")
def api_ai_processes():
    return jsonify(ai_processes())
