"""Utilities page: notes, checksums, password generator, specs, Recycle Bin."""
import hashlib
import os
import secrets
import string

from flask import Blueprint, jsonify, request

from cleaners import recyclebin
from core.appdata import data_dir
from core.util import format_bytes
from scanners.specs import specs_text

bp = Blueprint("utilities", __name__)

MAX_NOTES = 1024 * 1024


def _error(message, code=400):
    return jsonify({"status": "error", "message": message}), code


# ─── Notes ─────────────────────────────────────────────────────
def notes_path():
    return os.path.join(data_dir(), "notes.txt")


@bp.route("/api/notes")
def api_notes():
    try:
        with open(notes_path(), encoding="utf-8", newline="") as f:
            return jsonify({"status": "ok", "text": f.read(), "path": notes_path()})
    except FileNotFoundError:
        return jsonify({"status": "ok", "text": "", "path": notes_path()})
    except (OSError, ValueError) as e:
        return _error(f"Your notes could not be read: {e}", 500)


@bp.route("/api/notes", methods=["POST"])
def api_notes_save():
    text = (request.get_json(silent=True) or {}).get("text")
    if not isinstance(text, str):
        return _error("Nothing to save.")
    if len(text.encode("utf-8", "replace")) > MAX_NOTES:
        return _error("Notes are limited to 1 MB. Your last change was not saved.", 413)
    tmp = notes_path() + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", errors="replace", newline="") as f:
            f.write(text)
        os.replace(tmp, notes_path())       # the old notes stay intact until the new ones are complete
    except OSError as e:
        return _error(f"Your notes were not saved: {e}", 500)
    return jsonify({"status": "ok"})


# ─── Checksums ─────────────────────────────────────────────────
ALGORITHMS = {"md5": "MD5", "sha1": "SHA-1", "sha256": "SHA-256"}


def checksums(chunks):
    hashes = {name: hashlib.new(name, usedforsecurity=False) for name in ALGORITHMS}
    for chunk in chunks:
        for h in hashes.values():
            h.update(chunk)
    return {name: h.hexdigest() for name, h in hashes.items()}


def _chunks(path):
    with open(path, "rb") as f:
        while block := f.read(1024 * 1024):
            yield block


def compare(expected, sums):
    """None when nothing was given, else {match, algorithm, message}."""
    want = "".join(str(expected or "").split()).lower()
    if not want:
        return None
    name = {32: "md5", 40: "sha1", 64: "sha256"}.get(len(want))
    if not name or any(c not in string.hexdigits for c in want):
        return {"match": False, "algorithm": "",
                "message": "That is not an MD5, SHA-1 or SHA-256 value, so it could not be compared."}
    ok = secrets.compare_digest(want, sums[name])
    return {"match": ok, "algorithm": ALGORITHMS[name],
            "message": f"{ALGORITHMS[name]} matches." if ok else
            f"{ALGORITHMS[name]} does NOT match. This is not the same data the checksum was made from."}


@bp.route("/api/util/checksum", methods=["POST"])
def api_checksum():
    data = request.get_json(silent=True) or {}
    if data.get("path"):
        path = str(data["path"]).strip().strip('"')
        if not os.path.isabs(path) or not os.path.isfile(path):
            return _error("That file was not found.")
        try:
            sums, size = checksums(_chunks(path)), os.path.getsize(path)
        except OSError as e:
            return _error(f"The file could not be read: {e.strerror or e}")
        what = os.path.basename(path)
    elif isinstance(data.get("text"), str) and data["text"]:
        raw = data["text"].encode("utf-8", "replace")
        sums, size, what = checksums([raw]), len(raw), "Text"
    else:
        return _error("Enter text or choose a file.")
    return jsonify({"status": "ok", "what": what, "size_fmt": format_bytes(size), "sums": sums,
                    "compare": compare(data.get("expected"), sums)})


# ─── Passwords ─────────────────────────────────────────────────
CHARSETS = {"upper": string.ascii_uppercase, "lower": string.ascii_lowercase, "digits": string.digits,
            "symbols": "!@#$%^&*()-_=+[]{};:,.?/"}


def generate_password(length, sets):
    """Uniformly random over every password that contains each chosen set."""
    pools = [CHARSETS[s] for s in sets]
    alphabet = "".join(pools)
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if all(any(c in pool for c in pw) for pool in pools):
            return pw


@bp.route("/api/util/password", methods=["POST"])
def api_password():
    data = request.get_json(silent=True) or {}
    sets = [s for s in CHARSETS if s in (data.get("sets") or [])]
    length = data.get("length")
    if not sets:
        return _error("Choose at least one kind of character.")
    if not isinstance(length, int) or not 8 <= length <= 128:
        return _error("Choose a length from 8 to 128.")
    r = jsonify({"status": "ok", "password": generate_password(length, sets)})
    r.headers["Cache-Control"] = "no-store"
    return r


# ─── Specs, Recycle Bin ────────────────────────────────────────
@bp.route("/api/util/specs")
def api_specs():
    return jsonify({"text": specs_text()})


@bp.route("/api/util/recycle-bin")
def api_bin():
    size, items, ok = recyclebin.measure()
    return jsonify({"bytes": size, "bytes_fmt": format_bytes(size), "items": items, "readable": ok})


@bp.route("/api/util/recycle-bin/empty", methods=["POST"])
def api_bin_empty():
    if (request.get_json(silent=True) or {}).get("confirm") is not True:
        return _error("Confirmation required.")
    return jsonify(recyclebin.empty())
