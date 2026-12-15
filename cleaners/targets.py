"""Cleanup target definitions and per-target scan/clean logic.

Deletion here is PERMANENT and deliberately so: these targets are system and
application caches (%TEMP%, Windows Update cache, thumbnail cache, browser
cache). Routing millions of regenerable cache files through the Recycle Bin
would not free the space, it would only relocate it.

Because it is permanent, it is also tightly scoped. ``permanent_delete``
below is the only deleter in this module and it refuses any path that is not
inside one of the roots declared by the target table itself
(``system_target_roots``). A caller that hands ``clean_target`` a fabricated
target pointing at an arbitrary user path gets a refusal, not a destroyed
file. User-selected files never come through here — those go to the Recycle
Bin via core.safety.send_to_recycle_bin.
"""
import os
import glob
import subprocess

from core.state import IS_WINDOWS, _WIN_NO_WINDOW, BASE_DIR
from core.util import log_activity


# ─── The app's own dev scratch folder ──────────────────────────
# WindowZen's test runs write regenerable artifacts to <app root>/.scratch,
# which .gitignore excludes. Only that one folder is ever matched — never a
# folder that merely happens to be named "scratch" somewhere else on disk.
APP_SCRATCH_DIR = ".scratch"


def _is_link(path):
    """Symlink OR junction. os.walk follows junctions on Windows (they are
    not symlinks to os.path.islink), so both must be checked explicitly."""
    try:
        return os.path.islink(path) or bool(getattr(os.path, "isjunction", lambda _p: False)(path))
    except (OSError, ValueError):
        return True     # cannot tell: treat as a link, i.e. do not enter it


def _within(path, root):
    """True when the resolved ``path`` is ``root`` or inside it."""
    try:
        path = os.path.normcase(os.path.realpath(path))
        root = os.path.normcase(os.path.realpath(root))
    except (OSError, ValueError):
        return False
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _git(root, *args):
    try:
        return subprocess.run(["git", "-C", root, *args], capture_output=True,
                              timeout=20, creationflags=_WIN_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None


def app_scratch_paths(root=None):
    """Clearable parts of the app's own ``.scratch`` folder; [] when unsure.

    Fails closed. Nothing is returned unless ALL of these hold:
      * ``<root>/.scratch`` is a real directory, not a link or junction,
        and resolves inside the app root;
      * the app root is a git working tree and git is available, so the
        next two checks can actually be made (an installed copy has neither
        a .git nor a .scratch, so it simply has no such target);
      * no file under it is tracked, and git confirms it is ignored. When
        some files are tracked, only top-level folders that hold none and
        that git confirms are ignored are returned, never .scratch itself,
        and loose top-level files are left alone.
    """
    root = os.path.abspath(root or BASE_DIR)
    scratch = os.path.join(root, APP_SCRATCH_DIR)
    if not os.path.isdir(scratch) or _is_link(scratch) or not _within(scratch, root):
        return []
    if not os.path.exists(os.path.join(root, ".git")):
        return []

    def ignored(rel):
        r = _git(root, "check-ignore", "-q", "--", rel)
        return r is not None and r.returncode == 0

    listed = _git(root, "ls-files", "-z", "--", APP_SCRATCH_DIR)
    if listed is None or listed.returncode != 0:
        return []
    tracked = [t for t in listed.stdout.decode("utf-8", "replace").split("\0") if t]
    if not tracked:
        return [scratch] if ignored(APP_SCRATCH_DIR + "/") else []
    blocked = {os.path.normcase(t.replace("\\", "/").split("/")[1])
               for t in tracked if t.count("/") >= 1}
    out = []
    try:
        names = sorted(os.listdir(scratch))
    except OSError:
        return []
    for name in names:
        p = os.path.join(scratch, name)
        if os.path.normcase(name) in blocked or _is_link(p) or not os.path.isdir(p):
            continue
        if ignored(f"{APP_SCRATCH_DIR}/{name}/"):
            out.append(p)
    return out


APP_SCRATCH_TARGET = {
    "label": "WindowZen Test Scratch",
    "description": "This app's own git-ignored .scratch test folder (source checkouts only) "
                   "— regenerable test output",
    "paths_fn": app_scratch_paths,
    "setting": "clean_app_scratch",
    "safe_level": "safe",
    "result_note": "WindowZen's own git-ignored test output — permanently deleted; "
                   "test runs recreate it as needed.",
    # Every file and folder must resolve inside this root before removal.
    "contain_in": lambda: BASE_DIR,
}


def walk_no_links(top):
    """os.walk(topdown=False) that never enters a symlink or junction.

    Links are left out of both dirnames and filenames, so a link inside a
    target can neither lead the walk outside it nor be removed itself."""
    try:
        entries = list(os.scandir(top))
    except OSError:
        return
    dirs, files = [], []
    for e in entries:
        if _is_link(e.path):
            continue
        try:
            if e.is_dir(follow_symlinks=False):
                dirs.append(e.name)
            elif e.is_file(follow_symlinks=False):
                files.append(e.name)
        except OSError:
            continue
    for d in dirs:
        yield from walk_no_links(os.path.join(top, d))
    yield top, dirs, files


def _tree_size(path):
    count = size = 0
    for dirpath, _dirs, files in walk_no_links(path):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(dirpath, f))
                count += 1
            except OSError:
                pass
    return count, size


CLEAN_TARGETS = {
    "system_temp": {
        "label": "System Temp Files",
        "description": "Windows system temporary files (C:\\Windows\\Temp)",
        "paths_fn": lambda: [os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "Temp")],
        "setting": "clean_temp_files",
        "safe_level": "safe",
    },
    "user_temp": {
        "label": "User Temp Files",
        "description": "%TEMP% and AppData\\Local\\Temp — short-term app leftovers",
        "paths_fn": lambda: [
            os.environ.get("TEMP", os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")),
        ],
        "setting": "clean_user_temp",
        "safe_level": "safe",
    },
    "browser_cache": {
        "label": "Browser Cache & Internet Files",
        "description": "Chrome, Edge, Firefox cache — copies of web content for speed",
        "paths_fn": lambda: [
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Google", "Chrome", "User Data", "Default", "Cache"),
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Google", "Chrome", "User Data", "Default", "Code Cache"),
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Google", "Chrome", "User Data", "Default", "Service Worker", "CacheStorage"),
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Microsoft", "Edge", "User Data", "Default", "Cache"),
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Microsoft", "Edge", "User Data", "Default", "Code Cache"),
        ] + glob.glob(os.path.join(os.path.expanduser("~"), "AppData", "Local", "Mozilla", "Firefox", "Profiles", "*", "cache2")) + [
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Microsoft", "Windows", "INetCache"),
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Microsoft", "Windows", "Temporary Internet Files"),
        ],
        "setting": "clean_browser_cache",
        "safe_level": "safe",
    },
    "recycle_bin": {
        "label": "Recycle Bin",
        "description": "Files already deleted by you — emptying frees disk space",
        "paths_fn": lambda: [],
        "setting": "clean_recycle_bin",
        "safe_level": "safe",
        "special": "recycle_bin",
    },
    "thumbnails": {
        "label": "Thumbnails",
        "description": "Image/video thumbnail cache — Windows rebuilds these automatically",
        "paths_fn": lambda: [
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Microsoft", "Windows", "Explorer"),
        ],
        "setting": "clean_thumbnails",
        "safe_level": "safe",
        "file_patterns": ["thumbcache_*.db", "iconcache_*.db"],
    },
    "downloaded_program_files": {
        "label": "Downloaded Program Files",
        "description": "Legacy ActiveX/Java web components — modern systems don't need them",
        "paths_fn": lambda: [os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "Downloaded Program Files")],
        "setting": "clean_downloaded_program_files",
        "safe_level": "safe",
    },
    "directx_shader_cache": {
        "label": "DirectX Shader Cache",
        "description": "Cached DirectX shaders — rebuilt automatically when needed",
        "paths_fn": lambda: [
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "D3DSCache"),
            os.path.join(os.path.expanduser("~"), "AppData", "LocalLow", "NVIDIA", "PerDriverVersion", "DXCache"),
        ],
        "setting": "clean_directx_shader_cache",
        "safe_level": "safe",
    },
    "error_reports": {
        "label": "Windows Error Reports",
        "description": "Crash dump files and error reporting data",
        "paths_fn": lambda: [
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Microsoft", "Windows", "WER"),
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "CrashDumps"),
            os.path.join(os.environ.get("ProgramData", "C:\\ProgramData"), "Microsoft", "Windows", "WER"),
        ],
        "setting": "clean_error_reports",
        "safe_level": "safe",
    },
    "delivery_optimization": {
        "label": "Delivery Optimization Files",
        "description": "Windows Update delivery cache files",
        "paths_fn": lambda: [
            os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "SoftwareDistribution", "DeliveryOptimization"),
        ],
        "setting": "clean_delivery_optimization",
        "safe_level": "safe",
    },
    "defender_temp": {
        "label": "Windows Defender Temp Files",
        "description": "Temporary scan files from Windows Defender",
        "paths_fn": lambda: [
            os.path.join(os.environ.get("ProgramData", "C:\\ProgramData"), "Microsoft", "Windows Defender", "Scans", "History"),
        ],
        "setting": "clean_defender_temp",
        "safe_level": "safe",
    },
    "old_logs": {
        "label": "System Log Files",
        "description": "Old Windows log files and event traces",
        "paths_fn": lambda: [
            os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "Logs"),
            os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "Panther"),
        ],
        "setting": "clean_old_logs",
        "safe_level": "safe",
    },
    "windows_update": {
        "label": "Windows Update Cleanup",
        "description": "Old update versions and logs — can reclaim GBs but you lose rollback ability",
        "paths_fn": lambda: [
            os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "SoftwareDistribution", "Download"),
        ],
        "setting": "clean_windows_update",
        "safe_level": "caution",
    },
    "windows_old": {
        "label": "Previous Windows Installation",
        "description": "Windows.old folder — huge space win but cannot downgrade after removal",
        "paths_fn": lambda: ["C:\\Windows.old"],
        "setting": "clean_windows_old",
        "safe_level": "caution",
    },
    "app_scratch": APP_SCRATCH_TARGET,
}

LINUX_CLEAN_TARGETS = {
    "system_temp": {
        "label": "System Temp Files",
        "description": "/tmp directory — system temporary files",
        "paths_fn": lambda: ["/tmp"],
        "setting": "clean_temp_files",
        "safe_level": "safe",
    },
    "user_temp": {
        "label": "User Cache Files",
        "description": "~/.cache — application cache data",
        "paths_fn": lambda: [os.path.expanduser("~/.cache")],
        "setting": "clean_user_temp",
        "safe_level": "safe",
    },
    "browser_cache": {
        "label": "Browser Cache",
        "description": "Chrome/Firefox browser cache files",
        "paths_fn": lambda: [
            os.path.expanduser("~/.cache/google-chrome"),
            os.path.expanduser("~/.cache/mozilla"),
            os.path.expanduser("~/.cache/chromium"),
        ],
        "setting": "clean_browser_cache",
        "safe_level": "safe",
    },
    "old_logs": {
        "label": "Old Log Files",
        "description": "/var/log — system logs",
        "paths_fn": lambda: ["/var/log"],
        "setting": "clean_old_logs",
        "safe_level": "safe",
    },
    "thumbnails": {
        "label": "Thumbnails",
        "description": "Cached image thumbnails",
        "paths_fn": lambda: [os.path.expanduser("~/.cache/thumbnails")],
        "setting": "clean_thumbnails",
        "safe_level": "safe",
    },
    "app_scratch": APP_SCRATCH_TARGET,
}


def get_active_targets():
    if IS_WINDOWS:
        return CLEAN_TARGETS
    return LINUX_CLEAN_TARGETS


# ─── Permanent-delete allowlist ────────────────────────────────
class PermanentDeleteRefused(ValueError):
    """Raised when something asks the permanent deleter for a path it does
    not own. Always a caller bug — never swallow it silently upstream."""


def system_target_roots():
    """Every root the declared clean targets are permitted to delete inside.

    Derived from the target table in THIS module, not from whatever target
    dict a caller happens to pass in — that is what makes it a real guard.
    """
    roots = []
    for key, target in get_active_targets().items():
        if target.get("special") == "recycle_bin":
            continue
        try:
            paths = target["paths_fn"]()
        except Exception:
            continue
        for p in paths:
            if not p:
                continue
            try:
                roots.append(os.path.normcase(os.path.abspath(p)))
            except (OSError, ValueError):
                pass
    return roots


def is_system_target_path(path, allowlist=None):
    """True when ``path`` is inside a declared clean-target root."""
    if allowlist is None:
        allowlist = system_target_roots()
    if not path:
        return False
    try:
        target = os.path.normcase(os.path.abspath(path))
    except (OSError, ValueError):
        return False
    # A bare drive root can never be a target, whatever the table says.
    drive, tail = os.path.splitdrive(target)
    if tail in ("", os.sep, "/"):
        return False
    for root in allowlist:
        if target == root or target.startswith(root + os.sep):
            return True
    return False


def permanent_delete(path, allowlist=None):
    """The ONLY permanent deleter in this module.

    Refuses anything outside the declared system-target allowlist. Returns
    (deleted, bytes_freed); ``deleted`` is False for anything that was not a
    regular file. Raises PermanentDeleteRefused for a disallowed path — that
    is a caller bug, not a per-file error, so it is not folded into the
    OSError path.
    """
    if not is_system_target_path(path, allowlist):
        raise PermanentDeleteRefused(
            f"Refusing to permanently delete {path!r} — it is not inside any "
            f"declared system clean-target root. User-selected files must go "
            f"through core.safety.send_to_recycle_bin instead.")
    if not os.path.isfile(path):
        return False, 0
    fsize = os.path.getsize(path)
    os.remove(path)
    return True, fsize


def scan_target(key, target):
    paths = target["paths_fn"]()
    total_count = 0
    total_size = 0

    if target.get("special") == "recycle_bin":
        if IS_WINDOWS:
            try:
                result = subprocess.run(
                    ["powershell", "-Command",
                     "(New-Object -ComObject Shell.Application).NameSpace(10).Items() | "
                     "Measure-Object -Property Size -Sum | Select-Object Count, Sum"],
                    capture_output=True, text=True, timeout=10,
                    creationflags=_WIN_NO_WINDOW
                )
                for line in result.stdout.splitlines():
                    parts = line.strip().split()
                    if len(parts) >= 2 and parts[0].isdigit():
                        total_count = int(parts[0])
                        total_size = int(parts[1])
            except Exception:
                total_count = 0
                total_size = 0
        return total_count, total_size

    file_patterns = target.get("file_patterns")

    for path in paths:
        if not os.path.exists(path):
            continue
        if file_patterns:
            for pattern in file_patterns:
                for match in glob.glob(os.path.join(path, "**", pattern), recursive=True):
                    try:
                        if os.path.isfile(match):
                            total_size += os.path.getsize(match)
                            total_count += 1
                    except (OSError, PermissionError):
                        pass
        else:
            count, size = _tree_size(path)
            total_count += count
            total_size += size

    return total_count, total_size


def clean_target(key, target, stats=None, on_progress=None):
    """Delete this target's files. Returns (count, bytes) ACTUALLY removed.

    ``stats`` (optional dict) receives "skipped" — files that could not be
    removed, almost always because a running program holds them open — so
    the result can say so instead of looking like a silent failure.
    ``on_progress(count, bytes)`` is called as files go, for the live bar.
    """
    paths = target["paths_fn"]()
    cleaned_count = 0
    cleaned_size = 0
    skipped = 0
    if stats is None:
        stats = {}
    stats.setdefault("skipped", 0)

    if target.get("special") == "recycle_bin":
        if IS_WINDOWS:
            before_count, before_size = scan_target(key, target)
            try:
                subprocess.run(
                    ["powershell", "-Command",
                     "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"],
                    capture_output=True, timeout=30,
                    creationflags=_WIN_NO_WINDOW
                )
            except Exception as e:
                log_activity(f"Could not empty Recycle Bin: {e}", "WARN")
            # Measured before and after — the bin's own report, not a guess.
            after_count, after_size = scan_target(key, target)
            cleaned_count = max(0, before_count - after_count)
            cleaned_size = max(0, before_size - after_size)
            stats["skipped"] = after_count
            log_activity(f"Recycle Bin: {cleaned_count} item(s) emptied", "SUCCESS")
        return cleaned_count, cleaned_size

    file_patterns = target.get("file_patterns")

    # Computed once per target — system_target_roots() globs, so resolving it
    # per file would be ruinous on a %TEMP% tree with a million entries.
    allowlist = system_target_roots()
    refused = 0
    contain_fn = target.get("contain_in")
    contain_root = contain_fn() if contain_fn else None

    for path in paths:
        if not os.path.exists(path):
            continue
        # Refuse the whole root up front if it is not one this module declares.
        if not is_system_target_path(path, allowlist):
            log_activity(f"Clean refused — '{key}' pointed at {path}, which is not a "
                         f"declared system clean-target root. Nothing deleted.", "ERROR")
            continue
        if contain_root and (_is_link(path) or not _within(path, contain_root)):
            log_activity(f"Clean refused — '{key}' root {path} is a link or resolves "
                         f"outside {contain_root}. Nothing deleted.", "ERROR")
            continue
        if file_patterns:
            for pattern in file_patterns:
                for match in glob.glob(os.path.join(path, "**", pattern), recursive=True):
                    try:
                        deleted, fsize = permanent_delete(match, allowlist)
                        if deleted:
                            cleaned_size += fsize
                            cleaned_count += 1
                    except PermanentDeleteRefused:
                        refused += 1
                    except (OSError, PermissionError):
                        skipped += 1
        else:
            # Never enters a symlink or junction: os.walk would follow a
            # junction out of the target and delete whatever it points at.
            for dirpath, dirnames, filenames in walk_no_links(path):
                for f in filenames:
                    fp = os.path.join(dirpath, f)
                    if contain_root and not _within(fp, contain_root):
                        refused += 1
                        continue
                    try:
                        deleted, fsize = permanent_delete(fp, allowlist)
                        if deleted:
                            cleaned_size += fsize
                            cleaned_count += 1
                            if on_progress and cleaned_count % 200 == 0:
                                on_progress(cleaned_count, cleaned_size)
                    except PermanentDeleteRefused:
                        refused += 1
                    except (OSError, PermissionError):
                        # In use by a running program, or access denied.
                        skipped += 1
                for d in dirnames:
                    dp = os.path.join(dirpath, d)
                    try:
                        if not is_system_target_path(dp, allowlist) or _is_link(dp) \
                                or (contain_root and not _within(dp, contain_root)):
                            refused += 1
                            continue
                        if os.path.isdir(dp) and not os.listdir(dp):
                            os.rmdir(dp)
                    except (OSError, PermissionError):
                        pass

    if refused:
        log_activity(f"Clean '{key}': {refused} entry(ies) refused — outside the "
                     f"declared system clean-target roots", "WARN")
    stats["skipped"] = skipped
    stats["refused"] = refused

    return cleaned_count, cleaned_size

