"""Installer intelligence shared by every finder — report only.

One implementation, used by the Large File Finder and the Downloads
installer finder (clutter finders):

* ``flag_old_installers``  — same product, several versions in one folder:
  keep the newest, flag the older ones.
* ``flag_installed``       — .exe/.msi in a Downloads folder whose product
  is already in the Uninstall registry: "Installed — safe to delete,
  re-downloadable."

Both are advisory labels. Nothing here deletes or auto-selects anything.
"""
import os
import re

from core.state import IS_WINDOWS

try:
    import winreg
except ImportError:      # non-Windows dev box
    winreg = None

INSTALLER_EXTS = {".exe", ".msi", ".msix", ".appx"}
# The installed-product cross-reference is limited to the two formats the
# spec names; .msix/.appx installs live in the AppX store, not Uninstall.
INSTALLED_CHECK_EXTS = {".exe", ".msi"}

_VERSION_RE = re.compile(r"[._-]?v?(\d+(?:[._]\d+){1,3})")
_NOISE_WORDS = (r"x64|x86|win64|win32|amd64|arm64|setup|installer|install|"
                r"full|offline|online|latest|final|release|bit|web|stable|"
                r"windows|win|portable|user|system")
_NOISE_RE = re.compile(rf"\b({_NOISE_WORDS})\b")
# "ChromeSetup", "ZoomInstallerFull": noise glued onto the product name.
_GLUED_SUFFIX_RE = re.compile(r"(setup|installer|install)$")

# Product keys this short or this generic would match half the registry.
_MIN_KEY_LEN = 3
_GENERIC_KEYS = {"microsoft", "update", "driver", "tool", "tools", "app", "client",
                 "player", "studio", "media", "viewer", "editor", "manager",
                 "runtime", "browser", "reader", "service", "helper", "launcher"}
# A bare product name ("chrome") may match a vendor-prefixed DisplayName
# ("Google Chrome") only when it is at least this long and not generic.
_MIN_SUFFIX_KEY_LEN = 5


def version_tuple(text):
    m = _VERSION_RE.search(text)
    if not m:
        return None
    parts = re.split(r"[._]", m.group(1))
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        return None


def product_key(name):
    """Strip version/arch/build noise so two builds of one product collide.

    Works on filenames and on registry DisplayNames alike, so the two can be
    compared directly.
    """
    stem = name.lower()
    ext = os.path.splitext(stem)[1]
    if ext in INSTALLER_EXTS or ext in (".zip", ".7z"):
        stem = os.path.splitext(stem)[0]
    stem = re.sub(r"\(.*?\)", " ", stem)            # "(64-bit)", "(x64)"
    stem = _VERSION_RE.sub(" ", stem)
    stem = re.sub(r"[^a-z]+", " ", stem)
    stem = _NOISE_RE.sub(" ", stem)
    words = []
    for w in stem.split():
        w = _GLUED_SUFFIX_RE.sub("", w) if len(w) > 7 else w
        if w and not _NOISE_RE.fullmatch(w):
            words.append(w)
    return " ".join(words)


def is_in_downloads(path):
    """True when any folder on the path is named Downloads."""
    parts = os.path.normcase(os.path.abspath(path)).split(os.sep)[:-1]
    return "downloads" in parts


# ─── Old (superseded) installers ───────────────────────────────
def flag_old_installers(files):
    """Mark installers that have a newer same-product file in the same folder.

    ``files`` are dicts with ``name`` and ``path``; flagged ones get
    ``old_installer=True`` and ``superseded_by="<newest version>"``.
    Returns the number flagged.
    """
    groups = {}
    for f in files:
        if os.path.splitext(f["name"])[1].lower() not in INSTALLER_EXTS:
            continue
        version = version_tuple(f["name"])
        if version is None:
            continue
        key = product_key(f["name"])
        if not key:
            continue
        groups.setdefault((key, os.path.dirname(f["path"]).lower()), []).append((version, f))

    flagged = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        newest = max(v for v, _ in members)
        for version, f in members:
            if version < newest:
                f["old_installer"] = True
                f["superseded_by"] = ".".join(str(n) for n in newest)
                flagged += 1
    return flagged


# ─── Installed-product cross-reference ─────────────────────────
_UNINSTALL_HIVES = (
    ("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKEY_CURRENT_USER", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
)


def installed_inventory():
    """[{name, publisher, location}] for every Uninstall entry with a name."""
    out = []
    if not IS_WINDOWS or winreg is None:
        return out

    def val(sub, name):
        try:
            return str(winreg.QueryValueEx(sub, name)[0] or "").strip()
        except OSError:
            return ""

    for hive_name, path in _UNINSTALL_HIVES:
        hive = getattr(winreg, hive_name)
        try:
            with winreg.OpenKey(hive, path) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        with winreg.OpenKey(key, winreg.EnumKey(key, i)) as sub:
                            dn = val(sub, "DisplayName")
                            if dn:
                                out.append({"name": dn,
                                            "publisher": val(sub, "Publisher"),
                                            "location": val(sub, "InstallLocation")})
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def installed_display_names():
    """Every DisplayName in the Uninstall hives (original casing)."""
    return [e["name"] for e in installed_inventory()]


def build_installed_index(display_names=None):
    """[(token tuple, display name)] for prefix matching."""
    if display_names is None:
        display_names = installed_display_names()
    index, seen = [], set()
    for dn in display_names:
        key = product_key(dn)
        if not key or key in seen:
            continue
        seen.add(key)
        index.append((tuple(key.split()), dn))
    return index


def match_installed(filename, index):
    """DisplayName of the installed product this installer belongs to, or ''.

    Conservative: one side's word list must be a prefix of the other's, and
    the shorter side must be specific enough (not "microsoft", not 2 chars).
    """
    key = product_key(filename)
    if len(key) < _MIN_KEY_LEN or key in _GENERIC_KEYS:
        return ""
    tokens = tuple(key.split())
    for prod_tokens, dn in index:
        shorter = tokens if len(tokens) <= len(prod_tokens) else prod_tokens
        joined = " ".join(shorter)
        if len(joined) < _MIN_KEY_LEN or joined in _GENERIC_KEYS:
            continue
        if prod_tokens[:len(tokens)] == tokens or tokens[:len(prod_tokens)] == prod_tokens:
            return dn
    # Second pass: the installer omits the vendor ("ChromeSetup.exe" for
    # "Google Chrome"). Only the full DisplayName tail may match.
    if len(key) >= _MIN_SUFFIX_KEY_LEN and not (set(tokens) & _GENERIC_KEYS):
        for prod_tokens, dn in index:
            if len(prod_tokens) > len(tokens) and prod_tokens[-len(tokens):] == tokens:
                return dn
    return ""


def flag_installed(files, index=None):
    """Label .exe/.msi files in a Downloads folder whose product is installed.

    Sets ``installed_product`` (DisplayName) and ``installed_note`` on each
    match. Returns the number flagged.
    """
    candidates = [f for f in files
                  if os.path.splitext(f["name"])[1].lower() in INSTALLED_CHECK_EXTS
                  and is_in_downloads(f["path"])]
    if not candidates:
        return 0
    if index is None:
        index = build_installed_index()
    flagged = 0
    for f in candidates:
        dn = match_installed(f["name"], index)
        if dn:
            f["installed_product"] = dn
            f["installed_note"] = "Installed — safe to delete, re-downloadable."
            flagged += 1
    return flagged
