"""AI cache & storage ACTIONS (AI Workstation #5–#10).

scanners/ai_storage.py reports; this module acts, and only on what the user
selected from the server's most recent report (callers pass that report's
catalog — a request can never name an arbitrary path).

Guardrails, per docs/BATCH_V13.md:
  * user files (HF models, run outputs) -> core.safety.send_to_recycle_bin,
    with a System Restore point first via core.safety.guard_batch;
  * tool-managed stores (Ollama, Docker, package caches) -> the tool's own
    command, never raw deletes of its files;
  * every action needs confirm=True and is recorded in core.activity_log, the
    undo log and the activity feed.
"""
import os

from core import activity_log, safety
from core.util import log_activity, log_undo, format_bytes


def _confirm_required(what):
    return {"status": "error", "requires": "confirm",
            "message": f"Explicit confirmation required: send confirm=true with the {what} you chose."}, 400


def recycle_selected(ids, catalog, operation, label, confirm=False,
                     proceed_without_restore_point=False, allow_permanent=False):
    """Shared Recycle-Bin path for #5 (HF) and #10 (run outputs).

    ``catalog`` maps id -> {"paths": [...], "label": str, "bytes": int}, built
    by the route from its latest scan. Unknown ids are refused.
    """
    if not confirm:
        return _confirm_required("items")
    ids = [i for i in (ids or []) if i]
    if not ids:
        return {"status": "error", "message": "Nothing selected."}, 400
    unknown = [i for i in ids if i not in catalog]
    chosen = [catalog[i] for i in ids if i in catalog]
    if not chosen:
        return {"status": "error", "unknown": unknown,
                "message": "None of the selected items are in the current report. Scan again."}, 400

    paths, sizes, blocked = [], {}, []
    for item in chosen:
        for p in item["paths"]:
            ok, why = safety.check_deletable(p)
            if not ok:
                blocked.append({"path": p, "reason": why})
                continue
            if os.path.exists(p) and p not in sizes:
                paths.append(p)
                sizes[p] = item["sizes"].get(p, 0) if item.get("sizes") else 0
    total = sum(item.get("bytes", 0) for item in chosen)

    op = activity_log.start(operation, label)
    skipped = blocked + [{"path": u, "reason": "not in the current report"} for u in unknown]
    if not paths:
        activity_log.add_section(op, label, skipped=skipped)
        activity_log.finish(op, status="blocked", message="Nothing selected can be removed.")
        return {"status": "blocked", "blocked": blocked,
                "message": "Nothing selected can be removed (already gone or protected)."}, 400

    ok, payload = safety.guard_batch(paths, proceed_without_restore_point,
                                     description=f"MTT Optimizer — before {label}")
    activity_log.set_restore_point(op, payload.get("restore_point") or {})
    if not ok:
        activity_log.add_section(op, label, skipped=skipped)
        activity_log.finish(op, status="blocked", message=payload.get("message", ""))
        return payload, 409

    result = safety.send_to_recycle_bin(paths, allow_permanent=allow_permanent, total_bytes=total)
    if not result["recycled"] and result.get("capacity") and "exceeds the Recycle Bin" in (result.get("message") or ""):
        activity_log.add_section(op, label, skipped=skipped, errors=result["errors"], note=result["message"])
        activity_log.finish(op, status="blocked", message=result["message"])
        return {"status": "needs_permanent", "message": result["message"],
                "bytes": total, "bytes_fmt": format_bytes(total),
                "capacity_fmt": format_bytes(result["capacity"])}, 409

    permanent = bool(result["permanent"])
    activity_log.add_section(op, label, count=len(result["recycled"]), bytes_freed=result["bytes"],
                             items=activity_log.make_items(result["recycled"], sizes,
                                                           "permanent" if permanent else "recycled"),
                             skipped=skipped + result["blocked"], errors=result["errors"],
                             permanent=permanent, note=result["message"])
    activity_log.finish(op, message=f"{len(result['recycled'])} item(s) "
                                    f"{'permanently deleted' if permanent else 'moved to the Recycle Bin'} — "
                                    f"{format_bytes(result['bytes'])}.")
    if result["recycled"]:
        log_undo("permanent" if permanent else "recycle",
                 f"{label}: removed {len(chosen)} item(s)",
                 {"count": len(result["recycled"]), "bytes": result["bytes"],
                  "recoverable": not permanent})
    return {"status": "ok", "removed": [c["label"] for c in chosen],
            "recycled": result["recycled"], "bytes": result["bytes"],
            "bytes_fmt": format_bytes(result["bytes"]), "permanent": permanent,
            "blocked": blocked + result["blocked"], "errors": result["errors"],
            "unknown": unknown, "restore_point": payload.get("restore_point"),
            "log_id": (op or {}).get("id", "")}, 200


# ─── #5 HuggingFace cache ──────────────────────────────────────
def hf_catalog(report):
    """id -> removable unit, from scan_hf_repos(). A repo id removes the whole
    repo folder; a revision id removes that snapshot plus blobs only it uses."""
    cat = {}
    for repo in report.get("repos", []):
        rid = f"{repo['path']}|*"
        cat[rid] = {"paths": [repo["path"]], "bytes": repo["bytes"],
                    "label": f"{repo['kind']} {repo['name']} (all revisions)"}
        for r in repo["revisions"]:
            snap = os.path.join(repo["path"], "snapshots", r["revision"])
            cat[f"{repo['path']}|{r['revision']}"] = {
                "paths": [snap] + list(r.get("unique_blobs") or []), "bytes": r["bytes"],
                "label": f"{repo['kind']} {repo['name']} @ {r['revision'][:12]}"}
    return cat


def collapse_hf_ids(ids):
    """A whole-repo selection makes its revision selections redundant."""
    whole = {i.split("|", 1)[0] for i in ids if i.endswith("|*")}
    return [i for i in ids if i.endswith("|*") or i.split("|", 1)[0] not in whole]


# ─── #6 Ollama: remove SELECTED models via `ollama rm` ─────────
def ollama_remove(names, listed, confirm=False, run=None):
    """Remove each selected model with `ollama rm <name>`. Never deletes blob
    files directly — Ollama manages its own store and shared layers.

    ``listed`` is the set of names from the latest `ollama list` report.
    """
    from scanners.network import run_cmd
    from scanners.ai_storage import _OLLAMA_NAME
    run = run or run_cmd
    if not confirm:
        return _confirm_required("models")
    names = [n for n in (names or []) if n]
    if not names:
        return {"status": "error", "message": "No models selected."}, 400
    op = activity_log.start("ollama_remove")
    removed, refused, errors = [], [], []
    for name in names:
        if name not in listed or not _OLLAMA_NAME.match(name):
            refused.append({"path": name, "reason": "not in the current model list — refresh first"})
            continue
        rc, out = run(["ollama", "rm", name], 120)
        if rc == 0:
            removed.append(name)
            log_activity(f"Ollama: removed model {name} (ollama rm) — user-selected", "SUCCESS")
        else:
            errors.append({"path": name, "error": (out or f"exit {rc}").strip()[:300]})
    activity_log.add_section(op, "Ollama models (ollama rm)", count=len(removed),
                             items=[{"path": n, "bytes": 0, "action": "ollama rm",
                                     "destination": "Removed by Ollama"} for n in removed],
                             skipped=refused, errors=errors, permanent=True,
                             note="Removed through Ollama's own command. Re-download with `ollama pull <name>`.")
    activity_log.finish(op, status="completed" if removed else ("failed" if errors else "blocked"),
                        message=f"{len(removed)} Ollama model(s) removed.")
    if removed:
        log_undo("permanent", f"Ollama models removed: {', '.join(removed)}",
                 {"models": removed, "redownload": " ; ".join(f"ollama pull {n}" for n in removed)})
    return {"status": "ok", "removed": removed, "refused": refused, "errors": errors,
            "log_id": (op or {}).get("id", "")}, 200



# ─── #7 Package caches: the tool's own purge, else allowlisted delete ──
def clean_package_caches(keys, report, confirm=False, run=None):
    """Clean SELECTED package caches from the latest ``package_caches`` report.

    Tool present -> its own purge command (pip cache purge, conda clean,
    uv cache clean, npm cache clean --force, yarn cache clean).
    Tool absent  -> permanent delete of the contents of the tool's STANDARD
    default folder only, through cleaners.deepclean.permanent_delete with
    that allowlist and core.safety.check_deletable. Never a tool-reported path.
    """
    from scanners.network import run_cmd
    from scanners.ai_storage import PACKAGE_CACHES, package_cache_allowlist, _dir_size
    from cleaners.deepclean import permanent_delete, PermanentDeleteRefused
    run = run or run_cmd
    if not confirm:
        return _confirm_required("caches")
    rows = {r["key"]: r for r in (report or {}).get("caches", [])}
    keys = [k for k in (keys or []) if k]
    if not keys:
        return {"status": "error", "message": "No cache selected."}, 400

    op = activity_log.start("package_cache")
    results, total = [], 0
    for key in keys:
        row, spec = rows.get(key), PACKAGE_CACHES.get(key)
        if not row or not spec or not row.get("cleanable"):
            results.append({"key": key, "status": "refused",
                            "message": "not cleanable in the current report — scan again"})
            continue
        before = sum(_dir_size(d)[0] for d in row["dirs"] if os.path.isdir(d))
        errors, items, skipped = [], [], []
        if row["tool_present"]:
            rc, out = run([row["tool_path"]] + spec["purge"], 900)
            if rc != 0:
                errors.append({"path": " ".join([spec["tool"]] + spec["purge"]),
                               "error": (out or f"exit {rc}").strip()[:300]})
            method = f"{spec['tool']} {' '.join(spec['purge'])}"
        else:
            allowed = package_cache_allowlist(key)
            method = "default folder contents deleted (tool not on PATH)"
            for d in row["dirs"]:
                if os.path.normcase(os.path.abspath(d)) not in allowed:
                    skipped.append({"path": d, "reason": "not a standard default cache folder"})
                    continue
                for child in (os.path.join(d, c) for c in os.listdir(d)):
                    ok, why = safety.check_deletable(child)
                    if not ok:
                        skipped.append({"path": child, "reason": why})
                        continue
                    try:
                        permanent_delete(child, allowed)
                        if not os.path.exists(child):
                            items.append({"path": child, "bytes": 0, "action": "permanent",
                                          "destination": "Permanently deleted"})
                    except PermanentDeleteRefused as e:
                        skipped.append({"path": child, "reason": str(e)})
                    except OSError as e:
                        errors.append({"path": child, "error": str(e)})
        after = sum(_dir_size(d)[0] for d in row["dirs"] if os.path.isdir(d))
        freed = max(0, before - after)
        total += freed
        activity_log.add_section(op, row["label"], count=len(items) or (1 if freed else 0),
                                 bytes_freed=freed, items=items, skipped=skipped, errors=errors,
                                 permanent=True, key=key,
                                 note=f"Method: {method}. Regenerates on reinstall.")
        results.append({"key": key, "label": row["label"],
                        "status": "error" if errors and not freed else "ok",
                        "method": method, "bytes": freed, "bytes_fmt": format_bytes(freed),
                        "errors": errors, "skipped": skipped})
        log_activity(f"Package cache cleared: {row['label']} via {method} — {format_bytes(freed)}",
                     "SUCCESS" if not errors else "WARN")
    activity_log.finish(op, message=f"Package caches cleared — {format_bytes(total)} freed.")
    if total:
        log_undo("permanent", f"Package caches cleared ({', '.join(keys)})",
                 {"bytes": total, "regenerates": True})
    return {"status": "ok", "results": results, "bytes": total, "bytes_fmt": format_bytes(total),
            "log_id": (op or {}).get("id", "")}, 200



# ─── #8 Docker: scoped prune of SELECTED categories ────────────
DOCKER_PRUNE = {
    "dangling_images": ["image", "prune", "-f"],
    "build_cache": ["builder", "prune", "-f"],
    "stopped_containers": ["container", "prune", "-f"],
}
DOCKER_SYSTEM_PRUNE_ALL = ["system", "prune", "-a", "-f"]


def _reclaimed(out):
    import re
    from scanners.ai_storage import _docker_size
    m = re.search(r"Total reclaimed space:\s*([\d.]+\s*[kKMGT]?B)", out or "")
    return _docker_size(m.group(1).replace(" ", "")) if m else 0


def docker_prune(categories, report, confirm=False, opt_in_system_prune_all=False, run=None):
    """Run Docker's own prune for each SELECTED category. A blanket
    `docker system prune -a` runs only with its own explicit opt-in flag."""
    from scanners.network import run_cmd
    run = run or run_cmd
    if not confirm:
        return _confirm_required("categories")
    if not report or not report.get("engine_running"):
        return {"status": "error", "message": "Docker's engine is not running (or the report is "
                                              "stale) — nothing can be pruned. Scan again."}, 400
    cats = [c for c in (categories or []) if c]
    if "system_prune_all" in cats and not opt_in_system_prune_all:
        return {"status": "error", "requires": "opt_in_system_prune_all",
                "message": "`docker system prune -a` needs its own explicit opt-in."}, 400
    import shutil
    exe = shutil.which("docker") or "docker"
    op = activity_log.start("docker_prune")
    results, total = [], 0
    for cat in cats:
        args = DOCKER_SYSTEM_PRUNE_ALL if cat == "system_prune_all" else DOCKER_PRUNE.get(cat)
        if not args:
            results.append({"key": cat, "status": "refused", "message": "unknown category"})
            continue
        rc, out = run([exe] + args, 900)
        freed = _reclaimed(out) if rc == 0 else 0
        total += freed
        command = "docker " + " ".join(args)
        results.append({"key": cat, "command": command, "status": "ok" if rc == 0 else "error",
                        "bytes": freed, "bytes_fmt": format_bytes(freed),
                        "message": "" if rc == 0 else (out or f"exit {rc}").strip()[:300]})
        activity_log.add_section(op, command, count=1 if rc == 0 else 0, bytes_freed=freed,
                                 errors=[] if rc == 0 else [{"path": command, "error": results[-1]["message"]}],
                                 permanent=True, key=cat, note="Run through Docker's own prune command.")
        log_activity(f"Docker: `{command}` — {format_bytes(freed)} reclaimed" if rc == 0
                     else f"Docker: `{command}` failed: {results[-1]['message']}",
                     "SUCCESS" if rc == 0 else "WARN")
    activity_log.finish(op, message=f"Docker prune — {format_bytes(total)} reclaimed.")
    if total:
        log_undo("permanent", f"Docker prune ({', '.join(cats)})", {"bytes": total})
    return {"status": "ok", "results": results, "bytes": total, "bytes_fmt": format_bytes(total),
            "log_id": (op or {}).get("id", "")}, 200
