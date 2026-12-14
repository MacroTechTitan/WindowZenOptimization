"""Where v1.5 features keep files that must outlive an app update.

``BASE_DIR`` sits inside the install folder, which the installer replaces, so
notes, the audit trail, quarantine and saved prior states live here instead:

  data_dir()          %LOCALAPPDATA%\\MTT WindowZen   (this user's own data)
  secure_dir(name)    %ProgramData%\\MTT WindowZen\\<name>, writable only by
                      Administrators when the app runs elevated.

``secure_dir`` exists because the installed app runs as Administrator. Anything
it downloads and then EXECUTES (an update installer, the ClamAV engine) must
not sit in a folder an ordinary program could write to, or that program could
swap the file and be run elevated.

Tests set WINDOWZEN_DATA_DIR so nothing is written to the real user's folder.
"""
import json
import os
import subprocess
import threading

from core.state import IS_WINDOWS, _WIN_NO_WINDOW

APP_FOLDER = "MTT WindowZen"
_lock = threading.RLock()


def is_elevated():
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def data_dir(*parts):
    """Per-user data folder (created on demand), optionally a subfolder."""
    root = os.environ.get("WINDOWZEN_DATA_DIR")
    if not root:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
        root = os.path.join(base, APP_FOLDER)
    path = os.path.join(root, *parts)
    os.makedirs(path, exist_ok=True)
    return path


def _is_reparse(path):
    try:
        return bool(os.lstat(path).st_file_attributes & 0x400)
    except (OSError, AttributeError):
        return False


def _lock_down(path, private=False):
    """Administrators own it; SYSTEM and Administrators write; Users read
    (or, with ``private``, see nothing: quarantined files are personal)."""
    grants = ["*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"]
    if not private:
        grants.append("*S-1-5-32-545:(OI)(CI)RX")
    for args in (["icacls", path, "/setowner", "*S-1-5-32-544", "/T", "/C", "/Q"],
                 ["icacls", path, "/inheritance:r", "/grant:r", *grants, "/Q"]):
        r = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=60,
                           creationflags=_WIN_NO_WINDOW)
        if r.returncode != 0:
            raise OSError(f"Could not protect {path}: {(r.stdout or r.stderr).strip()[:200]}")


def secure_dir(name, private=False):
    """Folder for downloads the app will run. See the module docstring."""
    if os.environ.get("WINDOWZEN_DATA_DIR") or not is_elevated():
        return data_dir(name)
    root = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), APP_FOLDER)
    for path in (root, os.path.join(root, name)):
        if _is_reparse(path):
            os.rmdir(path)              # a planted link: removes the link only
        os.makedirs(path, exist_ok=True)
        _lock_down(path, private and path != root)
    return os.path.join(root, name)


# ─── Small persisted state (prior values for exact restore) ────
def _state_path():
    return os.path.join(data_dir(), "state.json")


def _read():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def state_get(key, default=None):
    with _lock:
        return _read().get(key, default)


def state_set(key, value):
    """Persist one key (None removes it). Raises OSError if it cannot be
    written: a caller saving prior state must not go on to change anything."""
    with _lock:
        data = _read()
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
        path = _state_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
