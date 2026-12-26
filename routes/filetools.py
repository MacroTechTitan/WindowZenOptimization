"""File Tools (v1.7 #3): renamer, disk usage, empty folders, shredder.

Every state-changing call needs ``confirm: true`` and acts only on what a
preview or scan on this server listed. See core/filetools.py.
"""
from flask import Blueprint, jsonify, request

from core import filetools as ft

bp = Blueprint("filetools", __name__)


def _body():
    return request.get_json(silent=True) or {}


def _err(message, code=400):
    return jsonify({"status": "error", "message": message}), code


def _confirmed(d):
    return d.get("confirm") is True


# ─── (a) Batch renamer ─────────────────────────────────────────
@bp.route("/api/ftools/rename/preview", methods=["POST"])
def api_rename_preview():
    d = _body()
    try:
        return jsonify({"status": "ok", **ft.preview_rename(
            d.get("folder"), d.get("rules") or {}, bool(d.get("include_hidden")), d.get("collisions", "skip"))})
    except ValueError as e:
        return _err(str(e))
    except OSError as e:
        return _err(f"The folder could not be read: {e.strerror or e}")


@bp.route("/api/ftools/rename/apply", methods=["POST"])
def api_rename_apply():
    d = _body()
    if not _confirmed(d):
        return _err("Confirmation required.")
    r = ft.apply_rename(d.get("plan_id"))
    return jsonify(r), 200 if r["status"] == "ok" else 400


@bp.route("/api/ftools/rename/undo")
def api_rename_undo_info():
    return jsonify({"undo": ft.undo_info()})


@bp.route("/api/ftools/rename/undo", methods=["POST"])
def api_rename_undo():
    d = _body()
    if not _confirmed(d):
        return _err("Confirmation required.")
    r = ft.undo_rename(d.get("id"))
    return jsonify(r), 200 if r["status"] == "ok" else 400


# ─── (b) Disk usage — report only ──────────────────────────────
@bp.route("/api/ftools/usage/scan", methods=["POST"])
def api_usage_scan():
    r = ft.start_usage(_body().get("path"))
    return jsonify(r), 200 if r["status"] == "ok" else 400


@bp.route("/api/ftools/usage/status")
def api_usage_status():
    return jsonify(ft.usage_job())


@bp.route("/api/ftools/usage/node")
def api_usage_node():
    node = ft.usage_node(request.args.get("path"))
    if not node:
        return _err("That folder is not in the last scan. Scan it first.", 404)
    return jsonify({"status": "ok", **node})


# ─── (c) Empty folders ─────────────────────────────────────────
@bp.route("/api/ftools/empty/scan", methods=["POST"])
def api_empty_scan():
    r = ft.scan_empty(_body().get("path"))
    return jsonify(r), 200 if r["status"] == "ok" else 400


@bp.route("/api/ftools/empty/remove", methods=["POST"])
def api_empty_remove():
    d = _body()
    if not _confirmed(d):
        return _err("Confirmation required.")
    paths = d.get("paths")
    if not isinstance(paths, list) or not paths:
        return _err("Select at least one folder.")
    code, r = ft.remove_empty(paths, bool(d.get("proceed_without_restore_point")), d.get("allow_permanent") is True)
    return jsonify(r), code


# ─── (d) Secure shredder ───────────────────────────────────────
@bp.route("/api/ftools/shred/check", methods=["POST"])
def api_shred_check():
    ok, info = ft.shred_check(_body().get("path"))
    if not ok:
        return _err(info)
    return jsonify({"status": "ok", **info})


@bp.route("/api/ftools/shred", methods=["POST"])
def api_shred():
    d = _body()
    if not _confirmed(d):
        return _err("Confirmation required.")
    r = ft.shred(d.get("path"), d.get("confirm_name"))
    return jsonify(r), 200 if r["status"] == "ok" else 400
