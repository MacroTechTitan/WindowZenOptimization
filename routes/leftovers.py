"""Unused-app report and leftover finder (v1.5 #7)."""
import os

from flask import Blueprint, jsonify, request

from cleaners.ai_storage import recycle_selected
from scanners import leftovers, unused

bp = Blueprint("leftovers", __name__)


@bp.route("/api/apps/unused")
def api_apps_unused():
    months = request.args.get("months", 6, type=int)
    return jsonify(unused.report(months=min(max(months, 1), 60)))


@bp.route("/api/leftovers/scan", methods=["POST"])
def api_leftovers_scan():
    if not request.is_json:
        return jsonify({"status": "error", "message": "JSON request required."}), 400
    leftovers.start()
    return jsonify({"status": "scanning"})


@bp.route("/api/leftovers/report")
def api_leftovers_report():
    return jsonify(leftovers.results)


@bp.route("/api/leftovers/remove", methods=["POST"])
def api_leftovers_remove():
    data = request.get_json(silent=True) or {}
    catalog = {r["path"]: {"paths": [r["path"]], "bytes": r["bytes"], "sizes": {r["path"]: r["bytes"]},
                           "label": r["path"]} for r in leftovers.results["items"]}
    body, code = recycle_selected(data.get("ids"), catalog, "leftovers", "Leftover files",
                                  confirm=data.get("confirm") is True,
                                  proceed_without_restore_point=data.get("proceed_without_restore_point") is True,
                                  allow_permanent=data.get("allow_permanent") is True)
    if body.get("status") == "ok":
        leftovers.results["items"] = [r for r in leftovers.results["items"] if os.path.exists(r["path"])]
    return jsonify(body), code
