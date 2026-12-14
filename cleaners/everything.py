"""v1.4 Scan Everything + One-Click Optimize.

One front door over the EXISTING scanners and cleaners — no clean logic is
forked here:

  scan     scanners.deepclean.scan_deepclean, scanners.largefiles.scan_large_files,
           scanners.duplicates.scan_duplicates, scanners.ai_storage.package_caches,
           scanners.ai_storage.scan_ai_storage, scanners.clutter (installers,
           hibernation), routes.apps.list_startup_items, scanners.posture.scan_posture
  apply    cleaners.deepclean.apply_deepclean, cleaners.ai_storage.clean_package_caches,
           core.safety.send_to_recycle_bin (user files), core.startup.set_startup_enabled

Every finding carries a SAFETY label:
  safe     regenerable temp/cache — PRE-CHECKED
  review   user files, startup changes, anything with user data — UNCHECKED
  caution  hard or impossible to undo — UNCHECKED
Read-only findings (security posture, AI model storage, hibernation) are
never actionable from here; they point to the page that handles them.

Optimize only accepts finding ids from the most recent scan, and acts on the
plan recorded server-side for that id — never on paths sent by the client.
A System Restore point is created once, before the batch, whenever the
selection touches user files, startup settings or a non-regenerable target;
if it cannot be created the run stops until the user explicitly confirms.
"""
import os
import threading
from datetime import datetime

from core import activity_log
from core.state import IS_WINDOWS
from core.util import log_activity, log_undo, format_bytes
from core.safety import guard_batch, send_to_recycle_bin, check_deletable

SAFE, REVIEW, CAUTION = "safe", "review", "caution"
LARGE_FILE_MB = 500
MAX_LARGE = 15
MAX_DUP_GROUPS = 15

_lock = threading.Lock()

scan_state = {"status": "idle", "progress": 0, "current": "", "steps": [],
              "findings": [], "totals": {}, "started_at": None, "completed_at": None}
optimize_state = {"status": "idle", "progress": 0, "current": "", "result": None,
                  "restore_point": None, "message": "", "started_at": None,
                  "completed_at": None}
# id -> what Optimize does for that finding. Server-side only.
_plans = {}
_pkg_report = {}


def _finding(fid, kind, category, title, detail, bytes_=0, safety=REVIEW,
             actionable=True, destination="recycle_bin", page="", count=0):
    return {"id": fid, "kind": kind, "category": category, "title": title,
            "detail": detail, "bytes": int(bytes_ or 0), "bytes_fmt": format_bytes(int(bytes_ or 0)),
            "count": int(count or 0), "safety": safety,
            "checked": bool(actionable and safety == SAFE),
            "actionable": bool(actionable), "destination": destination, "page": page}


# ─── Scan steps (each returns (findings, plans)) ───────────────
def _scan_deepclean():
    from scanners.deepclean import scan_deepclean, RISK_SAFE, RISK_HIGH
    rep = scan_deepclean()
    out, plans = [], {}
    for t in rep.get("targets", []):
        if not t.get("bytes"):
            continue
        fid = f"deepclean:{t['key']}"
        if t.get("report_only"):
            out.append(_finding(fid, "deepclean", "Junk & temporary files", t["label"],
                                t.get("note") or t.get("description", ""), t["bytes"],
                                REVIEW, actionable=False, destination="none", page="deepclean",
                                count=t.get("count")))
            continue
        safety = (SAFE if t["risk"] == RISK_SAFE and t.get("default_on") else
                  CAUTION if t["risk"] == RISK_HIGH else REVIEW)
        if t["key"] == "recycle_bin":
            safety = CAUTION          # emptying the bin is permanent
        dest = "permanent" if t.get("permanent") else "recycle_bin"
        detail = t.get("description", "")
        if t.get("regenerable"):
            detail += " Regenerates automatically — the space is freed right away."
        out.append(_finding(fid, "deepclean", "Junk & temporary files", t["label"], detail,
                            t["bytes"], safety, destination=dest, page="deepclean",
                            count=t.get("count")))
        plans[fid] = {"kind": "deepclean", "key": t["key"],
                      "regenerable": bool(t.get("regenerable"))}
    return out, plans


def _user_roots():
    """The default-on suggested folders (Downloads, Desktop), minus anything
    cloud-synced: removing a synced file removes the cloud copy too, so those
    are left to the dedicated pages where the user picks every file."""
    from scanners.largefiles import suggested_roots
    return [r["path"] for r in suggested_roots() if r["default_on"] and not r["cloud_synced"]]


def _scan_large_files(roots):
    from scanners.largefiles import scan_large_files, largefiles_results
    scan_large_files(roots, LARGE_FILE_MB)
    files = [f for f in largefiles_results.get("files", [])
             if not f.get("cloud_synced") and not f.get("protected")]
    files.sort(key=lambda f: f["size"], reverse=True)
    out, plans = [], {}
    for i, f in enumerate(files[:MAX_LARGE]):
        fid = f"large:{i}"
        out.append(_finding(fid, "large_file", "Large files", f["name"],
                            f"{f['path']} — over {LARGE_FILE_MB} MB. Make sure you no longer "
                            f"need it; it goes to the Recycle Bin.", f["size"], REVIEW,
                            page="largefiles", count=1))
        plans[fid] = {"kind": "files", "paths": [f["path"]], "sizes": {f["path"]: f["size"]}}
    return out, plans


def _scan_duplicates(roots, taken):
    from scanners.duplicates import scan_duplicates, duplicates_results
    scan_duplicates(roots)
    out, plans = [], {}
    n = 0
    for g in duplicates_results.get("groups", []):
        copies = sorted(g["copies"], key=lambda c: c.get("mtime", 0))
        keep = copies[0]                       # the oldest copy survives
        extras = [c for c in copies[1:]
                  if not c.get("cloud_synced") and not c.get("protected")
                  and os.path.normcase(c["path"]) not in taken]
        if not extras:
            continue
        fid = f"dup:{g['hash']}"
        out.append(_finding(
            fid, "duplicates", "Duplicate files", f"{keep['name']} — {len(extras)} extra cop(ies)",
            f"Keeps the oldest copy ({keep['path']}) and moves the {len(extras)} other "
            f"identical cop(ies) to the Recycle Bin.", g["size"] * len(extras), REVIEW,
            page="duplicates", count=len(extras)))
        plans[fid] = {"kind": "files", "paths": [c["path"] for c in extras],
                      "sizes": {c["path"]: c["size"] for c in extras}, "keep": keep["path"]}
        n += 1
        if n >= MAX_DUP_GROUPS:
            break
    return out, plans


def _scan_installers(taken):
    from scanners.clutter import scan_downloads_installers
    rep = scan_downloads_installers()
    files = [f for f in rep.get("files", [])
             if (f.get("old_installer") or f.get("installed_product"))
             and os.path.normcase(f["path"]) not in taken]
    if not files:
        return [], {}
    total = sum(f["size"] for f in files)
    fid = "installers"
    return [_finding(fid, "installers", "Clutter", f"{len(files)} old or already-installed installer(s) in Downloads",
                     "Setup files for programs that are already installed, or older "
                     "versions of an installer you also have a newer copy of. They go to "
                     "the Recycle Bin.", total, REVIEW, page="clutter", count=len(files))], \
        {fid: {"kind": "files", "paths": [f["path"] for f in files],
               "sizes": {f["path"]: f["size"] for f in files}}}


def _scan_package_caches():
    from scanners.ai_storage import package_caches
    rep = package_caches()
    global _pkg_report
    _pkg_report = rep
    out, plans = [], {}
    for r in rep.get("caches", []):
        if not r.get("cleanable") or not r.get("bytes"):
            continue
        fid = f"pkg:{r['key']}"
        out.append(_finding(fid, "package_cache", "Developer & AI caches", r["label"],
                            f"Downloaded packages kept so reinstalls need no download; cleared with "
                            f"{r['method']}. Packages are downloaded again when needed.",
                            r["bytes"], SAFE, destination="permanent", page="ai-storage",
                            count=r.get("files")))
        plans[fid] = {"kind": "package_cache", "key": r["key"]}
    return out, plans


def _scan_ai_models():
    from scanners.ai_storage import scan_ai_storage
    rep = scan_ai_storage()
    models = [t for t in rep.get("tools", [])
              if t.get("present") and t.get("bytes")
              and str(t.get("tool", "")).lower() not in ("pip", "conda", "pip cache", "conda cache")]
    out = []
    for t in models:
        out.append(_finding(f"ai:{t['tool']}", "ai_models", "Developer & AI caches",
                            f"{t['tool']} model storage",
                            "Downloaded AI models. Report only — models are never removed "
                            "by Optimize; manage them on the AI Storage page.",
                            t["bytes"], REVIEW, actionable=False, destination="none",
                            page="ai-storage"))
    return out, {}


def _scan_hibernation():
    from scanners.clutter import hibernation_info
    h = hibernation_info()
    if not h.get("present") or not h.get("bytes"):
        return [], {}
    return [_finding("hibernation", "hibernation", "Clutter", "Hibernation file (hiberfil.sys)",
                     h.get("warning", ""), h["bytes"], CAUTION, actionable=False,
                     destination="none", page="clutter")], {}


def _scan_startup():
    from routes.apps import list_startup_items
    ok, items, err = list_startup_items(("HKCU", "HKLM", "HKLM32"))
    if not ok:
        raise RuntimeError(err)
    out, plans = [], {}
    for it in items:
        # can_toggle carries the denylist and the administrator check.
        if not it.get("enabled", True) or not it.get("can_toggle") or \
                it.get("category") not in ("safe_to_disable", "review"):
            continue
        fid = f"startup:{it['hive']}:{it['name']}"
        out.append(_finding(fid, "startup", "Startup programs",
                            f"Stop {it['name']} starting with Windows",
                            (it.get("recommendation") or "") +
                            " Reversible — switch it back on from the Startup Manager.",
                            0, REVIEW, destination="setting", page="speedup"))
        out[-1]["impact"] = it.get("impact", "")
        plans[fid] = {"kind": "startup", "name": it["name"], "hive": it["hive"],
                      "path": it.get("path", "")}
    return out, plans


def _scan_posture():
    from scanners.posture import scan_posture, REVIEW as P_REVIEW
    rep = scan_posture()
    out = []
    for i, s in enumerate(rep.get("signals", [])):
        if s.get("status") != P_REVIEW:
            continue
        out.append(_finding(f"posture:{i}", "posture", "Security posture",
                            f"{s['area']}: {s['check']}", s.get("detail", ""), 0, REVIEW,
                            actionable=False, destination="none", page="cybersecurity"))
    return out, {}


STEPS = [
    ("deepclean", "Junk & temporary files"),
    ("package_caches", "Package caches"),
    ("ai_models", "AI model storage"),
    ("large_files", "Large files"),
    ("installers", "Old installers"),
    ("duplicates", "Duplicate files"),
    ("hibernation", "Hibernation file"),
    ("startup", "Startup programs"),
    ("posture", "Security posture"),
]


def run_scan():
    """Run every scanner, in order, into scan_state. Deletes nothing."""
    with _lock:
        if scan_state["status"] == "scanning":
            return dict(scan_state)
        scan_state.update({
            "status": "scanning", "progress": 0, "current": "Starting…", "findings": [],
            "totals": {}, "steps": [{"key": k, "label": l, "status": "pending", "found": 0}
                                    for k, l in STEPS],
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "completed_at": None})
    log_activity("Scan Everything started (report only)", "TASK")
    findings, plans = [], {}
    roots = []
    taken = set()
    try:
        roots = _user_roots()
    except Exception as e:
        log_activity(f"Scan Everything: could not resolve user folders: {e}", "WARN")

    def _run(key):
        if key == "deepclean":
            return _scan_deepclean()
        if key == "package_caches":
            return _scan_package_caches()
        if key == "ai_models":
            return _scan_ai_models()
        if key == "large_files":
            return _scan_large_files(roots) if roots else ([], {})
        if key == "installers":
            return _scan_installers(taken)
        if key == "duplicates":
            return _scan_duplicates(roots, taken) if roots else ([], {})
        if key == "hibernation":
            return _scan_hibernation()
        if key == "startup":
            return _scan_startup()
        if key == "posture":
            return _scan_posture()
        return [], {}

    for i, (key, label) in enumerate(STEPS):
        with _lock:
            scan_state["current"] = f"Scanning: {label}…"
            scan_state["progress"] = int(i / len(STEPS) * 100)
            scan_state["steps"][i]["status"] = "running"
        try:
            f, p = _run(key)
            status, msg = "done", ""
        except Exception as e:
            f, p, status, msg = [], {}, "error", str(e)
            log_activity(f"Scan Everything: {label} failed: {e}", "WARN")
        for plan in p.values():
            for path in plan.get("paths", []):
                taken.add(os.path.normcase(path))
        findings.extend(f)
        plans.update(p)
        with _lock:
            scan_state["steps"][i].update(status=status, found=len(f), message=msg)
            scan_state["findings"] = list(findings)

    order = {SAFE: 0, REVIEW: 1, CAUTION: 2}
    findings.sort(key=lambda x: (not x["actionable"], order[x["safety"]], -x["bytes"]))
    act = [f for f in findings if f["actionable"]]
    totals = {
        "findings": len(findings),
        "actionable": len(act),
        "reclaimable_bytes": sum(f["bytes"] for f in act),
        "safe_bytes": sum(f["bytes"] for f in act if f["safety"] == SAFE),
        "review": sum(1 for f in findings if f["safety"] != SAFE),
    }
    totals["reclaimable_fmt"] = format_bytes(totals["reclaimable_bytes"])
    totals["safe_fmt"] = format_bytes(totals["safe_bytes"])
    with _lock:
        _plans.clear()
        _plans.update(plans)
        scan_state.update({"status": "complete", "progress": 100, "current": "",
                           "findings": findings, "totals": totals,
                           "completed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    log_activity(f"Scan Everything complete — {len(findings)} finding(s), "
                 f"{totals['safe_fmt']} safe to clean now", "SUCCESS")
    return dict(scan_state)


# ─── Optimize ──────────────────────────────────────────────────
def plan_for(ids):
    """(plans, refused): only ids from the latest scan with an action."""
    with _lock:
        known = dict(_plans)
    plans, refused = [], []
    for fid in ids or []:
        p = known.get(fid)
        (plans.append((fid, p)) if p else refused.append(fid))
    return plans, refused


def needs_restore_point(plans):
    """Only a selection of regenerable caches (and package caches) runs
    without one — anything touching user files, settings or a
    non-regenerable target gets a restore point first."""
    for _fid, p in plans:
        if p["kind"] == "package_cache":
            continue
        if p["kind"] == "deepclean" and p.get("regenerable"):
            continue
        return True
    return False


def _set(**kw):
    with _lock:
        optimize_state.update(kw)


def _run_deepclean_with_progress(keys, rp, lo, hi):
    from cleaners.deepclean import apply_deepclean, deepclean_state
    result = {}
    t = threading.Thread(target=lambda: result.update(apply_deepclean(keys, restore_point=rp)),
                         daemon=True)
    t.start()
    while t.is_alive():
        t.join(0.3)
        cur = deepclean_state.get("current") or ""
        pct = int(deepclean_state.get("progress") or 0)
        _set(progress=lo + int((hi - lo) * pct / 100),
             current=f"Cleaning: {cur}…" if cur else "Cleaning junk files…")
    return result


def run_optimize(ids, proceed_without_restore_point=False):
    """Run the selected findings as one operation. Returns optimize_state."""
    with _lock:
        if optimize_state["status"] == "running":
            return dict(optimize_state)
        optimize_state.update({
            "status": "running", "progress": 0, "current": "Starting…", "result": None,
            "restore_point": None, "message": "",
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "completed_at": None})
    op = None
    try:
        plans, refused = plan_for(ids)
        if not plans:
            _set(status="complete", progress=100, current="",
                 message="Nothing selected that can be cleaned — scan again and tick at least one item.",
                 result={"rows": [], "count": 0, "bytes_permanent": 0, "bytes_recycled": 0,
                         "skipped": 0, "refused": refused})
            return dict(optimize_state)

        log_activity(f"One-click Optimize started for {len(plans)} item(s)", "TASK")
        op = activity_log.start("optimize")

        # ── Restore point: once, before anything is touched ──
        if needs_restore_point(plans):
            _set(current="Creating a System Restore point…", progress=2)
            ok, payload = guard_batch([fid for fid, _ in plans], proceed_without_restore_point,
                                      description="MTT Optimizer — before One-click Optimize")
            rp = payload["restore_point"]
            activity_log.set_restore_point(op, rp)
            if not ok:
                activity_log.finish(op, status="blocked", message=payload["message"])
                _set(status="blocked", current="", restore_point=rp, message=payload["message"],
                     completed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                return dict(optimize_state)
        else:
            rp = {"created": False, "message": (
                "Not needed — this selection is only temporary and cache files that "
                "regenerate, deleted inside the allowlist.")}
            activity_log.set_restore_point(op, rp)
        _set(restore_point=rp)

        rows = []
        by_kind = {}
        for fid, p in plans:
            by_kind.setdefault(p["kind"], []).append((fid, p))

        # ── 1. Junk & temp files (Deep Clean) ──
        if "deepclean" in by_kind:
            keys = [p["key"] for _, p in by_kind["deepclean"]]
            st = _run_deepclean_with_progress(keys, rp, 5, 55)
            for r in st.get("results", []):
                rows.append({"label": r["label"], "count": r.get("count", 0),
                             "bytes": r.get("bytes", 0),
                             "destination": r.get("destination") or (
                                 "permanent" if r.get("permanent") else "recycle_bin"),
                             "skipped": int(r.get("in_use") or 0) + int(r.get("denied") or 0),
                             "note": r.get("note", ""),
                             "error": (r["errors"][0].get("error", "") if r.get("errors")
                                       and not r.get("count") else "")})
            activity_log.add_section(op, "Junk & temporary files (Deep Clean)",
                                     count=sum(int(r.get("count") or 0) for r in st.get("results", [])),
                                     bytes_freed=sum(int(r.get("bytes") or 0) for r in st.get("results", [])),
                                     note="Per-target detail is in the Deep Clean entry.")

        # ── 2. Package caches ──
        if "package_cache" in by_kind:
            from cleaners.ai_storage import clean_package_caches
            _set(current="Clearing package caches…", progress=60)
            keys = [p["key"] for _, p in by_kind["package_cache"]]
            payload, _code = clean_package_caches(keys, _pkg_report, confirm=True)
            for r in payload.get("results", []):
                rows.append({"label": r.get("label", r["key"]), "count": 1 if r.get("bytes") else 0,
                             "bytes": r.get("bytes", 0), "destination": "permanent",
                             "skipped": 0, "note": r.get("method") or r.get("message", ""),
                             "error": (r["errors"][0].get("error", "") if r.get("errors") else "")})
            activity_log.add_section(op, "Package caches", count=len(keys),
                                     bytes_freed=payload.get("bytes", 0), permanent=True,
                                     note="Cleared with each tool's own purge command.")

        # ── 3. User files: ONE Recycle Bin batch ──
        if "files" in by_kind:
            _set(current="Moving selected files to the Recycle Bin…", progress=70)
            paths, sizes, blocked = [], {}, []
            for _fid, p in by_kind["files"]:
                for path in p["paths"]:
                    if path in sizes:
                        continue
                    ok, why = check_deletable(path)
                    if not ok:
                        blocked.append({"path": path, "reason": why})
                        continue
                    if not os.path.exists(path):
                        continue
                    paths.append(path)
                    sizes[path] = p["sizes"].get(path, 0)
            r = send_to_recycle_bin(paths, sizes=sizes) if paths else {
                "recycled": [], "bytes": 0, "permanent": False, "errors": [], "blocked": [],
                "in_use": 0, "message": ""}
            r["blocked"] = list(r.get("blocked") or []) + blocked
            gone = set(r["recycled"])
            labels = {"large_file": "Large files", "duplicates": "Duplicate copies",
                      "installers": "Old installers"}
            for kind_key, label in labels.items():
                fids = [fid for fid, p in by_kind["files"]
                        if fid.split(":")[0] == {"large_file": "large", "duplicates": "dup",
                                                 "installers": "installers"}[kind_key]]
                if not fids:
                    continue
                mine = [path for fid, p in by_kind["files"] if fid in fids for path in p["paths"]]
                moved = [x for x in mine if x in gone]
                rows.append({"label": label, "count": len(moved),
                             "bytes": sum(sizes.get(x, 0) for x in moved),
                             "destination": "permanent" if r.get("permanent") else "recycle_bin",
                             "skipped": len([x for x in mine if x not in gone]),
                             "note": "Restorable from the Recycle Bin."})
            activity_log.add_section(
                op, "Your files (large, duplicate, old installers)", count=len(gone),
                bytes_freed=r["bytes"],
                items=activity_log.make_items(r["recycled"], sizes,
                                              "permanent" if r.get("permanent") else "recycled"),
                skipped=r["blocked"], errors=r.get("errors"), permanent=bool(r.get("permanent")),
                note=r.get("message", ""))
            if gone:
                log_undo("recycle", f"One-click Optimize: {len(gone)} file(s) to the Recycle Bin",
                         {"count": len(gone), "bytes": r["bytes"], "recoverable": True})

        # ── 4. Startup programs (reversible setting) ──
        if "startup" in by_kind:
            from core.startup import set_startup_enabled, StartupToggleError
            _set(current="Updating startup programs…", progress=90)
            done, errs = 0, []
            for _fid, p in by_kind["startup"]:
                try:
                    if IS_WINDOWS:
                        set_startup_enabled(p["name"], p["hive"], False, p.get("path", ""))
                    log_undo("startup_toggle", f"Disabled startup item: {p['name']}",
                             {"name": p["name"], "hive": p["hive"], "enabled": False,
                              "path": p.get("path", "")})
                    done += 1
                except (StartupToggleError, ImportError, OSError) as e:
                    errs.append({"path": p["name"], "error": getattr(e, "message", str(e))})
            rows.append({"label": "Startup programs", "count": done, "bytes": 0,
                         "destination": "setting", "skipped": len(errs),
                         "note": "Switched off, not removed — turn any back on from the Startup Manager.",
                         "error": errs[0]["error"] if errs and not done else ""})
            activity_log.add_section(op, "Startup programs", count=done, errors=errs,
                                     note="Disabled via StartupApproved — reversible.")

        result = summarize(rows)
        result["refused"] = refused
        activity_log.finish(op, message=result["message"])
        log_activity(f"One-click Optimize complete — {result['message']}", "SUCCESS")
        _set(status="complete", progress=100, current="", result=result,
             message=result["message"], log_id=(op or {}).get("id", ""),
             completed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception as e:
        log_activity(f"One-click Optimize failed: {e}", "ERROR")
        if op:
            activity_log.finish(op, status="failed", message=str(e))
        _set(status="failed", current="", message=f"Optimize failed: {e}",
             completed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return dict(optimize_state)


def summarize(rows):
    count = sum(int(r.get("count") or 0) for r in rows if r["destination"] != "setting")
    perm = sum(int(r.get("bytes") or 0) for r in rows if r["destination"] == "permanent")
    rec = sum(int(r.get("bytes") or 0) for r in rows if r["destination"] == "recycle_bin")
    settings_changed = sum(int(r.get("count") or 0) for r in rows if r["destination"] == "setting")
    skipped = sum(int(r.get("skipped") or 0) for r in rows)
    parts = []
    if perm:
        parts.append(f"{format_bytes(perm)} freed now")
    if rec:
        parts.append(f"{format_bytes(rec)} moved to the Recycle Bin (freed when you empty it)")
    if count or parts:
        msg = f"Removed {format_bytes(perm + rec)} across {count:,} item(s): " + "; ".join(parts) + "."
    else:
        msg = "Nothing to clean — the selected items were already tidy."
    if settings_changed:
        msg += f" {settings_changed} startup program(s) switched off."
    if skipped:
        msg += f" {skipped:,} item(s) skipped (in use, protected or access denied)."
    return {"rows": rows, "count": count, "bytes_permanent": perm, "bytes_recycled": rec,
            "bytes_total": perm + rec, "settings_changed": settings_changed,
            "skipped": skipped, "message": msg}
