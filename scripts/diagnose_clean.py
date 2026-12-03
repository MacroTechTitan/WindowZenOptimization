"""Empirical diagnosis: does clicking "Clean" actually remove files?

Runs the REAL clean code paths the dashboard buttons call, pointed at dummy
files under .scratch/diag-clean/ (never a real user path):

  * Junk Cleaner  — "Clean Now" -> POST /api/clean -> cleaners.runner.run_system_clean
                    -> cleaners.targets.clean_target -> permanent_delete
  * Deep Clean    — "Clean Selected" -> POST /api/deepclean/apply
                    -> cleaners.deepclean.apply_deepclean -> core.safety.send_to_recycle_bin

The only things substituted: each target's paths_fn (so it points at the
scratch folder — the allowlists are derived from the same table, so the
guards are exercised for real), the enabled-target settings, and the System
Restore point call (no real restore point is created by a diagnosis run).

For each run it records: what the code REPORTED (count, bytes), what is
ACTUALLY gone from disk, whether gone files landed in the Recycle Bin, and
the free-space change on the drive. One dummy file is held open the whole
time, like a temp file in use by a running program.

Recycled dummies are found in C:\\$Recycle.Bin by their original path and
purged at the end, so the user's Recycle Bin is left as it was.

Usage: python scripts/diagnose_clean.py   (prints a JSON report)
"""
import ctypes
import glob
import json
import os
import shutil
import sys
import time
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.chdir(REPO)
ROOT = os.path.join(REPO, ".scratch", "diag-clean")


def make_dummies(base):
    """Temp-shaped dummies: loose files, a nested folder, one held open."""
    shutil.rmtree(base, ignore_errors=True)
    files = {
        "app-1234.tmp": 64 * 1024,
        "setup.log": 16 * 1024,
        "~DF0A1B.tmp": 8 * 1024,
        os.path.join("chrome_installer", "chunk.bin"): 256 * 1024,
        os.path.join("chrome_installer", "deep", "x.dat"): 32 * 1024,
        "in-use.tmp": 128 * 1024,
    }
    for rel, size in files.items():
        p = os.path.join(base, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(os.urandom(size))
    # Held open WITHOUT share-delete, as a running program holds its temp file.
    held = open(os.path.join(base, "in-use.tmp"), "rb")
    return files, held


def on_disk(base, files):
    return {rel: os.path.exists(os.path.join(base, rel)) for rel in files}


def free_bytes(path):
    return shutil.disk_usage(path).free


def recycle_bin_entries(original_prefix):
    """$I records in this user's Recycle Bin whose original path is under
    original_prefix. Returns [(i_path, r_path, original, size)]."""
    out = []
    prefix = os.path.normcase(original_prefix)
    drive = os.path.splitdrive(original_prefix)[0] or "C:"
    for i_path in glob.glob(os.path.join(drive + os.sep, "$Recycle.Bin", "*", "$I*")):
        try:
            with open(i_path, "rb") as f:
                data = f.read()
            version = int.from_bytes(data[0:8], "little")
            size = int.from_bytes(data[8:16], "little")
            if version == 2:
                n = int.from_bytes(data[24:28], "little")
                orig = data[28:28 + 2 * n].decode("utf-16-le").rstrip("\0")
            else:
                orig = data[24:24 + 520].decode("utf-16-le").split("\0", 1)[0]
        except OSError:
            continue
        if os.path.normcase(orig).startswith(prefix):
            r_path = os.path.join(os.path.dirname(i_path), "$R" + os.path.basename(i_path)[2:])
            out.append((i_path, r_path, orig, size))
    return out


def purge_from_bin(entries):
    """Permanently remove ONLY our own recycled dummies from the bin."""
    for i_path, r_path, _, _ in entries:
        for p in (r_path, i_path):
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.exists(p):
                os.remove(p)


def run_junk_cleaner():
    import cleaners.runner as runner
    import cleaners.targets as targets
    from core.state import cleaning_status
    base = os.path.join(ROOT, "junk")
    files, held = make_dummies(base)
    before_free = free_bytes(base)
    target = dict(targets.get_active_targets()["user_temp"])
    target["paths_fn"] = lambda: [base]
    table = {"user_temp": target}
    import app
    with mock.patch.object(runner, "get_active_targets", lambda: table), \
         mock.patch.object(targets, "get_active_targets", lambda: table), \
         mock.patch.dict(runner.settings, {target["setting"]: True}), \
         mock.patch.object(runner, "run_system_scan", lambda: None):
        # Exactly what the "Clean Now" button does: POST, then poll status.
        c = app.app.test_client()
        start = c.post("/api/clean", json={"confirm": True})
        start = start.get_json() if start.is_json else {"http": start.status_code}
        status = dict(cleaning_status)
        for _ in range(240):
            status = c.get("/api/clean-status").get_json()
            if not status["is_running"]:
                break
            time.sleep(0.25)
    held.close()
    after = on_disk(base, files)
    gone = [r for r, exists in after.items() if not exists]
    actual_bytes = sum(files[r] for r in gone)
    report = {
        "route_response": start,
        "reported": {k: status.get(k) for k in ("status", "items_cleaned", "space_freed",
                                                "skipped", "message")},
        "actual": {"gone": sorted(gone), "remaining": sorted(r for r, e in after.items() if e),
                   "bytes_gone": actual_bytes,
                   "free_space_delta": free_bytes(base) - before_free},
        "in_recycle_bin": len(recycle_bin_entries(base)),
    }
    shutil.rmtree(base, ignore_errors=True)
    return report


def run_deep_clean(with_locked=True):
    import app
    import cleaners.deepclean as dc
    from scanners.deepclean import DEEPCLEAN_TARGETS
    base = os.path.join(ROOT, "deep-locked" if with_locked else "deep")
    files, held = make_dummies(base)
    if not with_locked:
        held.close()
    before_free = free_bytes(base)
    target = dict(DEEPCLEAN_TARGETS["user_temp"])
    target["paths_fn"] = lambda: [base]
    no_rp = lambda *a, **k: (True, {"restore_point": {"created": False,
                                                      "message": "diagnosis run — stubbed"}})
    with mock.patch.dict(DEEPCLEAN_TARGETS, {"user_temp": target}), \
         mock.patch.object(dc, "guard_batch", no_rp):
        c = app.app.test_client()
        r = c.post("/api/deepclean/apply", json={"confirm": True, "targets": ["user_temp"]})
        start = r.get_json()
        for _ in range(240):
            st = c.get("/api/deepclean/status").get_json()
            if st["status"] in ("complete", "blocked"):
                break
            time.sleep(0.25)
    if with_locked:
        held.close()
    after = on_disk(base, files)
    gone = [r for r, exists in after.items() if not exists]
    binned = recycle_bin_entries(base)
    res = (st.get("results") or [{}])[0]
    report = {
        "route_response": start,
        "reported": {"status": st["status"], "bytes_freed": st["bytes_freed"],
                     "count": res.get("count"), "bytes": res.get("bytes"),
                     "destination": res.get("destination"), "in_use": res.get("in_use"),
                     "errors": [e.get("error") for e in res.get("errors") or []],
                     "message": st.get("message")},
        "actual": {"gone": sorted(gone), "remaining": sorted(r for r, e in after.items() if e),
                   "bytes_gone": sum(files[r] for r in gone),
                   "free_space_delta": free_bytes(base) - before_free},
        "in_recycle_bin": {"entries": len(binned), "bytes": sum(b[3] for b in binned)},
    }
    purge_from_bin(binned)
    report["recycle_bin_cleanup"] = f"purged {len(binned)} diagnosis entr(ies) from the bin"
    shutil.rmtree(base, ignore_errors=True)
    return report


if __name__ == "__main__":
    os.makedirs(ROOT, exist_ok=True)
    out = {
        "dummy_total_bytes": sum([64, 16, 8, 256, 32, 128]) * 1024,
        "junk_cleaner": run_junk_cleaner(),
        "deep_clean_all_closed": run_deep_clean(with_locked=False),
        "deep_clean_one_file_in_use": run_deep_clean(with_locked=True),
    }
    print(json.dumps(out, indent=2))
