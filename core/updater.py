"""In-app updates: find, download, VERIFY, and hand over to the installer.

Trust model. GitHub tells us which version exists; it does not tell us the
file is ours. The only thing that does is the Authenticode signature, so an
installer is offered to the user only when ALL of these hold:

  * Windows itself says the signature is Valid (chain, hash, revocation), via
    Get-AuthenticodeSignature, the same WinVerifyTrust check signtool uses.
    signtool ships with the Windows SDK and is absent on users' PCs.
  * the signer is Macro Tech Titan Inc. (full subject, not a substring);
  * the version stamped inside the signed file is the version we asked for, so
    an old, genuinely signed installer cannot be replayed as an update.

The file is held open without write/delete sharing from verification until the
installer has started, so it cannot be swapped in between. Nothing is ever
installed silently: the user confirms and the normal installer window opens.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from core.appdata import secure_dir, state_get, state_set
from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import format_bytes, get_local_version, log_activity

RELEASES_API = "https://api.github.com/repos/MacroTechTitan/WindowZenOptimization/releases/latest"
ASSET_PREFIX = "https://github.com/MacroTechTitan/WindowZenOptimization/releases/download/"
ASSET_NAME = "MTT_InfiniteOptimizer_Setup_v{version}.exe"
_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "WindowZenOptimizer"}

# The publisher's certificate identity. The thumbprint changes when the
# certificate is renewed, so it identifies the known certificate in the
# report; the publisher identity below is what is enforced.
SIGNER = {"CN": "Macro Tech Titan Inc.", "O": "Macro Tech Titan Inc.",
          "L": "Knoxville", "S": "Tennessee", "C": "US"}
KNOWN_THUMBPRINTS = {"8F276D8E881EDF3F73B278EAFE7E9F22362E3754"}

MAX_INSTALLER_BYTES = 600 * 1024 * 1024
REMIND_DAYS = 3

_lock = threading.Lock()
_job = {"status": "idle", "progress": 0, "message": ""}
_held = None            # open handle keeping the verified file unchangeable


class UpdateError(Exception):
    pass


def ver_tuple(v):
    parts = []
    for x in str(v).strip().lstrip("vV").split("."):
        m = re.match(r"\d+", x)
        parts.append(int(m.group()) if m else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


# ─── Check ─────────────────────────────────────────────────────
def _fetch_release():
    req = urllib.request.Request(RELEASES_API, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _asset(release, version):
    """The one asset we are willing to download, or None."""
    want = ASSET_NAME.format(version=version)
    for a in release.get("assets") or []:
        url = str(a.get("browser_download_url", ""))
        if a.get("name") == want and url.startswith(ASSET_PREFIX) and url.endswith("/" + want):
            digest = str(a.get("digest") or "")
            return {"name": want, "url": url, "size": int(a.get("size") or 0),
                    "sha256": digest[7:].lower() if digest.startswith("sha256:") else ""}
    return None


def check():
    """One of three honest states: up_to_date | update_available | check_failed."""
    current = str(get_local_version().get("version", "0.0.0"))
    out = {"state": "up_to_date", "update_available": False, "latest": current,
           "current": current, "url": "", "notes": "", "asset": None, "remind_later": False}
    try:
        release = _fetch_release()
    except Exception as e:
        log_activity(f"Update check failed: {e}", "WARN")
        out.update(state="check_failed",
                   error="Could not reach the update server. Check your internet connection and try again.")
        return out
    tag = str(release.get("tag_name", "")).strip().lstrip("vV")
    if not re.fullmatch(r"\d+(\.\d+){1,3}", tag):
        out.update(state="check_failed", error="The update server answered without a usable version number.")
        return out
    out.update(latest=tag, url=str(release.get("html_url", "")))
    if ver_tuple(tag) > ver_tuple(current):
        asset = _asset(release, tag)
        out.update(state="update_available", update_available=True,
                   notes=str(release.get("body") or "")[:8000],
                   published=str(release.get("published_at") or "")[:10], asset=asset,
                   size_fmt=format_bytes(asset["size"]) if asset else "")
        remind = state_get("update_remind") or {}
        out["remind_later"] = (remind.get("version") == tag
                               and remind.get("until", "") > datetime.now().isoformat())
    return out


def remind_later(version):
    until = (datetime.now() + timedelta(days=REMIND_DAYS)).isoformat(timespec="seconds")
    state_set("update_remind", {"version": str(version)[:20], "until": until})
    return until


# ─── Verify ────────────────────────────────────────────────────
_SIG_PS = (
    "$ErrorActionPreference='Stop';"
    "Import-Module \"$PSHOME\\Modules\\Microsoft.PowerShell.Security\";"
    "$s=Get-AuthenticodeSignature -LiteralPath $env:WZ_VERIFY_PATH;"
    "$v=(Get-Item -LiteralPath $env:WZ_VERIFY_PATH).VersionInfo;"
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "@{status=\"$($s.Status)\";subject=\"$($s.SignerCertificate.Subject)\";"
    "thumbprint=\"$($s.SignerCertificate.Thumbprint)\";version=\"$($v.ProductVersion)\"}"
    "|ConvertTo-Json -Compress")


def read_signature(path):
    """{status, subject, thumbprint, version} as reported by Windows."""
    if not IS_WINDOWS:
        raise UpdateError("Signatures can only be verified on Windows.")
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    env["WZ_VERIFY_PATH"] = path
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                      "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", _SIG_PS],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120, env=env, creationflags=_WIN_NO_WINDOW)
        data = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        raise UpdateError(f"Windows could not check the installer's signature ({type(e).__name__}).")
    return {k: str(data.get(k) or "").strip() for k in ("status", "subject", "thumbprint", "version")}


def parse_subject(subject):
    """X.500 subject -> dict, or {} if it is ambiguous (a repeated field)."""
    out = {}
    for m in re.finditer(r'\s*([A-Za-z0-9.]+)=("(?:[^"]|"")*"|[^,]*)(?:,|$)', subject or ""):
        key, val = m.group(1).upper(), m.group(2).strip()
        if val.startswith('"') and val.endswith('"') and len(val) > 1:
            val = val[1:-1].replace('""', '"')
        if key in out:
            return {}
        out[key] = val
    return out


def verify_installer(path, version):
    """Raises UpdateError unless the file is ours and is ``version``."""
    sig = read_signature(path)
    if sig["status"] != "Valid":
        raise UpdateError(f"Refused: the installer does not carry a valid signature (Windows says: "
                          f"{sig['status'] or 'unknown'}). It was deleted and will not be run.")
    who = parse_subject(sig["subject"])
    if any(who.get(k) != v for k, v in SIGNER.items()):
        raise UpdateError(f"Refused: the installer is signed by "
                          f"{who.get('CN') or 'an unknown publisher'}, not Macro Tech Titan Inc. "
                          f"It was deleted and will not be run.")
    if not sig["version"] or ver_tuple(sig["version"])[:3] != ver_tuple(version)[:3]:
        raise UpdateError(f"Refused: the downloaded installer is version {sig['version'] or 'unknown'}, "
                          f"not the expected {version}. It was deleted and will not be run.")
    return {"signer": who["CN"], "thumbprint": sig["thumbprint"], "version": sig["version"],
            "known_certificate": sig["thumbprint"].upper() in KNOWN_THUMBPRINTS}


def _hold(path):
    """Open for reading while denying every write, rename and delete."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    h = k32.CreateFileW(path, 0x80000000, 0x1, None, 3, 0, None)   # GENERIC_READ, FILE_SHARE_READ
    if h in (None, wintypes.HANDLE(-1).value):
        raise UpdateError("The downloaded installer could not be locked for verification.")
    return h


def _release():
    global _held
    if _held is not None:
        import ctypes
        from ctypes import wintypes
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(_held))
        _held = None


# ─── Download ──────────────────────────────────────────────────
def _open_url(url):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": _HEADERS["User-Agent"]}), timeout=30)


def _download(asset, dest):
    digest = hashlib.sha256()
    done = 0
    with _open_url(asset["url"]) as resp, open(dest, "wb") as f:
        if urllib.parse.urlsplit(resp.geturl()).scheme != "https":
            raise UpdateError("Refused: the download was redirected to an insecure address.")
        total = asset["size"] or int(resp.headers.get("Content-Length") or 0)
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            done += len(chunk)
            if done > MAX_INSTALLER_BYTES:
                raise UpdateError("Refused: the download is far larger than an installer should be.")
            f.write(chunk)
            digest.update(chunk)
            _job.update(progress=min(99, int(done * 100 / total)) if total else 0,
                        message=f"Downloading {format_bytes(done)}" + (f" of {format_bytes(total)}" if total else ""))
    if asset["size"] and done != asset["size"]:
        raise UpdateError("The download was cut short. Please try again.")
    if asset["sha256"] and digest.hexdigest() != asset["sha256"]:
        raise UpdateError("Refused: the download does not match the published checksum. It was deleted.")


def status():
    return {k: v for k, v in _job.items() if k != "path"}


def _clear_downloads():
    _release()
    root = secure_dir("updates")
    for name in os.listdir(root):
        shutil.rmtree(os.path.join(root, name), ignore_errors=True)
    return root


def _run_download(version, asset):
    global _held
    folder = None
    try:
        # A fresh folder per download: an installer loads DLLs from its own
        # folder, so nothing else may be sitting next to it.
        folder = tempfile.mkdtemp(prefix="update-", dir=_clear_downloads())
        path = os.path.join(folder, asset["name"])
        _download(asset, path)
        _job.update(status="verifying", progress=100, message="Checking the publisher's signature…")
        _held = _hold(path)
        info = verify_installer(path, version)
        _job.update(status="ready", path=path, signature=info,
                    message=f"Verified: signed by {info['signer']}, version {info['version']}.")
        log_activity(f"Update v{version} downloaded; signature verified ({info['signer']})", "SUCCESS")
    except Exception as e:
        _release()
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
        msg = str(e) if isinstance(e, UpdateError) else f"The update could not be downloaded: {e}"
        _job.update(status="failed", message=msg)
        log_activity(f"Update v{version}: {msg}", "ERROR")


def start_download():
    """Begin downloading the latest release in the background."""
    info = check()
    if info["state"] != "update_available":
        raise UpdateError(info.get("error") or "You already have the latest version.")
    if not info["asset"]:
        raise UpdateError("This release has no installer attached yet. Use the release page instead.")
    with _lock:
        if _job["status"] in ("downloading", "verifying"):
            return status()
        _job.clear()
        _job.update(status="downloading", progress=0, version=info["latest"], message="Starting download…")
    threading.Thread(target=_run_download, args=(info["latest"], info["asset"]), daemon=True).start()
    return status()


# ─── Launch ────────────────────────────────────────────────────
def _start_installer(path):
    os.startfile(path)


def launch():
    """Re-verify, then open the installer. The caller has the user's consent."""
    with _lock:
        path = _job.get("path")
        if _job["status"] != "ready" or not path or _held is None:
            raise UpdateError("There is no verified installer to run. Download the update first.")
        try:
            verify_installer(path, _job["version"])
        except UpdateError as e:
            _job.update(status="failed", message=str(e), path=None)
            _release()
            raise
        _start_installer(path)
        _job.update(status="launched", message="The installer is open. Follow its steps to finish updating.")
    log_activity(f"Update installer v{_job['version']} opened by the user", "SUCCESS")
    return status()


def close_app_soon(delay=3.0):
    """Close the desktop window so the installer can replace the app's files.
    Destroying the window ends main() normally, so exit handlers still run."""
    import sys
    webview = sys.modules.get("webview")
    if not webview or not getattr(webview, "windows", None):
        return False
    threading.Timer(delay, lambda: [w.destroy() for w in list(webview.windows)]).start()
    return True
