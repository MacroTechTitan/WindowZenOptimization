"""Downloadable activity-log endpoints.

Read-only: these routes report what the destructive features already did.
Nothing here deletes, and nothing here can start an operation.
"""
import json
import os

from flask import Blueprint, jsonify, request, Response

from core import activity_log, audit

bp = Blueprint("activity_log", __name__)


@bp.route("/api/activity-log/recent")
def api_activity_log_recent():
    """The last N operations, newest first.

    Per-item paths are omitted unless ?items=1 — the summary panel and the
    history list only need counts, and this endpoint is polled.
    """
    try:
        limit = int(request.args.get("limit", 10))
    except (TypeError, ValueError):
        limit = 10
    include_items = request.args.get("items") in ("1", "true", "yes")
    operations = activity_log.recent(limit=limit, include_items=include_items)
    # ?check=1: mark which recorded paths are still on disk, so the summary
    # only offers "Open location" where there is something to open.
    if include_items and request.args.get("check") in ("1", "true", "yes"):
        _annotate_existence(operations)
    return jsonify({
        "operations": operations,
        "count": len(operations),
    })


def _annotate_existence(operations):
    """Add ``exists`` / ``folder_exists`` to every item, skipped and error row.

    Works on the copies ``activity_log.recent`` returns, never the live log.
    """
    for op in operations:
        for sec in op.get("sections", []):
            for row in (sec.get("items", []) + sec.get("skipped", [])
                        + sec.get("errors", [])):
                path = row.get("path") or ""
                if not path or path.startswith("("):     # "(batch)" pseudo-paths
                    row["exists"] = row["folder_exists"] = False
                    continue
                row["exists"] = os.path.exists(path)
                row["folder_exists"] = os.path.isdir(os.path.dirname(path))


@bp.route("/api/activity-log/download")
def api_activity_log_download():
    """Download the most recent operation (or all of them) as a file.

    ?format=txt|json   txt is human-readable, json is the structured entry
    ?scope=latest|all  latest is the default
    """
    fmt = (request.args.get("format") or "txt").lower()
    if fmt not in ("txt", "json"):
        return jsonify({"status": "error",
                        "message": "format must be txt or json"}), 400

    scope = (request.args.get("scope") or "latest").lower()
    if scope == "all":
        entries = activity_log.recent(limit=activity_log.MAX_OPERATIONS,
                                      include_items=True)
    else:
        latest = activity_log.latest(include_items=True)
        entries = [latest] if latest else []

    if not entries:
        return jsonify({
            "status": "empty",
            "message": ("No destructive operation has run yet in this session, "
                        "so there is nothing to download."),
        }), 404

    if fmt == "json":
        payload = entries[0] if scope != "all" else entries
        body = json.dumps(payload, indent=2)
        mimetype = "application/json"
    else:
        body = activity_log.to_text(entries)
        mimetype = "text/plain"

    name = activity_log.filename(entries if scope == "all" else entries[0], fmt)
    return Response(body, mimetype=mimetype, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store",
    })


# ─── The trail kept on disk (System Audit Log page) ────────────
def _audit_rows(limit=0):
    q = request.args
    return audit.read(q.get("q", ""), q.get("kind", ""), q.get("since", ""), limit)


@bp.route("/api/audit")
def api_audit():
    rows = _audit_rows()
    return jsonify({"rows": rows[:500], "total": len(rows), "path": audit.path()})


@bp.route("/api/audit/export")
def api_audit_export():
    fmt = (request.args.get("format") or "txt").lower()
    render = {"txt": (audit.to_text, "text/plain"), "csv": (audit.to_csv, "text/csv"),
              "json": (lambda r: json.dumps(r, indent=2, ensure_ascii=False), "application/json")}.get(fmt)
    if not render:
        return jsonify({"status": "error", "message": "format must be txt, csv or json"}), 400
    return Response(render[0](_audit_rows()), content_type=f"{render[1]}; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{activity_log.filename([], fmt).replace("activity", "audit")}"',
        "Cache-Control": "no-store"})


@bp.route("/api/audit/clear", methods=["POST"])
def api_audit_clear():
    if (request.get_json(silent=True) or {}).get("confirm") is not True:
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    audit.clear()
    return jsonify({"status": "ok"})
