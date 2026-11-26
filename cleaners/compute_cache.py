"""Clean SELECTED compute caches (#4) — permanent, allowlist-guarded.

These caches regenerate, so they are deleted permanently (the Recycle Bin
would only hold a copy of something the driver rebuilds anyway) — but ONLY
through cleaners.deepclean.permanent_delete with the compute-cache allowlist
from scanners.compute_cache, and only after core.safety.check_deletable.
A path outside the allowlist raises PermanentDeleteRefused, the same guard
the Deep Clean system targets use.

The cache folders themselves are kept; only their contents are removed, so
the tool that owns the folder never meets a missing directory.
"""
import os

from core import activity_log
from core.safety import check_deletable
from core.util import log_activity, log_undo, format_bytes
from cleaners.deepclean import permanent_delete, PermanentDeleteRefused
from scanners.compute_cache import TARGETS, target_roots, allowlist


def clean(keys, confirm=False):
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true with the "
                           "caches you chose."}, 400
    keys = [k for k in (keys or []) if k]
    unknown = [k for k in keys if k not in TARGETS]
    keys = [k for k in keys if k in TARGETS]
    if not keys:
        return {"status": "error", "message": "No known cache selected.",
                "unknown": unknown}, 400

    allowed_roots = allowlist()
    op = activity_log.start("compute_cache")
    results, total = [], 0
    for key in keys:
        freed, items, skipped, errors = 0, [], [], []
        for root in target_roots(key):
            if not os.path.isdir(root):
                continue
            try:
                children = [os.path.join(root, c) for c in os.listdir(root)]
            except OSError as e:
                errors.append({"path": root, "error": str(e)})
                continue
            for child in children:
                ok, why = check_deletable(child)
                if not ok:
                    skipped.append({"path": child, "reason": why})
                    continue
                try:
                    deleted, b = permanent_delete(child, allowed_roots)
                except PermanentDeleteRefused as e:
                    skipped.append({"path": child, "reason": str(e)})
                    continue
                except OSError as e:
                    errors.append({"path": child, "error": f"in use or locked: {e}"})
                    continue
                # rmtree(ignore_errors) can leave locked files behind: only
                # count what is actually gone.
                if deleted and not os.path.exists(child):
                    freed += b
                    items.append({"path": child, "bytes": b, "action": "permanent",
                                  "destination": "Permanently deleted"})
                elif deleted:
                    errors.append({"path": child, "error": "partly removed — some files are in use"})
        total += freed
        activity_log.add_section(op, TARGETS[key]["label"], count=len(items), bytes_freed=freed,
                                 items=items, skipped=skipped, errors=errors, permanent=True,
                                 key=key, note="Regenerable cache — rebuilt on next use.")
        results.append({"key": key, "label": TARGETS[key]["label"], "bytes": freed,
                        "bytes_fmt": format_bytes(freed), "removed": len(items),
                        "skipped": skipped, "errors": errors})
    activity_log.finish(op, message=f"Compute caches cleared — {format_bytes(total)} freed.")
    if total:
        log_activity(f"Compute caches cleared by user: {', '.join(keys)} — {format_bytes(total)}", "SUCCESS")
        log_undo("permanent", f"Compute caches cleared ({', '.join(keys)})",
                 {"bytes": total, "regenerates": True})
    return {"status": "ok", "results": results, "bytes": total,
            "bytes_fmt": format_bytes(total), "unknown": unknown,
            "log_id": (op or {}).get("id", "")}, 200
