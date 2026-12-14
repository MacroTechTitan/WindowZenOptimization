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


# ─── #6 Ollama models (via the ollama CLI) ─────────────────────
OLLAMA_UNUSED_DAYS = 30
_OLLAMA_NAME = re.compile(r"^[A-Za-z0-9._:/@-]+$")
_AGO = re.compile(r"(\d+|an?|about an?)\s+(second|minute|hour|day|week|month|year)s?\s+ago", re.I)
_AGO_DAYS = {"second": 0, "minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30, "year": 365}


def _ago_days(text):
    """Days from an `ollama list` MODIFIED cell ("3 weeks ago"), or None."""
    m = _AGO.search(text or "")
    if not m:
        return None
    n = m.group(1).lower()
    count = 1 if n in ("a", "an", "about a", "about an") else int(n)
    return count * _AGO_DAYS[m.group(2).lower()]


def _parse_ollama_list(out):
    """`ollama list` rows. Parsed by token position, not column width: names
    and IDs never contain spaces, SIZE is "<number> <unit>", and MODIFIED is
    the rest. (Long names can leave a single space before the next column.)"""
    rows = []
    for line in (out or "").splitlines()[1:]:
        t = line.split()
        if len(t) < 4:
            continue
        if re.match(r"^[\d.]+$", t[2]) and len(t) >= 4:
            size, rest = f"{t[2]} {t[3]}", t[4:]
        else:
            size, rest = t[2], t[3:]
        rows.append({"name": t[0], "id": t[1], "size": size, "modified": " ".join(rest)})
    return rows


def _size_to_bytes(text):
    m = re.match(r"([\d.]+)\s*(B|KB|MB|GB|TB)", (text or "").strip(), re.I)
    if not m:
        return 0
    mult = {"B": 1, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4}[m.group(2).upper()]
    return int(round(float(m.group(1)) * mult))


def ollama_models(run=None):
    """Pulled Ollama models with size, pull age and whether each is loaded now.

    Uses the ollama CLI. Without it, lists from the models folder (via the
    existing scan_ollama) and marks the result report-only.
    """
    from scanners.network import run_cmd
    run = run or run_cmd
    rc, out = run(["ollama", "list"], 30)
    if rc != 0:
        folder = scan_ollama()
        cli_missing = rc == -1 and "not found" in (out or "").lower()
        reason = ("The ollama command is not installed or not on PATH."
                  if cli_missing else f"`ollama list` failed: {(out or '').strip()[:160]}")
        return {"cli": False, "report_only": True, "server_running": False,
                "present": folder["present"],
                "models": [{"name": m["name"], "bytes": m["bytes"], "bytes_fmt": m["bytes_fmt"],
                            "modified": "", "loaded": False, "unused": False, "removable": False}
                           for m in folder.get("models", [])],
                "note": reason + (" Models found in the Ollama folder are listed for reference; "
                                  "remove them with Ollama itself." if folder["present"]
                                  else " No Ollama models folder was found either.")}
    loaded = set()
    rc_ps, out_ps = run(["ollama", "ps"], 30)
    if rc_ps == 0:
        loaded = {line.split()[0] for line in (out_ps or "").splitlines()[1:] if line.strip()}
    models = []
    for r in _parse_ollama_list(out):
        name = r.get("name", "")
        if not name or not _OLLAMA_NAME.match(name):
            continue
        days = _ago_days(r.get("modified", ""))
        is_loaded = name in loaded
        size = _size_to_bytes(r.get("size", ""))
        models.append({"name": name, "id": r.get("id", ""), "bytes": size,
                       "bytes_fmt": r.get("size", "") or format_bytes(size),
                       "modified": r.get("modified", ""), "pulled_days_ago": days,
                       "loaded": is_loaded, "removable": True,
                       "unused": (not is_loaded) and days is not None and days >= OLLAMA_UNUSED_DAYS})
    models.sort(key=lambda m: m["bytes"], reverse=True)
    return {"cli": True, "report_only": False, "server_running": rc_ps == 0, "present": True,
            "models": models,
            "note": ("Ollama does not record when a model was last used. 'Unused' means not "
                     f"loaded right now and pulled {OLLAMA_UNUSED_DAYS}+ days ago. Blobs shared "
                     "between tags are only freed when no remaining tag uses them.")}


# ─── #7 Package wheel/download caches ──────────────────────────
def _lad():
    return os.environ.get("LOCALAPPDATA") or os.path.join(_home(), "AppData", "Local")


# key -> label, how to find the dir, the tool's own purge command, and the
# STANDARD default folders. Only those defaults may ever be raw-deleted (when
# the tool is absent) — never a tool-reported path, which a user can point
# anywhere. conda has no raw fallback: environments are built from pkgs/.
PACKAGE_CACHES = {
    "pip": {"label": "pip wheel cache", "tool": "pip",
            "dir_cmd": ["cache", "dir"], "purge": ["cache", "purge"],
            "defaults": lambda: [os.path.join(_lad(), "pip", "Cache"),
                                 os.path.join(_home(), ".cache", "pip")]},
    "conda": {"label": "conda package cache", "tool": "conda",
              "dir_cmd": None, "purge": ["clean", "--packages", "--tarballs", "--yes"],
              "defaults": lambda: [], "raw_fallback": False},
    "uv": {"label": "uv cache", "tool": "uv",
           "dir_cmd": ["cache", "dir"], "purge": ["cache", "clean"],
           "defaults": lambda: [os.path.join(_lad(), "uv", "cache")]},
    "npm": {"label": "npm cache", "tool": "npm",
            "dir_cmd": ["config", "get", "cache"], "purge": ["cache", "clean", "--force"],
            "defaults": lambda: [os.path.join(_lad(), "npm-cache")]},
    "yarn": {"label": "Yarn cache", "tool": "yarn",
             "dir_cmd": ["cache", "dir"], "purge": ["cache", "clean"],
             "defaults": lambda: [os.path.join(_lad(), "Yarn", "Cache"),
                                  os.path.join(_home(), ".yarn", "berry", "cache")]},
}


def package_cache_allowlist(key):
    t = PACKAGE_CACHES.get(key) or {}
    if t.get("raw_fallback") is False:
        return []
    return [os.path.normcase(os.path.abspath(p)) for p in t["defaults"]()]


def _sane_dir(path):
    """A tool-reported cache dir we are willing to SIZE (never to delete)."""
    from core.safety import is_excluded_path
    if not path or not os.path.isdir(path):
        return False
    excluded, _ = is_excluded_path(path)
    return not excluded


def package_caches(run=None, which=None):
    """Size each package cache and say how it would be cleaned. Read-only."""
    import shutil
    from scanners.network import run_cmd
    run = run or run_cmd
    which = which or shutil.which
    rows = []
    for key, t in PACKAGE_CACHES.items():
        exe = which(t["tool"])
        dirs, source = [], ""
        if exe and t["dir_cmd"]:
            rc, out = run([exe] + t["dir_cmd"], 60)
            line = (out or "").strip().splitlines()[-1].strip() if rc == 0 and (out or "").strip() else ""
            if line and _sane_dir(line):
                dirs, source = [line], f"{t['tool']} {' '.join(t['dir_cmd'])}"
        if exe and key == "conda":
            rc, out = run([exe, "info", "--json"], 90)
            try:
                dirs = [d for d in json.loads(out).get("pkgs_dirs", []) if _sane_dir(d)]
                source = "conda info"
            except (ValueError, AttributeError):
                dirs = []
            if not dirs:
                c = scan_conda_cache()
                dirs = [c["path"]] if c["present"] else []
        if not dirs:
            dirs = [d for d in t["defaults"]() if os.path.isdir(d)]
            source = source or "default location"
        total = files = 0
        for d in dirs:
            b, n = _dir_size(d)
            total += b
            files += n
        if exe:
            method = f"{t['tool']} {' '.join(t['purge'])}"
        elif dirs and package_cache_allowlist(key):
            method = "permanent delete of the default cache folder's contents (tool not on PATH)"
        else:
            method = ""
        rows.append({"key": key, "label": t["label"], "tool": t["tool"],
                     "tool_path": exe or "", "tool_present": bool(exe),
                     "dirs": dirs, "dir_source": source, "present": bool(dirs) or bool(exe),
                     "bytes": total, "bytes_fmt": format_bytes(total), "files": files,
                     "method": method, "cleanable": bool(method) and (total > 0 or bool(exe)),
                     "note": ("" if method or not dirs else
                              f"{t['tool']} is not on PATH and this cache is only safe to clear "
                              f"with {t['tool']} itself — report only.")})
    total = sum(r["bytes"] for r in rows)
    return {"caches": rows, "total_bytes": total, "total_fmt": format_bytes(total),
            "note": "These caches only save downloads when reinstalling; packages are downloaded again when needed."}



# ─── #8 Docker disk usage (via the docker CLI) ─────────────────
def _json_lines(out):
    rows = []
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def _docker_size(text):
    """'1.2GB' / '512.3MB' / '0B' (docker uses SI units) -> bytes."""
    m = re.match(r"([\d.]+)\s*([kKMGT]?B)", (text or "").strip())
    if not m:
        return 0
    mult = {"B": 1, "kB": 1000, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4}
    return int(round(float(m.group(1)) * mult.get(m.group(2), 1)))


def docker_report(run=None, which=None):
    """Dangling images, build cache and stopped containers. Read-only."""
    import shutil
    from scanners.network import run_cmd
    run = run or run_cmd
    exe = (which or shutil.which)("docker")
    if not exe:
        return {"docker": False, "engine_running": False, "report_only": True,
                "categories": [], "note": "Docker is not installed (no docker command on PATH)."}
    rc, out = run([exe, "system", "df", "--format", "{{json .}}"], 60)
    if rc != 0:
        return {"docker": True, "engine_running": False, "report_only": True, "categories": [],
                "note": "Docker is installed but its engine is not running — start Docker Desktop "
                        "to see and reclaim its disk usage. " + (out or "").strip()[:160]}
    df = {r.get("Type", ""): r for r in _json_lines(out)}
    _, dang_out = run([exe, "images", "--filter", "dangling=true", "--format", "{{json .}}"], 60)
    dangling = _json_lines(dang_out)
    _, ps_out = run([exe, "ps", "-a", "--filter", "status=exited", "--filter", "status=created",
                     "--format", "{{json .}}"], 60)
    stopped = _json_lines(ps_out)
    build = df.get("Build Cache", {})
    images = df.get("Images", {})
    cats = [
        {"key": "dangling_images", "label": "Dangling images",
         "detail": f"{len(dangling)} untagged image layer set(s) left behind by rebuilds",
         "count": len(dangling), "bytes": sum(_docker_size(d.get("Size")) for d in dangling),
         "command": "docker image prune -f", "items": [d.get("ID", "") for d in dangling][:50]},
        {"key": "build_cache", "label": "Build cache",
         "detail": f"Reclaimable: {build.get('Reclaimable', '0B')}",
         "count": int(build.get("TotalCount") or 0) if str(build.get("TotalCount", "")).isdigit() else 0,
         "bytes": _docker_size(build.get("Reclaimable", "0B").split(" ")[0]),
         "command": "docker builder prune -f", "items": []},
        {"key": "stopped_containers", "label": "Stopped containers",
         "detail": f"{len(stopped)} container(s) not running",
         "count": len(stopped), "bytes": 0,
         "command": "docker container prune -f",
         "items": [f"{c.get('Names', '')} ({c.get('Image', '')}) — {c.get('Status', '')}" for c in stopped][:50]},
    ]
    for c in cats:
        c["bytes_fmt"] = format_bytes(c["bytes"]) if c["bytes"] else "—"
    return {"docker": True, "engine_running": True, "report_only": False, "categories": cats,
            "images_total": images.get("Size", ""), "images_reclaimable": images.get("Reclaimable", ""),
            "system_prune_all": {
                "command": "docker system prune -a -f",
                "warning": "Removes EVERY image not used by a container (including tagged model and "
                           "base images you will have to pull again), all stopped containers, unused "
                           "networks and the build cache. Volumes are not touched."},
            "note": "Each category runs Docker's own scoped prune command. Volumes are never pruned."}



# ─── Shared walker for #9 / #10: user-selected roots only ──────
_WALK_SKIP_DIRS = {"$recycle.bin", "system volume information", ".git", "node_modules",
                   "site-packages", "__pycache__", ".venv", "venv", ".tox", ".cache"}


def known_model_dirs():
    """Stores the AI managers already own (#5/#6 and the AI Storage Report).
    #9 must not report files inside them as 'sprawl'."""
    dirs = list(hf_hub_dirs())
    for fn in (scan_ollama, scan_lmstudio, scan_comfyui, scan_torch_hub):
        try:
            e = fn()
            if e.get("present"):
                dirs.append(e["path"])
        except Exception:
            pass
    return [os.path.normcase(os.path.abspath(d)) for d in dirs if d]


def _under_any(path, roots):
    p = os.path.normcase(os.path.abspath(path))
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def walk_user_roots(roots, skip_roots=()):
    """Yield (dirpath, dirnames, filenames) over USER-SELECTED roots, applying
    the same exclusions as the other finders. ``dirnames`` may be pruned by
    the caller. Roots are validated by routes.scanroots before they get here."""
    from core.safety import is_excluded_path
    skip_roots = list(skip_roots)
    for root in roots:
        excluded, _ = is_excluded_path(root)
        if excluded or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            keep = []
            for d in dirnames:
                sub = os.path.join(dirpath, d)
                if d.lower() in _WALK_SKIP_DIRS or is_excluded_path(sub)[0] or _under_any(sub, skip_roots):
                    continue
                keep.append(d)
            dirnames[:] = keep
            yield dirpath, dirnames, filenames


# ─── #9 Dataset sprawl (report only) ───────────────────────────
DATASET_EXTS = {".parquet", ".csv", ".arrow", ".bin", ".safetensors", ".pt", ".pth",
                ".gguf", ".npz", ".tar", ".jsonl", ".feather", ".h5", ".ckpt", ".onnx"}
DATASET_MIN_MB = 100
MAX_DATASET_FILES = 2000


def find_datasets(roots, min_mb=DATASET_MIN_MB):
    """Large dataset/weight-shaped files OUTSIDE known model stores, grouped
    by folder. Reads attributes only — never opens a file, and skips
    online-only cloud placeholders so nothing is downloaded."""
    from core.safety import is_cloud_placeholder
    threshold = max(1, int(min_mb)) * 1024 * 1024
    model_dirs = known_model_dirs()
    folders, files, truncated = {}, 0, False
    root_totals = {r: 0 for r in roots}
    for dirpath, _, filenames in walk_user_roots(roots, model_dirs):
        for f in filenames:
            ext = os.path.splitext(f)[1].lower()
            if ext not in DATASET_EXTS:
                continue
            fp = os.path.join(dirpath, f)
            try:
                st = os.stat(fp, follow_symlinks=False)
            except (OSError, ValueError):
                continue
            if st.st_size < threshold or is_cloud_placeholder(st):
                continue
            if files >= MAX_DATASET_FILES:
                truncated = True
                continue
            files += 1
            g = folders.setdefault(dirpath, {"folder": dirpath, "bytes": 0, "count": 0,
                                             "files": [], "exts": set()})
            g["bytes"] += st.st_size
            g["count"] += 1
            g["exts"].add(ext)
            g["files"].append({"path": fp, "name": f, "bytes": st.st_size,
                               "bytes_fmt": format_bytes(st.st_size),
                               "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")})
            for r in roots:
                if _under_any(fp, [os.path.normcase(os.path.abspath(r))]):
                    root_totals[r] += st.st_size
                    break
    groups = sorted(folders.values(), key=lambda g: g["bytes"], reverse=True)
    for g in groups:
        g["exts"] = sorted(g["exts"])
        g["bytes_fmt"] = format_bytes(g["bytes"])
        g["files"].sort(key=lambda x: x["bytes"], reverse=True)
        g["files"] = g["files"][:25]
    total = sum(g["bytes"] for g in groups)
    by_root = [{"root": r, "label": os.path.basename(r.rstrip("\\/")) or r,
                "bytes": b, "bytes_fmt": format_bytes(b)} for r, b in root_totals.items() if b]
    headline = (f"You have {format_bytes(total)} of datasets/weights in "
                + ", ".join(x["label"] for x in by_root) + "." if total else
                f"No dataset or weight files over {min_mb} MB were found in the chosen folders.")
    return {"groups": groups, "by_root": by_root, "total_bytes": total,
            "total_fmt": format_bytes(total), "files": files, "truncated": truncated,
            "threshold_mb": int(min_mb), "headline": headline,
            "excluded_model_dirs": model_dirs, "report_only": True}



# ─── #10 Training run outputs / checkpoints ────────────────────
RUN_DIR_NAMES = {"runs", "checkpoints", "outputs", "wandb", "lightning_logs", "mlruns", ".neptune"}
_GENERIC_RUN_NAMES = {"runs", "outputs", "checkpoints"}
_ML_EXTS = {".ckpt", ".pt", ".pth", ".safetensors", ".bin", ".h5", ".keras", ".pkl", ".npz"}
_ML_NAMES = ("events.out.tfevents", "wandb-metadata.json", "wandb-summary.json", "mlmodel",
             "hparams.yaml", "meta.yaml", "trainer_state.json", "optimizer.pt", "config.json")
_EVIDENCE_SCAN_LIMIT = 3000


def _run_dir_facts(path):
    """(bytes, files, newest_mtime, evidence[list]) for one run directory."""
    total = files = 0
    newest = 0.0
    evidence = set()
    for dirpath, _, filenames in os.walk(path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            try:
                st = os.stat(fp, follow_symlinks=False)
            except (OSError, ValueError):
                continue
            total += st.st_size
            files += 1
            newest = max(newest, st.st_mtime)
            if files <= _EVIDENCE_SCAN_LIMIT and len(evidence) < 4:
                low = f.lower()
                ext = os.path.splitext(low)[1]
                if ext in _ML_EXTS:
                    evidence.add(f"{ext} weights/checkpoints")
                elif any(low.startswith(n) or low == n for n in _ML_NAMES):
                    evidence.add(low.split(".")[0] if low.startswith("events.out") else low)
    return total, files, newest, sorted(evidence)


def find_run_outputs(roots):
    """Training-output folders by name, with size, age and the evidence that
    they hold ML artefacts. Read-only; nothing is ever pre-selected."""
    found = []
    now = datetime.now().timestamp()
    for dirpath, dirnames, _ in walk_user_roots(roots):
        hits = [d for d in dirnames if d.lower() in RUN_DIR_NAMES]
        for d in hits:
            path = os.path.join(dirpath, d)
            b, n, newest, evidence = _run_dir_facts(path)
            if not n:
                continue
            age_days = max(0, int((now - newest) // 86400)) if newest else None
            generic = d.lower() in _GENERIC_RUN_NAMES and not evidence
            found.append({"id": os.path.normcase(os.path.abspath(path)), "path": path, "name": d,
                          "parent": dirpath, "bytes": b, "bytes_fmt": format_bytes(b), "files": n,
                          "newest": datetime.fromtimestamp(newest).strftime("%Y-%m-%d") if newest else "—",
                          "age_days": age_days, "evidence": evidence,
                          "warning": ("common folder name and no ML files found inside — check "
                                      "before removing" if generic else "")})
        # Never descend into a matched run folder (its own runs/ etc. are part of it).
        dirnames[:] = [d for d in dirnames if d not in hits]
    found.sort(key=lambda r: r["bytes"], reverse=True)
    total = sum(r["bytes"] for r in found)
    return {"dirs": found, "total_bytes": total, "total_fmt": format_bytes(total),
            "note": "Nothing is selected for you. Removed folders go to the Recycle Bin after a "
                    "System Restore point."}
