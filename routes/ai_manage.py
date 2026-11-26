"""AI cache & storage managers (AI Workstation, Group B: #5–#10).

Report first: every manager has a scan endpoint, and its action endpoint only
accepts items from that manager's most recent scan (kept in ``_last`` below).
The read-only AI Storage Report in routes/ai_storage.py is unchanged.
"""
import os
import threading

from flask import Blueprint, jsonify, request

from core.util import log_activity
from routes.scanroots import validate_root
from scanners.largefiles import suggested_roots

from cleaners.ai_storage import (recycle_selected, hf_catalog, collapse_hf_ids,
                                 ollama_remove, clean_package_caches, docker_prune)
from scanners.ai_storage import (scan_hf_repos, ollama_models, package_caches,
                                 docker_report, find_datasets, DATASET_MIN_MB,
                                 find_run_outputs)

bp = Blueprint("ai_manage", __name__)

_lock = threading.Lock()
_last = {"hf": {}, "ollama": set(), "pkg": {}, "docker": {}, "runs": {}}


# ─── #5 HuggingFace cache manager ──────────────────────────────
@bp.route("/api/hf-cache/scan")
def api_hf_cache_scan():
    report = scan_hf_repos()
    with _lock:
        _last["hf"] = hf_catalog(report)
    return jsonify(report)


@bp.route("/api/hf-cache/remove", methods=["POST"])
def api_hf_cache_remove():
    data = request.get_json(silent=True) or {}
    with _lock:
        catalog = dict(_last["hf"])
    payload, code = recycle_selected(
        collapse_hf_ids(data.get("ids") or []), catalog, "hf_cache", "HuggingFace cache removal",
        confirm=bool(data.get("confirm")),
        proceed_without_restore_point=bool(data.get("proceed_without_restore_point")),
        allow_permanent=bool(data.get("allow_permanent")))
    if code == 200:
        with _lock:
            _last["hf"] = hf_catalog(scan_hf_repos())
    return jsonify(payload), code


# ─── #6 Ollama model manager ───────────────────────────────────
@bp.route("/api/ollama/models")
def api_ollama_models():
    report = ollama_models()
    with _lock:
        _last["ollama"] = {m["name"] for m in report["models"] if m.get("removable")}
    return jsonify(report)


@bp.route("/api/ollama/remove", methods=["POST"])
def api_ollama_remove():
    data = request.get_json(silent=True) or {}
    with _lock:
        listed = set(_last["ollama"])
    payload, code = ollama_remove(data.get("names"), listed, confirm=bool(data.get("confirm")))
    if code == 200:
        with _lock:
            _last["ollama"] -= set(payload["removed"])
    return jsonify(payload), code


# ─── #7 Package wheel-cache cleaner ────────────────────────────
@bp.route("/api/pkg-cache/scan")
def api_pkg_cache_scan():
    report = package_caches()
    with _lock:
        _last["pkg"] = report
    return jsonify(report)


@bp.route("/api/pkg-cache/clean", methods=["POST"])
def api_pkg_cache_clean():
    data = request.get_json(silent=True) or {}
    with _lock:
        report = _last["pkg"]
    payload, code = clean_package_caches(data.get("keys"), report, confirm=bool(data.get("confirm")))
    return jsonify(payload), code


# ─── #8 Docker AI-image reclaimer ──────────────────────────────
@bp.route("/api/docker/report")
def api_docker_report():
    report = docker_report()
    with _lock:
        _last["docker"] = report
    return jsonify(report)


@bp.route("/api/docker/prune", methods=["POST"])
def api_docker_prune():
    data = request.get_json(silent=True) or {}
    with _lock:
        report = _last["docker"]
    payload, code = docker_prune(data.get("categories"), report, confirm=bool(data.get("confirm")),
                                 opt_in_system_prune_all=bool(data.get("opt_in_system_prune_all")))
    return jsonify(payload), code


# ─── #9 Dataset-sprawl finder (report only) ────────────────────
_datasets = {"status": "idle"}


def _run_datasets(roots, min_mb):
    try:
        res = find_datasets(roots, min_mb)
        _datasets.clear()
        _datasets.update(res)
        _datasets.update({"status": "complete", "roots": roots})
        log_activity(f"Dataset-sprawl finder: {res['files']} file(s), {res['total_fmt']} "
                     f"outside known model folders (report only)", "SUCCESS")
    except Exception as e:
        _datasets.update({"status": "error", "message": str(e)})
        log_activity(f"Dataset-sprawl finder failed: {e}", "ERROR")


def _validated_roots(raw):
    ok, refused = [], []
    for r in raw or []:
        good, payload = validate_root(r)
        if good:
            ok.append(payload["path"])
        else:
            refused.append({"path": r, "reason": payload["message"]})
    return ok, refused


@bp.route("/api/datasets/scan", methods=["POST"])
def api_datasets_scan():
    data = request.get_json(silent=True) or {}
    roots, refused = _validated_roots(data.get("roots"))
    if not roots:
        return jsonify({"status": "error", "refused": refused,
                        "message": "Choose at least one folder to scan."}), 400
    if _datasets.get("status") == "scanning":
        return jsonify({"status": "already_running"})
    try:
        min_mb = max(1, int(data.get("min_mb") or DATASET_MIN_MB))
    except (TypeError, ValueError):
        min_mb = DATASET_MIN_MB
    _datasets.clear()
    _datasets.update({"status": "scanning"})
    threading.Thread(target=_run_datasets, args=(roots, min_mb), daemon=True).start()
    return jsonify({"status": "scanning", "roots": roots, "refused": refused})


@bp.route("/api/datasets/report")
def api_datasets_report():
    return jsonify({**_datasets, "suggested_roots": suggested_roots()})


# ─── #10 Checkpoint / run-output sweeper ───────────────────────
_runs = {"status": "idle"}


def _run_runs(roots):
    try:
        res = find_run_outputs(roots)
        _runs.clear()
        _runs.update(res)
        _runs.update({"status": "complete", "roots": roots})
        with _lock:
            _last["runs"] = {r["id"]: {"paths": [r["path"]], "bytes": r["bytes"],
                                       "label": r["path"]} for r in res["dirs"]}
        log_activity(f"Run-output sweeper: {len(res['dirs'])} folder(s), {res['total_fmt']} (report)", "SUCCESS")
    except Exception as e:
        _runs.update({"status": "error", "message": str(e)})
        log_activity(f"Run-output sweeper failed: {e}", "ERROR")


@bp.route("/api/runs/scan", methods=["POST"])
def api_runs_scan():
    data = request.get_json(silent=True) or {}
    roots, refused = _validated_roots(data.get("roots"))
    if not roots:
        return jsonify({"status": "error", "refused": refused,
                        "message": "Choose at least one folder to scan."}), 400
    if _runs.get("status") == "scanning":
        return jsonify({"status": "already_running"})
    _runs.clear()
    _runs.update({"status": "scanning"})
    threading.Thread(target=_run_runs, args=(roots,), daemon=True).start()
    return jsonify({"status": "scanning", "roots": roots, "refused": refused})


@bp.route("/api/runs/report")
def api_runs_report():
    return jsonify(dict(_runs))


@bp.route("/api/runs/remove", methods=["POST"])
def api_runs_remove():
    data = request.get_json(silent=True) or {}
    with _lock:
        catalog = dict(_last["runs"])
    payload, code = recycle_selected(
        [os.path.normcase(os.path.abspath(i)) for i in (data.get("ids") or []) if i],
        catalog, "run_outputs", "Training run-output removal",
        confirm=bool(data.get("confirm")),
        proceed_without_restore_point=bool(data.get("proceed_without_restore_point")),
        allow_permanent=bool(data.get("allow_permanent")))
    if code == 200:
        gone = {os.path.normcase(p) for p in payload.get("recycled", [])}
        with _lock:
            for k in list(_last["runs"]):
                if k in gone:
                    del _last["runs"][k]
        _runs["dirs"] = [r for r in _runs.get("dirs", []) if r["id"] not in gone]
    return jsonify(payload), code
