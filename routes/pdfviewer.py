"""PDF Viewer (v1.7 #1): Maximus PDF's own viewer, embedded.

The viewer is Maximus PDF's static build, vendored under
static/vendor/maximus-pdf/ (see VENDORED.md there). It views, searches,
zooms, prints and saves a copy. It does not edit or annotate.

To show a PDF chosen by path, the file is handed to the viewer through a
one-time token URL on this local server: the browser never gets a route that
reads an arbitrary path, only the files the user opened here. Nothing is
uploaded anywhere.

If the vendored viewer is missing (a broken install), the page says so and
links to Maximus PDF instead of pretending to show anything.
"""
import mimetypes
import os
import secrets
import threading
from collections import OrderedDict
from urllib.parse import quote

from flask import Blueprint, abort, jsonify, request, send_file

from core.util import format_bytes, log_activity

bp = Blueprint("pdfviewer", __name__)

# The viewer loads its PDF.js worker as an ES module, which browsers refuse
# unless it is served as JavaScript. The Windows registry can map .mjs to
# something else, so set it explicitly.
mimetypes.add_type("text/javascript", ".mjs")

VIEWER_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "static", "vendor", "maximus-pdf")
VIEWER_URL = "/static/vendor/maximus-pdf/index.html"
MAXIMUS_PDF_URL = "https://pdf.macrotechtitan.com"
MAXIMUS_URL = "https://maximus.macrotechtitan.com"
MAX_OPEN = 20                     # tokens kept; the oldest is forgotten first

_lock = threading.Lock()
_open = OrderedDict()             # token -> absolute path


def viewer_available():
    return os.path.isfile(os.path.join(VIEWER_DIR, "index.html"))


def _error(message, code=400):
    return jsonify({"status": "error", "message": message}), code


def is_pdf(path):
    """True when the file starts like a PDF. Reads at most 1 KB."""
    try:
        with open(path, "rb") as f:
            return b"%PDF-" in f.read(1024)
    except OSError:
        return False


def register(path):
    token = secrets.token_urlsafe(18)
    with _lock:
        _open[token] = path
        while len(_open) > MAX_OPEN:
            _open.popitem(last=False)
    return token


def viewer_url(token, path):
    name = quote(os.path.basename(path) or "document.pdf")
    return f"{VIEWER_URL}?file=/api/pdf/file/{token}/{name}"


@bp.route("/api/pdf/status")
def api_pdf_status():
    return jsonify({"available": viewer_available(), "viewer_url": VIEWER_URL,
                    "maximus_pdf_url": MAXIMUS_PDF_URL, "maximus_url": MAXIMUS_URL,
                    "features": ["View", "Search", "Zoom", "Print", "Save a copy"]})


@bp.route("/api/pdf/open", methods=["POST"])
def api_pdf_open():
    if not viewer_available():
        return _error("The PDF viewer is not installed with this copy. Get Maximus PDF from "
                      f"{MAXIMUS_PDF_URL} instead.", 409)
    path = str((request.get_json(silent=True) or {}).get("path") or "").strip().strip('"')
    if not path:
        return _error("Choose a PDF file.")
    if not os.path.isabs(path) or not os.path.isfile(path):
        return _error("That file was not found.")
    if not is_pdf(path):
        return _error("That file is not a PDF.")
    path = os.path.abspath(path)
    token = register(path)
    try:
        size = format_bytes(os.path.getsize(path))
    except OSError:
        size = ""
    log_activity(f"PDF opened in the viewer: {os.path.basename(path)}", "INFO")
    return jsonify({"status": "ok", "url": viewer_url(token, path),
                    "name": os.path.basename(path), "size_fmt": size})


@bp.route("/api/pdf/visit", methods=["POST"])
def api_pdf_visit():
    """Open the Maximus or Maximus PDF site in the system browser. Only those two."""
    import webbrowser
    url = str((request.get_json(silent=True) or {}).get("url", ""))
    if url not in (MAXIMUS_URL, MAXIMUS_PDF_URL):
        return _error("That link is not offered here.")
    try:
        opened = webbrowser.open(url, new=2)
    except webbrowser.Error:
        opened = False
    if not opened:
        return _error("No web browser is available to open the link.", 500)
    return jsonify({"status": "ok"})


@bp.route("/api/pdf/file/<token>/<path:name>")
def api_pdf_file(token, name):
    with _lock:
        path = _open.get(token)
    if not path or not os.path.isfile(path):
        abort(404)
    r = send_file(path, mimetype="application/pdf", conditional=True, max_age=0)
    r.headers["Cache-Control"] = "no-store"
    return r
