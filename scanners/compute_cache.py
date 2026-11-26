"""Stale compute-cache report (#4). READ ONLY — cleaners/compute_cache.py
owns the separate, confirmed clean action.

Only caches that REGENERATE safely are listed as cleanable: GPU kernels the
driver or framework compiles on first use and caches to skip that step next
time. Clearing one costs a slower first run, nothing else. Model weights and
the HuggingFace hub are never targets here (that is #5).

The cleanable target table below is ALSO the permanent-delete allowlist
(``allowlist()``): the cleaner may only delete inside these roots.
"""
import os

from core.util import format_bytes


def _appdata():
    return os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")


def _localappdata():
    return os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")


def _home():
    return os.path.expanduser("~")


# key -> label, why it is safe, and the candidate roots (functions, so tests
# and per-user environments resolve at call time).
TARGETS = {
    "cuda_compute_cache": {
        "label": "NVIDIA CUDA compute cache",
        "what": "Kernels the NVIDIA driver JIT-compiled from PTX. Rebuilt on next use "
                "(the first run after clearing is slower).",
        "paths": lambda: [os.path.join(_appdata(), "NVIDIA", "ComputeCache"),
                          os.path.join(_home(), ".nv", "ComputeCache")],
    },
    "torch_extensions": {
        "label": "PyTorch extensions build cache",
        "what": "C++/CUDA extensions torch built with torch.utils.cpp_extension. "
                "Rebuilt the next time the extension is loaded.",
        "paths": lambda: [os.path.join(_home(), ".cache", "torch_extensions"),
                          os.path.join(_localappdata(), "torch_extensions")],
    },
    "triton_cache": {
        "label": "Triton kernel cache",
        "what": "GPU kernels compiled by Triton (used by torch.compile). Recompiled on next use.",
        "paths": lambda: [os.path.join(_home(), ".triton", "cache")],
    },
}

# Shown for completeness; NOT cleanable here, with the reason.
REFERENCE_ROWS = [
    {"key": "directml", "label": "DirectML / DirectX shader cache",
     "note": "DirectML compiles through the DirectX shader cache. Clear it from "
             "Deep Clean → DirectX Shader Cache, which already handles it safely."},
    {"key": "tensorrt", "label": "TensorRT engine / timing caches",
     "note": "TensorRT (and ONNX Runtime's TensorRT provider) writes these wherever the "
             "app was configured to put them — there is no standard location, so they "
             "are not auto-detected or cleaned."},
    {"key": "onnxruntime", "label": "ONNX Runtime",
     "note": "ONNX Runtime keeps no persistent cache by default."},
]


def _size(path):
    total = files = 0
    for dirpath, _, filenames in os.walk(path):
        for f in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
                files += 1
            except (OSError, PermissionError):
                pass
    return total, files


def target_roots(key):
    t = TARGETS.get(key)
    if not t:
        return []
    out, seen = [], set()
    for p in t["paths"]():
        n = os.path.normcase(os.path.abspath(p))
        if n not in seen:
            seen.add(n)
            out.append(os.path.abspath(p))
    return out


def allowlist():
    """Every root the compute-cache cleaner may permanently delete inside."""
    roots = []
    for key in TARGETS:
        roots.extend(os.path.normcase(os.path.abspath(p)) for p in target_roots(key))
    return roots


def scan():
    rows = []
    for key, t in TARGETS.items():
        present = []
        total = files = 0
        for root in target_roots(key):
            if os.path.isdir(root):
                b, n = _size(root)
                present.append({"path": root, "bytes": b, "bytes_fmt": format_bytes(b), "files": n})
                total += b
                files += n
        rows.append({"key": key, "label": t["label"], "what": t["what"],
                     "present": bool(present), "locations": present,
                     "bytes": total, "bytes_fmt": format_bytes(total), "files": files,
                     "cleanable": bool(present) and files > 0})
    total = sum(r["bytes"] for r in rows)
    return {"targets": rows, "reference": REFERENCE_ROWS, "total_bytes": total,
            "total_fmt": format_bytes(total),
            "note": "These caches regenerate on their own. Clearing one frees the space; the "
                    "next run that needs it rebuilds it and starts a little slower."}
