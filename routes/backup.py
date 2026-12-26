"""Backup (v1.7 #2): one-way copy, preview first. See core/backup.py."""
from flask import Blueprint, jsonify, request

from core import backup

bp = Blueprint("backup", __name__)


def _reply(r):
    return jsonify(r), 200 if r.get("status") == "ok" else 400


@bp.route("/api/backup")
def api_backup():
    return jsonify({"label": backup.LABEL, "description": backup.DESCRIPTION, "job": backup.job(),
                    "saved": backup.load_job()})


@bp.route("/api/backup/preview", methods=["POST"])
def api_backup_preview():
    d = request.get_json(silent=True) or {}
    return _reply(backup.preview(d.get("source"), d.get("dest")))


@bp.route("/api/backup/start", methods=["POST"])
def api_backup_start():
    d = request.get_json(silent=True) or {}
    if d.get("confirm") is not True:
        return jsonify({"status": "error", "message": "Confirmation required."}), 400
    return _reply(backup.start(d.get("source"), d.get("dest"), d.get("preview_id")))


@bp.route("/api/backup/status")
def api_backup_status():
    return jsonify(backup.job())


@bp.route("/api/backup/save", methods=["POST"])
def api_backup_save():
    d = request.get_json(silent=True) or {}
    return _reply(backup.save_job(d.get("source"), d.get("dest")))
