"""Honest guidance (AI Workstation, Group E: #19–#20). Report only —
itemised flags, never a single score; every fix is the user's to trigger."""
from flask import Blueprint, jsonify

from scanners.readiness import readiness_report

bp = Blueprint("readiness", __name__)


# ─── #19 AI-readiness report ───────────────────────────────────
@bp.route("/api/ai-readiness")
def api_ai_readiness():
    return jsonify(readiness_report())
