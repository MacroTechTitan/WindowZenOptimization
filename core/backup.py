"""Backup (v1.7 #2): one-way COPY of a folder to another location or a NAS.

THE RULE: this module never deletes, moves or removes any file, on the
source or on the destination. Not as an option, not on a schedule.

How that is enforced:

* Every robocopy command is built by ``build_command`` from a fixed list of
  copy flags, and ``assert_copy_only`` checks the finished argument list
  against an allowlist before anything runs. /MIR, /PURGE, /MOV and /MOVE
  (the robocopy switches that delete or move) are refused outright, and so is
  any switch that is not on the allowlist.
* /XX is always passed: files that exist only at the destination ("extra"
  files, e.g. ones since deleted from the source) are excluded from the job,
  so they are left exactly where they are.
* /XO skips a file when the destination copy is newer, so an edit made at the
  destination is never replaced by an older source file.

New and changed files are copied; everything else is left alone. A preview
(robocopy /L, list-only: it copies nothing) runs first and the copy itself
only starts after the user confirms that preview.
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime

from core import activity_log
from core.appdata import is_elevated, secure_dir
from core.safety import excluded_roots
from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import format_bytes, log_activity

LABEL = "Backup (one-way copy)"
DESCRIPTION = ("Backup (one-way copy to another location or NAS). This copies your files to the "
               "destination. It never deletes anything, here or at the destination.")

# Robocopy switches that delete or move files. Never issued; refused if they
# ever appear in a built command. /MOV and /MOVE move (copy + delete source),
# /PURGE and /MIR delete destination files that are not in the source.
FORBIDDEN = ("/MIR", "/PURGE", "/MOV", "/MOVE")

# Every switch a backup command may contain.
COPY_FLAGS = (
    "/E",            # include subfolders, empty ones too
    "/COPY:DAT",     # copy data, attributes and timestamps
    "/DCOPY:T",      # keep folder timestamps
    "/XO",           # skip a file when the destination copy is newer
    "/XX",           # leave files that exist only at the destination alone (not even listed)
    "/XJ",           # do not follow junctions (no loops, nothing outside the folder)
    "/FFT",          # 2-second time tolerance: NAS and FAT drives store coarse times
    "/R:2", "/W:5",  # retry a failed file twice, 5 s apart
    "/NP", "/NDL", "/NC", "/BYTES", "/FP", "/NJH",   # output format only
)
PREVIEW_FLAG = "/L"  # list only: robocopy copies nothing
ALLOWED = frozenset(COPY_FLAGS + (PREVIEW_FLAG,))

SAMPLE = 50                    # files shown in the preview
MAX_LOGGED = activity_log.MAX_ITEMS_PER_SECTION
PREVIEW_TTL = 60 * 60          # a preview older than this must be redone


def robocopy_exe():
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return os.path.join(root, "System32", "robocopy.exe")


class NotCopyOnly(ValueError):
    pass


def assert_copy_only(args):
    """Raise NotCopyOnly unless ``args`` is a copy-only robocopy command."""
    for a in args[3:]:
        flag = str(a).upper()
        if flag in FORBIDDEN or any(flag.startswith(f + ":") for f in FORBIDDEN):
            raise NotCopyOnly(f"Refused: {a} deletes or moves files. Backup only copies.")
        if flag not in ALLOWED:
            raise NotCopyOnly(f"Refused: {a} is not one of the backup's copy switches.")
    return args


def build_command(source, dest, preview):
    args = [robocopy_exe(), source, dest, *COPY_FLAGS]
    if preview:
        args.append(PREVIEW_FLAG)
    return assert_copy_only(args)


# ─── Validation ────────────────────────────────────────────────
def _norm(p):
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _inside(path, root):
    path, root = _norm(path), _norm(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _anchor(path):
    """The drive root (C:\\) or the UNC share (\\\\NAS\\share) holding ``path``."""
    drive = os.path.splitdrive(path)[0]
    return drive + os.sep if drive else ""


def validate(source, dest):
    """(ok, message, source, dest) with both paths cleaned up. Touches nothing."""
    source = str(source or "").strip().strip('"')
    dest = str(dest or "").strip().strip('"')
    if not source or not dest:
        return False, "Choose a folder to back up and a destination.", source, dest
    if not os.path.isabs(source) or not os.path.isdir(source):
        return False, "The folder to back up was not found.", source, dest
    if not os.path.isabs(dest):
        return False, r"Enter the full destination path, like D:\Backup or \\NAS\share\backup.", source, dest
    source, dest = os.path.abspath(source), os.path.abspath(dest)
    for root in excluded_roots():
        if _inside(source, root):
            return False, f"Windows and program folders ({root}) are not backed up here.", source, dest
        if _inside(dest, root):
            return False, f"The destination cannot be inside a Windows or program folder ({root}).", source, dest
    if _inside(dest, source):
        return False, "The destination cannot be inside the folder being backed up.", source, dest
    if _inside(source, dest):
        return False, "The folder being backed up cannot be inside the destination.", source, dest
    anchor = _anchor(dest)
    if not anchor or not os.path.isdir(anchor):
        return False, (f"The destination {anchor or dest} is not reachable. If it is a NAS or network share, "
                       "check that it is switched on and connected. Nothing was copied."), source, dest
    if os.path.exists(dest) and not os.path.isdir(dest):
        return False, "The destination is a file, not a folder.", source, dest
    return True, "", source, dest


# ─── Running robocopy ──────────────────────────────────────────
_FILE = re.compile(r"^\s*(\d+)\s+(\S.*?)\s*$")
_ERROR = re.compile(r"ERROR\s+(\d+)\s+\(0x[0-9A-Fa-f]+\)\s*(.*)$")
_TOTALS = re.compile(r":\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
_REASONS = {5: "permission denied", 32: "in use by another program", 53: "network path not found",
            64: "the network connection was lost", 67: "network name not found", 112: "the destination is full",
            1314: "a required privilege is missing"}


def parse(lines):
    """Robocopy output -> {files: [(path, bytes)], errors, totals}.

    Locale-independent: the summary is read by position (Dirs, Files, Bytes
    rows of six numbers), not by its translated labels.
    """
    files, errors, rows = [], [], []
    pending = None
    for line in lines:
        line = line.rstrip("\r\n")
        m = _ERROR.search(line)
        if m:
            code = int(m.group(1))
            pending = {"code": code, "path": m.group(2).split(" ", 2)[-1] if m.group(2) else "",
                       "error": _REASONS.get(code, f"Windows error {code}")}
            errors.append(pending)
            continue
        t = _TOTALS.search(line)
        if t and not _FILE.match(line):
            rows.append([int(x) for x in t.groups()])
            continue
        f = _FILE.match(line)
        if f and (":" in f.group(2) or f.group(2).startswith("\\\\")):
            files.append((f.group(2), int(f.group(1))))
            pending = None
            continue
        if pending and line.strip() and not pending.get("detail"):
            pending["detail"] = line.strip()
    totals = {}
    if len(rows) >= 3:
        for key, row in (("dirs", rows[0]), ("files", rows[1]), ("bytes", rows[2])):
            totals[key] = dict(zip(("total", "copied", "skipped", "mismatch", "failed", "extras"), row))
    return {"files": files, "errors": errors, "totals": totals}


def execute(source, dest, preview, on_file=None, popen=subprocess.Popen):
    """Run one robocopy job. Returns the parsed result plus rc and the command."""
    args = build_command(source, dest, preview)
    lines = []
    proc = popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                 encoding="oem" if IS_WINDOWS else "utf-8", errors="replace",
                 creationflags=_WIN_NO_WINDOW)
    try:
        for line in proc.stdout:
            lines.append(line)
            if on_file and _FILE.match(line):
                on_file(line.strip())
    finally:
        proc.stdout.close()
    rc = proc.wait()
    out = parse(lines)
    out.update(rc=rc, command=args, ok=rc < 8)
    return out


def summarize(parsed, preview):
    t = parsed.get("totals") or {}
    files, size = t.get("files", {}), t.get("bytes", {})
    listed = parsed.get("files") or []
    count = files.get("copied", len(listed))
    nbytes = size.get("copied", sum(b for _, b in listed))
    return {"files": count, "bytes": nbytes, "bytes_fmt": format_bytes(nbytes),
            "skipped": files.get("skipped", 0), "failed": files.get("failed", 0),
            "errors": parsed.get("errors", [])[:50], "error_count": len(parsed.get("errors", [])),
            "sample": [{"path": p, "bytes": b, "bytes_fmt": format_bytes(b)} for p, b in listed[:SAMPLE]]
            if preview else []}


# ─── Preview + confirmed run (one at a time) ───────────────────
_lock = threading.Lock()
_preview = {}
_job = {"status": "idle"}


def job():
    with _lock:
        return dict(_job)


def preview(source, dest, run=execute):
    ok, message, source, dest = validate(source, dest)
    if not ok:
        return {"status": "error", "message": message}
    if job().get("status") == "running":
        return {"status": "error", "message": "A backup is already running."}
    try:
        parsed = run(source, dest, True)
    except (OSError, NotCopyOnly) as e:
        return {"status": "error", "message": f"The preview could not run: {e}"}
    if not parsed["ok"]:
        s = summarize(parsed, True)
        why = s["errors"][0]["error"] if s["errors"] else f"robocopy exit code {parsed['rc']}"
        return {"status": "error", "message": f"The preview failed: {why}. Nothing was copied.", **s}
    s = summarize(parsed, True)
    token = os.urandom(8).hex()
    with _lock:
        _preview.clear()
        _preview.update(token=token, source=source, dest=dest, at=time.time(), files=s["files"])
    msg = (f"{s['files']:,} file(s), {s['bytes_fmt']}, would be copied to {dest}. "
           f"{s['skipped']:,} unchanged file(s) would be skipped. Nothing has been copied yet."
           if s["files"] else f"Nothing new or changed to copy. {s['skipped']:,} file(s) already match.")
    return {"status": "ok", "preview_id": token, "source": source, "dest": dest, "message": msg, **s}


def start(source, dest, preview_id, run=execute, background=True):
    """Start the copy that ``preview_id`` previewed. Refused without one."""
    ok, message, source, dest = validate(source, dest)
    if not ok:
        return {"status": "error", "message": message}
    with _lock:
        p = dict(_preview)
        if _job.get("status") == "running":
            return {"status": "error", "message": "A backup is already running."}
        if (not preview_id or p.get("token") != preview_id or _norm(p.get("source", "")) != _norm(source)
                or _norm(p.get("dest", "")) != _norm(dest) or time.time() - p.get("at", 0) > PREVIEW_TTL):
            return {"status": "error", "message": "Preview the backup first, then confirm it."}
        _preview.clear()
        _job.clear()
        _job.update(status="running", source=source, dest=dest, done=0, expected=p.get("files", 0),
                    current="", started=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if background:
        threading.Thread(target=_run_job, args=(source, dest, run), daemon=True).start()
    else:
        _run_job(source, dest, run)
    return {"status": "ok", "message": "Backup started."}


def _progress(line):
    with _lock:
        _job["done"] = _job.get("done", 0) + 1
        _job["current"] = line[-160:]


def _run_job(source, dest, run):
    try:
        parsed = run(source, dest, False, _progress)
        result = record(source, dest, parsed)
        with _lock:
            _job.update(status="complete" if parsed["ok"] else "failed", result=result,
                        message=result["message"], current="")
    except Exception as e:                    # the page must always see an end state
        log_activity(f"Backup failed: {e}", "ERROR")
        with _lock:
            _job.update(status="failed", message=f"The backup could not run: {e}", current="")


def record(source, dest, parsed, scheduled=False):
    """Log a finished copy to the activity log, audit trail and debug log."""
    s = summarize(parsed, False)
    if parsed["ok"]:
        msg = (f"Copied {s['files']:,} file(s), {s['bytes_fmt']}, to {dest}. "
               f"{s['skipped']:,} unchanged file(s) skipped. Nothing was deleted.")
        if s["error_count"]:
            msg += f" {s['error_count']} file(s) could not be copied."
    else:
        why = s["errors"][0]["error"] if s["errors"] else f"robocopy exit code {parsed['rc']}"
        msg = f"The backup stopped: {why}. {s['files']:,} file(s) were copied. Nothing was deleted."
    entry = activity_log.start("backup", "Scheduled backup (one-way copy)" if scheduled else LABEL)
    copied = parsed.get("files") or []
    activity_log.add_section(
        entry, f"{source} → {dest}", count=s["files"], bytes_freed=s["bytes"],
        items=[{"path": p, "bytes": b, "action": "copied", "destination": dest} for p, b in copied[:MAX_LOGGED]],
        errors=[{"path": e.get("path", ""), "error": e["error"]} for e in s["errors"]],
        note=f"{s['skipped']:,} unchanged file(s) skipped. Copy only: nothing deleted.")
    activity_log.finish(entry, "completed" if parsed["ok"] else "failed", msg)
    log_activity(f"Backup: {msg}", "SUCCESS" if parsed["ok"] and not s["error_count"] else "WARN")
    return {**s, "message": msg, "source": source, "dest": dest, "ok": parsed["ok"]}


# ─── Saved job for the opt-in schedule ─────────────────────────
# Read by an administrator scheduled task, so it lives in the admin-only
# folder (core.appdata.secure_dir) and can only be saved from an elevated app.
def _job_path():
    return os.path.join(secure_dir("backup"), "job.json")


def load_job():
    try:
        with open(_job_path(), encoding="utf-8") as f:
            d = json.load(f)
        return {"source": str(d["source"]), "dest": str(d["dest"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_job(source, dest):
    if IS_WINDOWS and not is_elevated():
        return {"status": "error", "message": "Saving a backup for the schedule needs administrator rights, "
                                              "like the schedule itself. Start the app as administrator."}
    ok, message, source, dest = validate(source, dest)
    if not ok:
        return {"status": "error", "message": message}
    with open(_job_path(), "w", encoding="utf-8") as f:
        json.dump({"source": source, "dest": dest}, f)
    log_activity(f"Backup saved for the schedule: {source} → {dest}", "INFO")
    return {"status": "ok", "message": "Saved. Add “Back up a folder” in Scheduled Maintenance to run it "
                                       "on a schedule. It is not scheduled until you do.",
            "job": {"source": source, "dest": dest}}


def run_scheduled(run=execute):
    """The unattended run (scheduled task). Same copy-only command, no preview."""
    saved = load_job()
    if not saved:
        return False, "No backup is saved on the Backup page."
    ok, message, source, dest = validate(saved["source"], saved["dest"])
    if not ok:
        return False, message
    parsed = run(source, dest, False)
    result = record(source, dest, parsed, scheduled=True)
    return result["ok"], result["message"]
