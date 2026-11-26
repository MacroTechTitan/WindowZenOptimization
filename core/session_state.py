"""Persisted prior state for the reversible AI Workstation toggles.

#12 (power plan) and #13 (quiet mode) store what they changed here BEFORE
changing it, so a restore is exact even after the app restarts. Same idea
as scanners/network.py's network_state.json for DNS/MTU. The file holds
plan GUIDs and process ids/names only — no user data.

``STATE_FILE`` is a module attribute so tests can point it into .scratch/.
"""
import json
import os
import threading

from core.state import BASE_DIR
from core.util import log_activity

STATE_FILE = os.path.join(BASE_DIR, "workstation_state.json")
_lock = threading.Lock()


def load():
    with _lock:
        try:
            if os.path.exists(STATE_FILE):
                with open(STATE_FILE, encoding="utf-8") as f:
                    data = json.load(f)
                    return data if isinstance(data, dict) else {}
        except (OSError, ValueError) as e:
            log_activity(f"Could not read workstation state: {e}", "WARN")
        return {}


def update(key, value):
    """Set (or with value=None, remove) one key and persist."""
    with _lock:
        data = {}
        try:
            if os.path.exists(STATE_FILE):
                with open(STATE_FILE, encoding="utf-8") as f:
                    data = json.load(f) or {}
        except (OSError, ValueError):
            data = {}
        if value is None:
            if key not in data:
                return data          # nothing to remove: never create/touch the file
            data.pop(key, None)
        else:
            data[key] = value
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            log_activity(f"Could not save workstation state: {e}", "WARN")
        return data


def get(key, default=None):
    return load().get(key, default)
