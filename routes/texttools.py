"""Text Tools (v1.7 #4). Runs on this PC only; see core/texttools.py.

The app server listens on 127.0.0.1, so text sent here never leaves the
machine. Nothing pasted, opened or produced here is stored by the app.
"""
import os
import sys

from flask import Blueprint, jsonify, request

from core import texttools as tt
from core.util import log_activity

bp = Blueprint("texttools", __name__)


def _body():
    return request.get_json(silent=True) or {}


def _run(fn):
    try:
        out = fn(_body())
    except tt.TextError as e:
        return jsonify({"status": "error", "message": str(e)}), 400
    r = jsonify({"status": "ok", **(out if isinstance(out, dict) else {"result": out})})
    r.headers["Cache-Control"] = "no-store"
    return r


@bp.route("/api/text/email-clean", methods=["POST"])
def api_email_clean():
    return _run(lambda d: tt.clean_email(d.get("text"), d.get("strip_quotes", True) is not False,
                                         d.get("strip_signature", True) is not False,
                                         d.get("join_wrapped", True) is not False))


@bp.route("/api/text/combine", methods=["POST"])
def api_combine():
    return _run(lambda d: tt.combine_emails(d.get("sources"), d.get("keep_name", True) is not False))


@bp.route("/api/text/case", methods=["POST"])
def api_case():
    return _run(lambda d: tt.convert_case(d.get("text"), d.get("mode")))


@bp.route("/api/text/dedupe", methods=["POST"])
def api_dedupe():
    return _run(lambda d: tt.dedupe_lines(d.get("text"), d.get("trim", True) is not False,
                                          d.get("ignore_case") is True))


@bp.route("/api/text/find-replace", methods=["POST"])
def api_find_replace():
    return _run(lambda d: tt.find_replace(d.get("text"), d.get("find"), str(d.get("replace") or ""),
                                          d.get("regex") is True, d.get("ignore_case") is True,
                                          d.get("apply") is True))


@bp.route("/api/text/split", methods=["POST"])
def api_split():
    return _run(lambda d: tt.split_columns(d.get("text"), d.get("delimiter", "comma"), d.get("column"),
                                           d.get("header", True) is not False))


# ─── File in / file out (local files only) ─────────────────────
def read_text_file(path):
    path = str(path or "").strip().strip('"')
    if not path or not os.path.isabs(path) or not os.path.isfile(path):
        raise tt.TextError("That file was not found.")
    if os.path.getsize(path) > tt.MAX_TEXT:
        raise tt.TextError("Text tools take files up to 10 MB.")
    with open(path, "rb") as f:
        raw = f.read()
    if b"\x00" in raw[:4096] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise tt.TextError("That does not look like a text or CSV file.")
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            if enc == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return {"text": raw.decode(enc), "encoding": enc, "name": os.path.basename(path)}
        except UnicodeDecodeError:
            continue
    raise tt.TextError("The file's text encoding could not be read.")


@bp.route("/api/text/load", methods=["POST"])
def api_load():
    return _run(lambda d: read_text_file(d.get("path")))


@bp.route("/api/text/save", methods=["POST"])
def api_save():
    """Save through Windows' own Save dialog (desktop window). Without the
    window the page falls back to a browser download of the same text."""
    d = _body()
    text = d.get("text")
    if not isinstance(text, str) or not text:
        return jsonify({"status": "error", "message": "There is nothing to save."}), 400
    name = os.path.basename(str(d.get("filename") or "result.txt")) or "result.txt"
    webview = sys.modules.get("webview")
    if not webview or not getattr(webview, "windows", None):
        return jsonify({"status": "ok", "available": False})
    kinds = getattr(webview, "FileDialog", None)
    dialog = kinds.SAVE if kinds else webview.SAVE_DIALOG
    picked = webview.windows[0].create_file_dialog(dialog, save_filename=name)
    if isinstance(picked, (list, tuple)):
        picked = picked[0] if picked else ""
    if not picked:
        return jsonify({"status": "ok", "available": True, "saved": False})
    try:
        with open(picked, "w", encoding="utf-8-sig" if name.lower().endswith(".csv") else "utf-8",
                  newline="") as f:
            f.write(text)
    except OSError as e:
        return jsonify({"status": "error", "message": f"The file was not saved: {e.strerror or e}"}), 500
    log_activity(f"Text Tools result saved to {picked}", "INFO")
    return jsonify({"status": "ok", "available": True, "saved": True, "path": picked})
