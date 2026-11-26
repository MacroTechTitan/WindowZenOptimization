"""Honest guidance (AI Workstation, Group E: #19–#20). Report only —
itemised flags, never a single score; every fix is the user's to trigger."""
from flask import Blueprint, jsonify, request

from scanners.readiness import readiness_report, prerun_checklist

bp = Blueprint("readiness", __name__)


# ─── #19 AI-readiness report ───────────────────────────────────
@bp.route("/api/ai-readiness")
def api_ai_readiness():
    return jsonify(readiness_report())



# ─── #20 Pre-run checklist (one click, report only) ────────────
@bp.route("/api/prerun-check")
def api_prerun_check():
    drive = (request.args.get("drive") or "").strip() or None
    if drive and (len(drive.rstrip(":\\")) != 1 or not drive[0].isalpha()):
        return jsonify({"status": "error", "message": "Drive must look like C: or D:."}), 400
    return jsonify(prerun_checklist(drive=drive[0].upper() + ":" if drive else None))
