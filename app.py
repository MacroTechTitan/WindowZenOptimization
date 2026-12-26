"""Entrypoint: build the Flask app, register the route blueprints, and run.

All routes live in routes/. Shared state and helpers live in core/, the
scanners in scanners/, and the cleaner in cleaners/.
"""
import os
import platform

from flask import Flask

from core.state import IS_WINDOWS, scheduler
from core.util import log_activity
from cleaners.runner import setup_scheduler

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "mtt-optimizer-secret-2026-macro-tech-titan")
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500 MB upload limit


log_activity("MTT Windows Infinite Optimizer initialized", "SUCCESS")
log_activity(f"Platform: {platform.system()} {platform.release()}")
log_activity(f"Python: {platform.python_version()}")
if IS_WINDOWS:
    log_activity("Windows detected — full cleanup capabilities active", "SUCCESS")
else:
    log_activity("Non-Windows platform — running in preview/demo mode", "INFO")
log_activity("All modules loaded successfully", "SUCCESS")
log_activity("Scheduler service started", "SUCCESS")
log_activity("Activity monitor active", "INFO")
log_activity("Ready for operations", "SUCCESS")


# ─── Blueprint registration ───────────────────────────────────
from routes.pages import bp as pages_bp
app.register_blueprint(pages_bp)

from routes.metrics import bp as metrics_bp
app.register_blueprint(metrics_bp)

from routes.apps import bp as apps_bp
app.register_blueprint(apps_bp)

from routes.clean import bp as clean_bp
app.register_blueprint(clean_bp)

from routes.registry import bp as registry_bp
app.register_blueprint(registry_bp)

from routes.security import bp as security_bp
app.register_blueprint(security_bp)

from routes.deep import bp as deep_bp
app.register_blueprint(deep_bp)

from routes.files import bp as files_bp
app.register_blueprint(files_bp)

from routes.registration import bp as registration_bp
app.register_blueprint(registration_bp)

from routes.admin import bp as admin_bp
app.register_blueprint(admin_bp)

from routes.deepclean import bp as deepclean_bp
app.register_blueprint(deepclean_bp)

from routes.largefiles import bp as largefiles_bp
app.register_blueprint(largefiles_bp)

from routes.duplicates import bp as duplicates_bp
app.register_blueprint(duplicates_bp)

from routes.ai_storage import bp as ai_storage_bp
app.register_blueprint(ai_storage_bp)

from routes.network import bp as network_bp
app.register_blueprint(network_bp)

from routes.scanroots import bp as scanroots_bp
app.register_blueprint(scanroots_bp)

from routes.zerolength import bp as zerolength_bp
app.register_blueprint(zerolength_bp)

from routes.activity_log import bp as activity_log_bp
app.register_blueprint(activity_log_bp)

from routes.promos import bp as promos_bp
app.register_blueprint(promos_bp)

from routes.reveal import bp as reveal_bp
app.register_blueprint(reveal_bp)

from routes.clutter import bp as clutter_bp
app.register_blueprint(clutter_bp)

from routes.posture import bp as posture_bp
app.register_blueprint(posture_bp)

from routes.license import bp as license_bp
app.register_blueprint(license_bp)

# ─── v1.3 AI Workstation ──────────────────────────────────────
from routes.gpu import bp as gpu_bp
app.register_blueprint(gpu_bp)

from routes.ai_manage import bp as ai_manage_bp
app.register_blueprint(ai_manage_bp)

from routes.compute import bp as compute_bp
app.register_blueprint(compute_bp)

from routes.workload import bp as workload_bp
app.register_blueprint(workload_bp)

from routes.readiness import bp as readiness_bp
app.register_blueprint(readiness_bp)

from routes.everything import bp as everything_bp
app.register_blueprint(everything_bp)

# ─── v1.5 ─────────────────────────────────────────────────────
from routes.updates import bp as updates_bp
app.register_blueprint(updates_bp)

from routes.malware import bp as malware_bp
app.register_blueprint(malware_bp)

from routes.nettools import bp as nettools_bp
app.register_blueprint(nettools_bp)

from routes.activity import bp as activity_bp
app.register_blueprint(activity_bp)

from routes.background import bp as background_bp
app.register_blueprint(background_bp)

from routes.drives import bp as drives_bp
app.register_blueprint(drives_bp)

from routes.leftovers import bp as leftovers_bp
app.register_blueprint(leftovers_bp)

from routes.utilities import bp as utilities_bp
app.register_blueprint(utilities_bp)

from routes.privacy import bp as privacy_bp
app.register_blueprint(privacy_bp)

from routes.maintenance import bp as maintenance_bp
app.register_blueprint(maintenance_bp)

# ─── v1.7 Files, Backup & Text Tools ──────────────────────────
from routes.pdfviewer import bp as pdfviewer_bp
app.register_blueprint(pdfviewer_bp)

from routes.backup import bp as backup_bp
app.register_blueprint(backup_bp)

from routes.filetools import bp as filetools_bp
app.register_blueprint(filetools_bp)

from routes.texttools import bp as texttools_bp
app.register_blueprint(texttools_bp)

from routes.sysprotect import bp as sysprotect_bp
app.register_blueprint(sysprotect_bp)


from core.email import RELEASES_URL


@app.context_processor
def inject_app_version():
    """Every template shows the version from version.json — one source of truth.
    Downloads always point at GitHub Releases (no email required)."""
    from core.util import get_local_version
    v = get_local_version()
    return {"app_version": v.get("version", ""), "app_build": v.get("build", ""),
            "releases_url": RELEASES_URL}


# Everything is loaded: from here on, keep the audit trail on disk.
from core import audit
audit.enable()


if __name__ == "__main__":
    scheduler.start()
    setup_scheduler()
    app.run(host="0.0.0.0", port=5000, debug=False)
