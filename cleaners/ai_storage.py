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
