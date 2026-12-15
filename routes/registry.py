"""Registry endpoints, kept only so older pages and scripts get an honest answer.

Registry scanning is not part of WindowZen: every endpoint reports
"not_available", with no findings, and changes nothing.
"""
from flask import Blueprint, jsonify

from scanners.registry import scan_registry, fix_registry

bp = Blueprint("registry", __name__)


@bp.route("/api/registry")
def api_registry():
    return jsonify(scan_registry())


@bp.route("/api/registry/scan", methods=["POST"])
def api_registry_scan():
    return jsonify(scan_registry())


@bp.route("/api/registry/fix", methods=["POST"])
def api_registry_fix():
    state = dict(scan_registry(), fixed_count=fix_registry(), remaining_issues=0)
    return jsonify(state)
