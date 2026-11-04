"""Entitlements — the single source of truth for "is this user Pro?".

Everything that varies by tier asks this module; nothing else decides.
See docs/LICENSING.md for the key scheme and how to issue keys.

How a feature marks itself Pro
------------------------------
1. Add it to FEATURES below (or call register_feature() from its module):
       "bulk_secure_delete": {"tier": PRO, "label": "Bulk secure delete"},
2. Gate it:
   * Flask route:  @requires("bulk_secure_delete") under @bp.route(...)
                   -> 403 JSON {"status": "pro_required", ...} for free users.
   * Python code:  if has_feature("bulk_secure_delete"): ...
   * Front end:    App.hasFeature('bulk_secure_delete') — reads
                   GET /api/entitlements, which lists every feature's state.
Unknown feature ids are treated as NOT available, so a typo fails closed.

Offline by design: no server call. With no key, or any key that fails the
format/signature/expiry checks, is_pro() is False.
"""
import base64
import binascii
import functools
import json
import threading
import time

from core import ed25519
from core.config import settings, save_settings

FREE, PRO = "free", "pro"

# Ed25519 public key (hex) of the license issuer. Only the PUBLIC key lives
# here; the private key is kept off this repo (see docs/LICENSING.md). Empty
# means no issuer is configured yet, so every key is rejected.
ISSUER_PUBLIC_KEY_HEX = ""

KEY_PREFIX = "WZP1"
SETTINGS_KEY = "license_key"

# ─── The seam: every gated feature is listed here ──────────────
FEATURES = {
    # The first-party promo banner is hidden for Pro (docs/BANNER_SPEC.md).
    "no_promo_banner": {"tier": PRO, "label": "No promo banner"},
}


def register_feature(feature_id, tier=PRO, label=""):
    """For modules that prefer to declare their own gate at import time."""
    if tier not in (FREE, PRO):
        raise ValueError(f"unknown tier {tier!r}")
    FEATURES[feature_id] = {"tier": tier, "label": label or feature_id}


# ─── Key parsing / validation ──────────────────────────────────
def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64e(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def validate_key(key, public_key_hex=None, now=None):
    """Return (ok, reason, claims). Never raises; never contacts a server."""
    pub_hex = ISSUER_PUBLIC_KEY_HEX if public_key_hex is None else public_key_hex
    key = (key or "").strip()
    if not key:
        return False, "no license key", None
    parts = key.split(".")
    if len(parts) != 3 or parts[0] != KEY_PREFIX:
        return False, "not a license key (expected WZP1.<data>.<signature>)", None
    try:
        payload = _b64d(parts[1])
        sig = _b64d(parts[2])
        claims = json.loads(payload)
    except (binascii.Error, ValueError):
        return False, "license key is damaged", None
    if not isinstance(claims, dict) or claims.get("v") != 1:
        return False, "unsupported license version", None
    if not pub_hex:
        return False, "license checking is not configured in this build", None
    try:
        pub = bytes.fromhex(pub_hex)
    except ValueError:
        return False, "license checking is misconfigured", None
    if not ed25519.verify(pub, (parts[0] + "." + parts[1]).encode("ascii"), sig):
        return False, "license key signature is not valid", None
    exp = claims.get("exp")
    if exp is not None:
        if not isinstance(exp, (int, float)) or (now or time.time()) > exp:
            return False, "license has expired", claims
    if claims.get("tier") != PRO:
        return False, "license is not a Pro license", claims
    return True, "valid", claims


def make_key(claims, secret_key):
    """Issue a key. Used by tools/license_tool.py and tests — never by the app."""
    payload = _b64e(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    signed = f"{KEY_PREFIX}.{payload}"
    return f"{signed}.{_b64e(ed25519.sign(secret_key, signed.encode('ascii')))}"


# ─── Cached status ─────────────────────────────────────────────
_lock = threading.Lock()
_cache = {"key": None, "pub": None, "result": None, "checked": 0.0}
_RECHECK_SECONDS = 3600      # so an expiry is noticed in a long-running session


def _status():
    key = settings.get(SETTINGS_KEY) or ""
    with _lock:
        fresh = time.time() - _cache["checked"] < _RECHECK_SECONDS
        if _cache["key"] == key and _cache["pub"] == ISSUER_PUBLIC_KEY_HEX and fresh:
            return _cache["result"]
        result = validate_key(key)
        _cache.update(key=key, pub=ISSUER_PUBLIC_KEY_HEX, result=result, checked=time.time())
        return result


def is_pro():
    return _status()[0]


def has_feature(feature_id):
    f = FEATURES.get(feature_id)
    if f is None:
        return False
    return f["tier"] == FREE or is_pro()


def requires(feature_id):
    """Flask route decorator: 403 for users without the feature."""
    def deco(view):
        @functools.wraps(view)
        def wrapper(*a, **kw):
            if not has_feature(feature_id):
                from flask import jsonify
                label = FEATURES.get(feature_id, {}).get("label", feature_id)
                return jsonify({"status": "pro_required", "feature": feature_id,
                                "message": f"{label} is a Pro feature."}), 403
            return view(*a, **kw)
        return wrapper
    return deco


def license_info():
    """Status for the UI. Never includes the key itself."""
    ok, reason, claims = _status()
    has_key = bool(settings.get(SETTINGS_KEY))
    info = {"is_pro": ok, "tier": PRO if ok else FREE, "has_key": has_key,
            "license_status": reason if has_key else "no license key"}
    if claims:
        info["licensee"] = claims.get("sub", "")
        info["license_id"] = claims.get("lid", "")
        exp = claims.get("exp")
        info["expires"] = time.strftime("%Y-%m-%d", time.localtime(exp)) if exp else "never"
    return info


def entitlements():
    return {**license_info(),
            "features": {fid: {"label": f["label"], "tier": f["tier"],
                               "enabled": has_feature(fid)}
                         for fid, f in FEATURES.items()}}


def set_license_key(key):
    """Store a key only if it validates. Returns (ok, reason)."""
    ok, reason, _ = validate_key(key)
    if ok:
        settings[SETTINGS_KEY] = key.strip()
        save_settings()
    return ok, reason


def clear_license_key():
    settings.pop(SETTINGS_KEY, None)
    save_settings()
