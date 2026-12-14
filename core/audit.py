"""The audit trail: core.activity_log and the activity feed, kept on disk.

core.activity_log and core.state hold the current run in memory. This module
only subscribes to them (it is not a second log) and appends one line per
event to a file in the user's own data folder, so the trail survives a restart
and includes scheduled runs that happened while the app was closed.

What is stored: time, what ran, its result and totals. The per-file lists of
an operation stay in memory only, so this file does not build up a list of the
user's files. A message may still name an item. The user can clear it.
"""
import json
import os
import threading
from datetime import datetime

from core.appdata import data_dir
from core.util import audit_sinks

MAX_BYTES = 2 * 1024 * 1024        # oldest half is dropped beyond this
_lock = threading.Lock()
_enabled = False


def path():
    return os.path.join(data_dir(), "audit.jsonl")


def enable():
    """Start keeping the trail. Called by the app once it has loaded."""
    global _enabled
    if not _enabled:
        _enabled = True
        audit_sinks.append(record)


def record(kind, what, status="", detail="", **extra):
    """Append one event. Never raises: logging must not break an action."""
    if not _enabled:
        return
    row = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "what": str(what)[:500],
           "status": str(status), "detail": str(detail)[:500], **extra}
    try:
        with _lock:
            with open(path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            if os.path.getsize(path()) > MAX_BYTES:
                _trim()
    except OSError:
        pass


def _trim():
    with open(path(), encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    tmp = path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(lines[len(lines) // 2:])
    os.replace(tmp, path())


def record_operation(entry):
    record("operation", entry.get("label", ""), entry.get("status", ""), entry.get("message", ""),
           count=entry["totals"]["count"], bytes=entry["totals"]["bytes"], operation=entry.get("operation", ""),
           started=entry.get("started_at", ""))


def read(text="", kind="", since="", limit=0):
    """Newest first. ``since`` is an ISO date (inclusive)."""
    try:
        with _lock, open(path(), encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return []
    text = text.lower()
    out = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or (kind and row.get("kind") != kind):
            continue
        if since and row.get("time", "") < since:
            break
        if text and text not in f"{row.get('what')} {row.get('detail')} {row.get('status')}".lower():
            continue
        out.append(row)
        if limit and len(out) >= limit:
            break
    return out


def clear():
    with _lock:
        try:
            os.remove(path())
        except FileNotFoundError:
            pass
    record("activity", "Audit log cleared by the user")


def to_csv(rows):
    import csv
    import io

    def cell(v):
        v = str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v     # a spreadsheet must not run it
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Time", "Type", "What", "Result", "Details", "Items", "Bytes"])
    for r in rows:
        w.writerow([cell(r.get(k, "")) for k in ("time", "kind", "what", "status", "detail", "count", "bytes")])
    return buf.getvalue()


def to_text(rows):
    return "MTT Windows Infinite Optimizer: audit log\n\n" + "\n".join(
        f"{r.get('time', '')}  [{r.get('status') or r.get('kind', '')}] {r.get('what', '')}"
        + (f": {r['detail']}" if r.get("detail") else "") for r in rows) + "\n"
