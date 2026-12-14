"""Reversible quarantine for files a scan flagged.

A quarantined file is MOVED here in an inert form (every byte XORed, no
extension), with its original path, size and SHA-256 kept in an index. It can
be put back byte-for-byte, because a signature match can be a false positive.
Nothing here is ever deleted except by the user's explicit "delete" action on
an item already in quarantine.

The original is removed only after the stored copy has been read back and its
hash matches. Protected Windows/program locations are refused (report only):
moving a system file on a false positive could stop the PC from starting.
"""
import hashlib
import json
import os
import threading
import uuid
from datetime import datetime

from core.appdata import secure_dir
from core.safety import check_deletable
from core.util import format_bytes, log_activity, log_undo, register_undo

_TABLE = bytes(b ^ 0xA5 for b in range(256))
_BLOCK = 1024 * 1024
_lock = threading.RLock()


def _dir():
    return secure_dir("quarantine", private=True)


def _load():
    try:
        with open(os.path.join(_dir(), "index.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def _save(rows):
    path = os.path.join(_dir(), "index.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=1)
    os.replace(path + ".tmp", path)


def items():
    with _lock:
        return [dict(r, size_fmt=format_bytes(r["size"])) for r in reversed(_load())]


def _transform(src, dst):
    """Copy src to dst (created new) XORed; returns SHA-256 of the WRITTEN bytes
    and of the read bytes as (read, written)."""
    read, written = hashlib.sha256(), hashlib.sha256()
    with open(src, "rb") as i, open(dst, "xb") as o:
        for block in iter(lambda: i.read(_BLOCK), b""):
            read.update(block)
            out = block.translate(_TABLE)
            written.update(out)
            o.write(out)
        o.flush()
        os.fsync(o.fileno())
    return read.hexdigest(), written.hexdigest()


def _decoded_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(_BLOCK), b""):
            h.update(block.translate(_TABLE))
    return h.hexdigest()


def refusal(path):
    """Why this file must stay where it is, or ''."""
    if os.path.islink(path) or not os.path.isfile(path):
        return "The file is no longer there."
    ok, reason = check_deletable(path)
    return "" if ok else f"{reason}. Reported only; the file was left in place."


def add(path, detection):
    """Move one file into quarantine. Returns its index row; raises OSError."""
    reason = refusal(path)
    if reason:
        raise OSError(reason)
    with _lock:
        st = os.stat(path)
        rows = _load()
        row = {"id": uuid.uuid4().hex, "path": os.path.abspath(path), "detection": detection,
               "size": st.st_size, "mtime": st.st_mtime,
               "quarantined_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        stored = os.path.join(_dir(), row["id"])
        try:
            row["sha256"] = _transform(path, stored)[0]
            if _decoded_hash(stored) != row["sha256"]:
                raise OSError("The quarantine copy could not be verified; the file was left in place.")
            _save(rows + [row])          # recorded before the original goes
            try:
                os.remove(path)
            except OSError:
                _save(rows)
                raise
        except OSError:
            if os.path.exists(stored):
                os.remove(stored)
            raise
    log_activity(f"Quarantined: {path} ({detection})", "SUCCESS")
    log_undo("quarantine", f"Quarantined {os.path.basename(path)} ({detection})", {"id": row["id"]})
    return row


def _free_name(path):
    stem, ext = os.path.splitext(path)
    candidate, n = path, 0
    while os.path.exists(candidate):
        n += 1
        candidate = f"{stem} (restored{f' {n}' if n > 1 else ''}){ext}"
    return candidate


def _find(rows, item_id):
    row = next((r for r in rows if r["id"] == item_id), None)
    if not row:
        raise OSError("That item is not in quarantine.")
    return row


def restore(item_id):
    """Put one file back, byte-for-byte. Never overwrites. Returns its path."""
    with _lock:
        rows = _load()
        row = _find(rows, item_id)
        stored = os.path.join(_dir(), row["id"])
        if _decoded_hash(stored) != row["sha256"]:
            raise OSError("The stored copy is damaged and was not restored.")
        os.makedirs(os.path.dirname(row["path"]), exist_ok=True)
        target = _free_name(row["path"])
        if _transform(stored, target)[1] != row["sha256"]:
            raise OSError("The file could not be written back correctly; it is still in quarantine.")
        os.utime(target, (row["mtime"], row["mtime"]))
        _save([r for r in rows if r["id"] != item_id])
        os.remove(stored)
    log_activity(f"Restored from quarantine: {target}", "WARN")
    return target


def delete(item_id):
    """Permanently delete one quarantined item (explicit user action)."""
    with _lock:
        rows = _load()
        row = _find(rows, item_id)
        os.remove(os.path.join(_dir(), row["id"]))
        _save([r for r in rows if r["id"] != item_id])
    log_activity(f"Deleted from quarantine: {row['path']}", "SUCCESS")
    return row


@register_undo("quarantine")
def _undo(details):
    if not any(r["id"] == details.get("id") for r in items()):
        return True, "That file is no longer in quarantine"
    try:
        return True, f"Restored {restore(details.get('id', ''))}"
    except OSError as e:
        return False, str(e)
