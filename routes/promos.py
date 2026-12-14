"""First-party MTT product banner: promo list and open-in-system-browser.

Promos are read from static/branding/promos.json so they can be edited
without code changes. No third-party ad networks, no tracking.
"""
import json
import os
import webbrowser

from flask import Blueprint, jsonify, request, current_app

from core.util import log_activity

bp = Blueprint("promos", __name__)

# The existing brand-strip link, always allowed alongside the promo URLs.
BRAND_URL = "https://macrotechtitan.com"


def _load_list(name):
    path = os.path.join(current_app.static_folder, "branding", name)
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        log_activity(f"Could not read {name}: {e}", "WARN")
        return []
    return raw if isinstance(raw, list) else []


def _load_tools():
    """Useful free tools, edited in static/branding/useful_tools.json."""
    tools = []
    for t in _load_list("useful_tools.json"):
        if not isinstance(t, dict):
            continue
        row = {k: str(t.get(k, "")).strip() for k in ("category", "name", "what", "url")}
        if row["name"] and row["url"].startswith("https://"):
            tools.append(row)
    return tools


@bp.route("/api/useful-tools")
def api_useful_tools():
    return jsonify({"tools": _load_tools()})


def _load_promos():
    promos = []
    for p in _load_list("promos.json"):
        if not isinstance(p, dict):
            continue
        text, url = str(p.get("text", "")).strip(), str(p.get("url", "")).strip()
        if text and url.startswith(("https://", "http://")):
            promos.append({"text": text, "url": url})
    return promos


@bp.route("/api/promos")
def api_promos():
    return jsonify({"promos": _load_promos()})


@bp.route("/api/promos/open", methods=["POST"])
def api_promos_open():
    """Open a listed link in the system browser, not the app webview. Only URLs
    from promos.json, useful_tools.json or the brand link are accepted."""
    url = str((request.get_json(silent=True) or {}).get("url", ""))
    allowed = {p["url"] for p in _load_promos() + _load_tools()} | {BRAND_URL}
    if url not in allowed:
        return jsonify({"status": "error", "message": "URL is not a known promo link"}), 400
    try:
        opened = webbrowser.open(url, new=2)
    except webbrowser.Error as e:
        opened = False
        log_activity(f"Could not open promo link {url}: {e}", "WARN")
    if not opened:
        return jsonify({"status": "error", "message": "No system browser available"}), 500
    return jsonify({"status": "ok"})
