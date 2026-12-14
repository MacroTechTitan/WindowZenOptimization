"""Full-system scan/clean orchestration and the auto-clean scheduler."""
import time
from datetime import datetime

from apscheduler.triggers.cron import CronTrigger

from core.state import scan_results, cleaning_status, scheduler
from core.config import settings
from core.util import log_activity, format_bytes
from core import activity_log
from cleaners.targets import get_active_targets, scan_target, clean_target
from scanners.registry import scan_registry


def run_system_scan():
    log_activity("Starting comprehensive system scan...", "TASK")
    targets = get_active_targets()
    categories = {}
    total_files = 0
    total_size = 0
    scan_results.update({"scanning": True, "progress": 0, "current": "Starting…"})
    try:
        _scan_all(targets, categories)
        total_files = sum(c["count"] for c in categories.values())
        total_size = sum(c["size"] for c in categories.values())
        # Publish the results BEFORE clearing "scanning", so a poll that sees
        # the scan finished always reads the new numbers.
        scan_results["categories"] = categories
        scan_results["total_files"] = total_files
        scan_results["total_size"] = total_size
        scan_results["last_scan"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    finally:
        scan_results.update({"scanning": False, "progress": 100, "current": ""})

    log_activity(f"Scan complete! {total_files} files, {format_bytes(total_size)} cleanable", "SUCCESS")


def _scan_all(targets, categories):
    """Scan each target into ``categories``, updating live progress."""
    total_files = total_size = 0
    for i, (key, target) in enumerate(targets.items()):
        scan_results["current"] = f"Scanning: {target['label']}…"
        scan_results["progress"] = int(i / max(1, len(targets)) * 100)
        setting_key = target.get("setting", "")
        log_activity(f"Scanning: {target['label']}...", "INFO")

        count, size = scan_target(key, target)
        categories[key] = {
            "label": target["label"],
            "description": target["description"],
            "count": count,
            "size": size,
            "size_fmt": format_bytes(size),
            "safe_level": target.get("safe_level", "safe"),
            "enabled": settings.get(setting_key, False),
            "setting": setting_key,
        }
        total_files += count
        total_size += size

        if count > 0 or size > 0:
            log_activity(f"  {target['label']}: {count} files ({format_bytes(size)})")


def _clean_message(removed, freed, skipped):
    if removed:
        msg = f"Removed {format_bytes(freed)} across {removed:,} file(s)."
        if skipped:
            msg += f" {skipped:,} file(s) were skipped because a running program is using them."
        return msg
    if skipped:
        return (f"Nothing could be removed — {skipped:,} file(s) are in use by running "
                f"programs. Close them and clean again.")
    return "Nothing to clean — already tidy."


def scheduled_targets(targets):
    """What an UNATTENDED run may touch: regenerable temp/cache targets only.
    Never the Recycle Bin (those are the user's deleted files), never the
    caution targets (Windows.old, update payloads)."""
    return {k: v for k, v in targets.items()
            if v.get("safe_level", "safe") == "safe" and v.get("special") != "recycle_bin"}


def run_system_clean(scheduled=False):
    """Clean every enabled target. cleaning_status is the live progress and
    the final, honest result: counts and bytes are what was really deleted.

    ``scheduled=True`` (the opt-in daily auto-clean) restricts the run to
    scheduled_targets(): allowlisted regenerable caches, never user files."""
    cleaning_status.update({
        "is_running": True, "status": "running", "progress": 0,
        "items_cleaned": 0, "space_freed": 0, "skipped": 0, "results": [],
        "current_task": "Starting…", "message": "", "log_id": "",
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "completed_at": None,
        "restore_point": {"created": False, "message": (
            "Not used — this cleans only temporary and cache files in system "
            "locations, never files from your personal folders.")},
    })
    op = None
    try:
        targets = get_active_targets()
        if scheduled:
            targets = scheduled_targets(targets)
        enabled_targets = {k: v for k, v in targets.items()
                           if settings.get(v.get("setting", ""), False)}
        total_steps = len(enabled_targets)

        if total_steps == 0:
            log_activity("No cleaning targets enabled. Check your settings.", "WARN")
            cleaning_status.update({"status": "complete", "progress": 100,
                                    "message": "No categories are switched on — turn on at "
                                               "least one category, then clean."})
            return

        log_activity(f"Starting cleanup of {total_steps} categories...", "TASK")
        # Record-only: the clean below is unchanged whether or not logging works.
        # These are allowlisted temp/cache targets, deleted permanently (not
        # recycled) by cleaners.targets.permanent_delete; no restore point.
        op = activity_log.start("scheduled_clean" if scheduled else "system_clean")
        cleaning_status["log_id"] = (op or {}).get("id", "")

        for i, (key, target) in enumerate(enabled_targets.items()):
            cleaning_status["current_task"] = f"Cleaning: {target['label']}…"
            log_activity(f"Cleaning: {target['label']}...", "TASK")
            base_count = cleaning_status["items_cleaned"]
            base_bytes = cleaning_status["space_freed"]

            def live(c, b, _bc=base_count, _bb=base_bytes):
                cleaning_status["items_cleaned"] = _bc + c
                cleaning_status["space_freed"] = _bb + b

            stats = {}
            count, size = clean_target(key, target, stats=stats, on_progress=live)
            live(count, size)
            skipped = int(stats.get("skipped") or 0)
            cleaning_status["skipped"] += skipped
            cleaning_status["progress"] = int(((i + 1) / total_steps) * 100)
            permanent = target.get("special") != "recycle_bin"
            cleaning_status["results"].append({
                "key": key, "label": target["label"], "count": count, "bytes": size,
                "skipped": skipped, "destination": "permanent",
                "note": ("Temporary/cache files — permanently deleted; apps and Windows "
                         "recreate them as needed." if permanent else "Recycle Bin emptied."),
            })
            activity_log.add_section(
                op, target["label"], key=key, count=count, bytes_freed=size,
                permanent=True,
                skipped=([{"path": target["label"],
                           "reason": f"{skipped} file(s) in use or access denied"}]
                         if skipped else None),
                note=("Temporary/cache files — permanently deleted from an "
                      "allowlisted system location; per-file paths are not listed."
                      if permanent else "Recycle Bin emptied."))

            if count > 0 or size > 0:
                log_activity(f"  Removed {count} files ({format_bytes(size)})"
                             + (f", {skipped} in use" if skipped else ""), "SUCCESS")
            else:
                log_activity("  Nothing removed"
                             + (f" — {skipped} file(s) in use" if skipped else " — already clean"),
                             "INFO")

        message = _clean_message(cleaning_status["items_cleaned"],
                                 cleaning_status["space_freed"], cleaning_status["skipped"])
        log_activity(f"Cleanup complete! {message}", "SUCCESS")
        activity_log.finish(op, message=message)
        cleaning_status.update({"status": "complete", "message": message})
    except Exception as e:
        # Never leave the cleaner stuck "running" (the button would refuse forever).
        cleaning_status.update({"status": "failed", "message": f"Clean failed: {e}"})
        log_activity(f"Cleanup failed: {e}", "ERROR")
        if op:
            activity_log.finish(op, status="failed", message=str(e))
    finally:
        cleaning_status["is_running"] = False
        cleaning_status["current_task"] = "Complete"
        cleaning_status["completed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    run_system_scan()


def scheduled_auto_clean():
    log_activity("Scheduled auto-clean triggered", "TASK")
    if not (settings.get("auto_clean_enabled", False)
            and settings.get("auto_clean_opted_in", False)):
        log_activity("Auto-clean is off (opt-in), skipping", "INFO")
        return
    if cleaning_status.get("is_running"):
        log_activity("Auto-clean skipped — a clean is already running", "INFO")
        return
    run_system_scan()
    time.sleep(1)
    run_system_clean(scheduled=True)
    log_activity("Scheduled auto-clean completed", "SUCCESS")


def setup_scheduler():
    try:
        scheduler.remove_job("auto_clean")
    except Exception:
        pass
    try:
        scheduler.remove_job("registry_scan")
    except Exception:
        pass

    if settings.get("auto_clean_enabled", False) and settings.get("auto_clean_opted_in", False):
        clean_time = settings.get("auto_clean_time", "17:00")
        hour, minute = clean_time.split(":")
        scheduler.add_job(
            scheduled_auto_clean,
            CronTrigger(hour=int(hour), minute=int(minute)),
            id="auto_clean",
            replace_existing=True,
        )
        log_activity(f"Scheduled daily auto-clean at {clean_time}", "SUCCESS")

    from scanners.malware import apply_auto_update
    apply_auto_update(scheduler, bool(settings.get("clamav_auto_update", False)))

    scheduler.add_job(
        scan_registry,
        CronTrigger(day_of_week="sun", hour=3, minute=0),
        id="registry_scan",
        replace_existing=True,
    )
    log_activity("Scheduled weekly registry scan (Sunday 3:00 AM)", "SUCCESS")

