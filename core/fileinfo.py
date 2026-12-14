"""Publisher name and program path lookups (read-only)."""
import ctypes
import functools
import os
import re

from core.state import IS_WINDOWS


@functools.lru_cache(maxsize=4096)
def _version_string(path, _mtime, field):
    ver = ctypes.WinDLL("version")
    size = ver.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(path, 0, size, buf):
        return ""
    ptr, length = ctypes.c_void_p(), ctypes.c_uint()
    langs = []
    if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(length)):
        words = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ushort * (length.value // 2))).contents
        langs = [f"{words[i]:04x}{words[i + 1]:04x}" for i in range(0, len(words) - 1, 2)]
    for lang in langs + ["040904b0", "040904e4", "000004b0"]:
        if ver.VerQueryValueW(buf, f"\\StringFileInfo\\{lang}\\{field}", ctypes.byref(ptr), ctypes.byref(length)) \
                and length.value:
            text = ctypes.wstring_at(ptr, length.value).split("\0")[0].strip()
            if text:
                return text
    return ""


def version_field(path, field="CompanyName"):
    if not IS_WINDOWS or not path:
        return ""
    try:
        return _version_string(path, os.path.getmtime(path), field)
    except OSError:
        return ""


def company_of(path):
    """The publisher a program names in its own version details. This is what
    the file claims, not a verified signature: use it to leave things alone,
    never to trust them."""
    return version_field(path, "CompanyName")


def resolve_command(command):
    """Existing program path from a command line, or ''.

    Handles quotes, environment variables, the \\SystemRoot and \\??\\ forms
    services use, and unquoted paths containing spaces.
    """
    text = os.path.expandvars((command or "").strip())
    if not text:
        return ""
    text = re.sub(r"^\\\?\?\\", "", text)
    text = re.sub(r"^\\?SystemRoot\\", lambda _m: os.environ.get("SystemRoot", r"C:\Windows") + "\\", text, flags=re.I)
    if text.startswith('"'):
        candidates = [text[1:].split('"', 1)[0]]
    else:
        words = text.split(" ")
        candidates = [" ".join(words[:i]) for i in range(1, len(words) + 1)]
    for c in candidates:
        for path in (c, c + ".exe"):
            if os.path.isabs(path) and os.path.isfile(path):
                return os.path.normpath(path)
    first = candidates[0]
    if first and os.sep not in first:
        import shutil
        return shutil.which(first) or ""
    return ""
