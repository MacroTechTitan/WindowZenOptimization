"""Registry scanning is not part of WindowZen.

Earlier versions showed a "Registry Optimizer" whose counts and entries were
generated at random, and whose "fix" only marked those invented entries as
fixed. Nothing here reads, scores or writes the registry any more: both calls
return an honest "not available" state with no findings, and change nothing.
Startup entries in the registry are handled, for real, by the Startup Manager.
"""
from core.state import registry_data, scan_results

NOT_AVAILABLE = ("Registry scanning is not part of WindowZen. Nothing was scanned "
                 "or changed. Startup entries are in the Startup Manager.")


def _not_available():
    registry_data.update({
        "status": "not_available",
        "message": NOT_AVAILABLE,
        "orphaned_keys": 0,
        "invalid_paths": 0,
        "startup_items": 0,
        "issues_found": 0,
        "last_scan": None,
        "entries": [],
    })
    scan_results["registry_issues"] = 0
    return dict(registry_data)


def scan_registry():
    """Returns the not-available state. Never produces findings."""
    return _not_available()


def fix_registry():
    """Changes nothing and claims nothing: always 0 fixed."""
    _not_available()
    return 0
