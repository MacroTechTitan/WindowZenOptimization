"""AI Storage Report — READ ONLY.

Detects and sizes local AI/ML tool caches so the user can see where tens
or hundreds of GB have gone. This module contains NO deletion or pruning
code and routes/ai_storage.py exposes no destructive endpoint.

v1.3 (AI Workstation #5–#10) extends the SCANNING here into the detail the
managers need — HF revisions, Ollama models, package caches, Docker usage,
dataset sprawl, training-run outputs. Every action those managers offer
lives in cleaners/ai_storage.py and goes through core.safety; this module
still deletes nothing.
"""
import os
import json
import re
import threading
from datetime import datetime

from core.state import IS_WINDOWS
from core.util import log_activity, format_bytes


def _home():
    return os.path.expanduser("~")


def _dir_size(path):
    """(bytes, file_count) for a directory tree."""
    total = count = 0
    try:
        for dirpath, _, filenames in os.walk(path):
            for f in filenames:
                try:
                    total += os.path.getsize(os.path.join(dirpath, f))
                    count += 1
                except (OSError, PermissionError):
                    pass
    except (OSError, PermissionError):
        pass
    return total, count


def _entry(tool, path, present, size=0, files=0, models=None, note="",
           stale=0, extra=None):
    e = {
        "tool": tool,
        "path": path,
        "present": present,
        "bytes": size,
        "bytes_fmt": format_bytes(size),
        "files": files,
        "models": models or [],
        "stale_revisions": stale,
        "note": note,
    }
    if extra:
        e.update(extra)
    return e


# ─── Ollama ────────────────────────────────────────────────────
def scan_ollama():
    root = os.environ.get("OLLAMA_MODELS") or os.path.join(_home(), ".ollama", "models")
    if not os.path.isdir(root):
        return _entry("Ollama", root, False, note="Not installed / no models directory.")

    size, files = _dir_size(root)
    models = []
    manifests = os.path.join(root, "manifests")
    blobs = os.path.join(root, "blobs")

    blob_sizes = {}
    if os.path.isdir(blobs):
        try:
            for name in os.listdir(blobs):
                fp = os.path.join(blobs, name)
                try:
                    blob_sizes[name.replace("sha256-", "sha256:")] = os.path.getsize(fp)
                except (OSError, PermissionError):
                    pass
        except (OSError, PermissionError):
            pass

    if os.path.isdir(manifests):
        for dirpath, _, filenames in os.walk(manifests):
            for fname in filenames:
                mpath = os.path.join(dirpath, fname)
                rel = os.path.relpath(mpath, manifests).replace(os.sep, "/")
                # registry.ollama.ai/library/<model>/<tag>
                parts = rel.split("/")
                label = f"{parts[-2]}:{parts[-1]}" if len(parts) >= 2 else rel
                total = 0
                try:
                    with open(mpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    layers = list(data.get("layers", []))
                    if data.get("config"):
                        layers.append(data["config"])
                    for layer in layers:
                        digest = layer.get("digest", "")
                        total += blob_sizes.get(digest, layer.get("size", 0) or 0)
                except Exception:
                    continue
                models.append({"name": label, "bytes": total,
                               "bytes_fmt": format_bytes(total)})

    models.sort(key=lambda m: m["bytes"], reverse=True)
    note = (f"{len(models)} model tag(s). Ollama shares blobs between tags, so the "
            f"per-model sizes can overlap and add up to more than the directory total.")
    return _entry("Ollama", root, True, size, files, models, note)


# ─── HuggingFace ───────────────────────────────────────────────
def scan_huggingface():
    root = (os.environ.get("HF_HOME")
            or os.environ.get("HUGGINGFACE_HUB_CACHE")
            or os.path.join(_home(), ".cache", "huggingface"))
    if not os.path.isdir(root):
        return _entry("HuggingFace", root, False, note="Not installed / no cache directory.")

    size, files = _dir_size(root)
    hub = os.path.join(root, "hub")
    scan_root = hub if os.path.isdir(hub) else root

    models = []
    stale_total = 0
    try:
        entries = [d for d in os.listdir(scan_root)
                   if d.startswith(("models--", "datasets--"))]
    except (OSError, PermissionError):
        entries = []

    for d in entries:
        mpath = os.path.join(scan_root, d)
        msize, mfiles = _dir_size(mpath)
        kind, _, name = d.partition("--")
        pretty = name.replace("--", "/")

        # Each snapshot dir is one revision; more than one means older
        # revisions are still on disk taking up space.
        snapshots = os.path.join(mpath, "snapshots")
        revisions = []
        if os.path.isdir(snapshots):
            try:
                revisions = sorted(os.listdir(snapshots))
            except (OSError, PermissionError):
                revisions = []
        orphaned = max(0, len(revisions) - 1)
        stale_total += orphaned

        models.append({
            "name": pretty,
            "kind": "dataset" if kind == "datasets" else "model",
            "bytes": msize,
            "bytes_fmt": format_bytes(msize),
            "files": mfiles,
            "revisions": len(revisions),
            "orphaned_revisions": orphaned,
        })

    models.sort(key=lambda m: m["bytes"], reverse=True)
    multi = [m for m in models if m["orphaned_revisions"] > 0]
    note = (f"{len(models)} cached repo(s). "
            + (f"{len(multi)} keep more than one revision on disk "
               f"({stale_total} orphaned revision(s) beyond the newest) — these are "
               f"the usual source of silent multi-GB growth."
               if multi else "No repo has more than one revision cached."))
    return _entry("HuggingFace", scan_root, True, size, files, models, note,
                  stale=stale_total)


# ─── LM Studio ─────────────────────────────────────────────────
def scan_lmstudio():
    candidates = [
        os.path.join(_home(), ".lmstudio", "models"),
        os.path.join(_home(), ".cache", "lm-studio", "models"),
    ]
    root = next((c for c in candidates if os.path.isdir(c)), candidates[0])
    if not os.path.isdir(root):
        return _entry("LM Studio", root, False, note="Not installed / no models directory.")

    size, files = _dir_size(root)
    models = []
    # Layout is <publisher>/<repo>/<file.gguf>
    try:
        for publisher in os.listdir(root):
            ppath = os.path.join(root, publisher)
            if not os.path.isdir(ppath):
                continue
            for repo in os.listdir(ppath):
                rpath = os.path.join(ppath, repo)
                if not os.path.isdir(rpath):
                    continue
                rsize, rfiles = _dir_size(rpath)
                models.append({"name": f"{publisher}/{repo}", "bytes": rsize,
                               "bytes_fmt": format_bytes(rsize), "files": rfiles})
    except (OSError, PermissionError):
        pass
    models.sort(key=lambda m: m["bytes"], reverse=True)
    return _entry("LM Studio", root, True, size, files, models,
                  f"{len(models)} local model repo(s).")


# ─── ComfyUI / Stable Diffusion checkpoints ────────────────────
COMFY_SUBDIRS = ("checkpoints", "loras", "vae", "controlnet", "clip",
                 "unet", "embeddings", "upscale_models")


def scan_comfyui():
    candidates = [
        os.path.join(_home(), "ComfyUI", "models"),
        os.path.join(_home(), "Documents", "ComfyUI", "models"),
        os.path.join(_home(), "AppData", "Local", "Programs", "ComfyUI", "models"),
        os.path.join(_home(), "stable-diffusion-webui", "models"),
    ]
    root = next((c for c in candidates if os.path.isdir(c)), None)
    if not root:
        return _entry("ComfyUI / SD checkpoints", candidates[0], False,
                      note="No ComfyUI or Stable Diffusion models directory found.")

    size, files = _dir_size(root)
    models = []
    for sub in COMFY_SUBDIRS:
        spath = os.path.join(root, sub)
        if not os.path.isdir(spath):
            continue
        ssize, sfiles = _dir_size(spath)
        if sfiles:
            models.append({"name": sub, "bytes": ssize,
                           "bytes_fmt": format_bytes(ssize), "files": sfiles})
    models.sort(key=lambda m: m["bytes"], reverse=True)
    return _entry("ComfyUI / SD checkpoints", root, True, size, files, models,
                  f"{len(models)} model categor(ies) in use.")


# ─── pip / conda / torch ───────────────────────────────────────
def scan_pip_cache():
    root = (os.environ.get("PIP_CACHE_DIR")
            or os.path.join(os.environ.get("LOCALAPPDATA", os.path.join(_home(), "AppData", "Local")),
                            "pip", "Cache"))
    if not os.path.isdir(root):
        alt = os.path.join(_home(), ".cache", "pip")
        root = alt if os.path.isdir(alt) else root
    if not os.path.isdir(root):
        return _entry("pip cache", root, False, note="No pip cache directory found.")
    size, files = _dir_size(root)
    return _entry("pip cache", root, True, size, files, [],
                  "Downloaded wheels kept for reinstall speed.")


def scan_conda_cache():
    candidates = []
    for base in (os.environ.get("CONDA_PKGS_DIRS"),
                 os.path.join(_home(), "anaconda3", "pkgs"),
                 os.path.join(_home(), "miniconda3", "pkgs"),
                 os.path.join(_home(), ".conda", "pkgs"),
                 os.path.join(_home(), "miniforge3", "pkgs")):
        if base:
            candidates.extend(base.split(os.pathsep))
    root = next((c for c in candidates if c and os.path.isdir(c)), None)
    if not root:
        return _entry("conda pkgs cache", candidates[0] if candidates else "", False,
                      note="No conda package cache found.")
    size, files = _dir_size(root)
    return _entry("conda pkgs cache", root, True, size, files, [],
                  "Extracted and tarball conda packages.")


def scan_torch_hub():
    root = (os.environ.get("TORCH_HOME")
            or os.path.join(_home(), ".cache", "torch"))
    if not os.path.isdir(root):
        return _entry("torch hub cache", root, False, note="No torch cache directory found.")
    size, files = _dir_size(root)
    models = []
    for sub in ("hub", "checkpoints", os.path.join("hub", "checkpoints")):
        spath = os.path.join(root, sub)
        if os.path.isdir(spath):
            ssize, sfiles = _dir_size(spath)
            if sfiles:
                models.append({"name": sub, "bytes": ssize,
                               "bytes_fmt": format_bytes(ssize), "files": sfiles})
    return _entry("torch hub cache", root, True, size, files, models,
                  "Pretrained weights downloaded by torch.hub / torchvision.")


SCANNERS = (
    scan_ollama,
    scan_huggingface,
    scan_lmstudio,
    scan_comfyui,
    scan_pip_cache,
    scan_conda_cache,
    scan_torch_hub,
)

ai_storage_results = {
    "status": "idle",
    "tools": [],
    "total_bytes": 0,
    "total_fmt": "0 B",
    "detected": 0,
    "stale_revisions": 0,
    "last_scan": None,
    "read_only": True,
}

_lock = threading.Lock()


def scan_ai_storage():
    """Build the full read-only report. Deletes and prunes nothing."""
    log_activity("AI Storage Report started (read-only)", "TASK")
    tools = []
    for fn in SCANNERS:
        try:
            tools.append(fn())
        except Exception as e:
            log_activity(f"AI Storage: {fn.__name__} failed: {e}", "WARN")

    present = [t for t in tools if t["present"]]
    total = sum(t["bytes"] for t in present)
    stale = sum(t.get("stale_revisions", 0) for t in present)
    present.sort(key=lambda t: t["bytes"], reverse=True)
    missing = [t for t in tools if not t["present"]]

    with _lock:
        ai_storage_results.update({
            "status": "complete",
            "tools": present + missing,
            "total_bytes": total,
            "total_fmt": format_bytes(total),
            "detected": len(present),
            "stale_revisions": stale,
            "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "read_only": True,
            "platform_supported": IS_WINDOWS,
        })

    log_activity(f"AI Storage Report complete — {len(present)} tool(s) detected, "
                 f"{format_bytes(total)} total, {stale} orphaned revision(s)", "SUCCESS")
    return dict(ai_storage_results)


# ══════════════════════════════════════════════════════════════
# v1.3 AI Workstation — detail scans for the managers (#5–#10)
# ══════════════════════════════════════════════════════════════

# ─── #5 HuggingFace hub: per-repo, per-revision ────────────────
def hf_hub_dirs():
    """Every HF hub cache directory in use: the env-configured one (HF_HUB_CACHE,
    HUGGINGFACE_HUB_CACHE, or HF_HOME/hub) and the default ~/.cache/huggingface/hub."""
    cands = []
    for var in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(var):
            cands.append(os.environ[var])
    if os.environ.get("HF_HOME"):
        cands.append(os.path.join(os.environ["HF_HOME"], "hub"))
    cands.append(os.path.join(_home(), ".cache", "huggingface", "hub"))
    out, seen = [], set()
    for c in cands:
        n = os.path.normcase(os.path.abspath(c))
        if n not in seen and os.path.isdir(c):
            seen.add(n)
            out.append(os.path.abspath(c))
    return out


def _file_atime(st):
    return max(getattr(st, "st_atime", 0) or 0, getattr(st, "st_mtime", 0) or 0)


def _hf_revision_files(snapshot_dir):
    """Yield (path, real_path, size, atime) for every file in a snapshot.
    Symlinked files resolve to their blob; copied files are their own data."""
    for dirpath, _, filenames in os.walk(snapshot_dir):
        for f in filenames:
            p = os.path.join(dirpath, f)
            try:
                real = os.path.realpath(p)
                st = os.stat(real)
            except (OSError, ValueError):
                continue
            yield p, real, st.st_size, _file_atime(st)


def scan_hf_repos():
    """Per-repo, per-revision detail for the HF cache manager. Read-only.

    Revision size counts only bytes that removing THAT revision would free:
    its own copied files plus blobs no other revision of the repo uses.
    """
    repos = []
    for hub in hf_hub_dirs():
        try:
            names = sorted(d for d in os.listdir(hub)
                           if d.startswith(("models--", "datasets--", "spaces--")))
        except (OSError, PermissionError):
            continue
        for d in names:
            rpath = os.path.join(hub, d)
            kind, _, name = d.partition("--")
            snaps = os.path.join(rpath, "snapshots")
            refs = {}
            refs_dir = os.path.join(rpath, "refs")
            if os.path.isdir(refs_dir):
                for dirpath, _, files in os.walk(refs_dir):
                    for f in files:
                        try:
                            with open(os.path.join(dirpath, f), "r", encoding="utf-8") as fh:
                                commit = fh.read().strip()
                            refs.setdefault(commit, []).append(
                                os.path.relpath(os.path.join(dirpath, f), refs_dir).replace(os.sep, "/"))
                        except (OSError, UnicodeDecodeError):
                            pass
            revs, blob_users = [], {}
            try:
                rev_names = sorted(os.listdir(snaps)) if os.path.isdir(snaps) else []
            except (OSError, PermissionError):
                rev_names = []
            for rev in rev_names:
                files = list(_hf_revision_files(os.path.join(snaps, rev)))
                own, blobs, last = 0, {}, 0
                for p, real, size, at in files:
                    last = max(last, at)
                    if os.path.normcase(real) != os.path.normcase(os.path.abspath(p)):
                        blobs[os.path.normcase(real)] = size
                    else:
                        own += size
                for b in blobs:
                    blob_users.setdefault(b, set()).add(rev)
                revs.append({"revision": rev, "own": own, "blobs": blobs,
                             "files": len(files), "last_access": last,
                             "refs": refs.get(rev, [])})
            for r in revs:
                uniq = {b: sz for b, sz in r["blobs"].items() if blob_users.get(b) == {r["revision"]}}
                r["unique_blobs"] = sorted(uniq)
                r["bytes"] = r["own"] + sum(uniq.values())
                r["shared_bytes"] = sum(sz for b, sz in r["blobs"].items() if len(blob_users.get(b, ())) > 1)
                r["linked"] = bool(r["blobs"])
                del r["blobs"]
            size_on_disk, _ = _dir_size(rpath)
            repo_total = size_on_disk
            newest = max((r["last_access"] for r in revs), default=0)
            for r in revs:
                r["older_revision"] = len(revs) > 1 and not r["refs"]
                r["bytes_fmt"] = format_bytes(r["bytes"])
                r["last_access_str"] = (datetime.fromtimestamp(r["last_access"]).strftime("%Y-%m-%d")
                                        if r["last_access"] else "—")
            repos.append({
                "hub": hub, "dir": d, "kind": {"models": "model", "datasets": "dataset",
                                               "spaces": "space"}.get(kind, kind),
                "name": name.replace("--", "/"), "path": rpath,
                "bytes": repo_total, "bytes_fmt": format_bytes(repo_total),
                "revisions": revs, "duplicate_revisions": len(revs) > 1,
                "last_access_str": (datetime.fromtimestamp(newest).strftime("%Y-%m-%d")
                                    if newest else "—"),
            })
    repos.sort(key=lambda r: r["bytes"], reverse=True)
    reclaim_older = sum(r["bytes"] for repo in repos for r in repo["revisions"] if r["older_revision"])
    return {"hubs": hf_hub_dirs(), "repos": repos,
            "total_bytes": sum(r["bytes"] for r in repos),
            "total_fmt": format_bytes(sum(r["bytes"] for r in repos)),
            "older_revision_bytes": reclaim_older,
            "older_revision_fmt": format_bytes(reclaim_older),
            "note": ("Last-accessed dates come from file times; Windows may not update "
                     "access times, so treat them as approximate.")}
