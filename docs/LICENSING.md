# Licensing / Pro entitlements

Status: entitlement layer only. No payment flow, no server check, no Pro
feature runtime yet. Code: `core/entitlements.py` (source of truth),
`core/ed25519.py`, `routes/license.py`, `tools/license_tool.py`.

## Key scheme (signed, offline)

```
WZP1.<payload>.<signature>
```

- `payload`: base64url (no padding) of compact JSON, e.g.
  `{"v":1,"tier":"pro","sub":"Jane Doe","lid":"a1b2c3","iat":1793750400,"exp":1825286400}`
  - `v` scheme version (must be 1), `tier` must be `"pro"`, `sub` licensee,
    `lid` license id, `iat` issued-at, `exp` optional expiry (Unix seconds;
    omit for perpetual).
- `signature`: base64url Ed25519 signature over the ASCII bytes
  `"WZP1." + payload`.
- The app holds only the issuer **public** key
  (`ISSUER_PUBLIC_KEY_HEX` in `core/entitlements.py`). Keys can't be forged
  from the shipped binary. Ed25519 is pure Python (RFC 8032 reference,
  checked against its test vectors), so there is no new dependency to bundle.

`is_pro()` is True only if: a key is stored in settings (`license_key`), it
parses, the version is 1, the signature verifies against the public key,
it has not expired, and `tier` is `"pro"`. Anything else, including no key,
is free tier. The result is cached per key and rechecked hourly so expiry
is noticed in a long session.

## Not configured yet

`ISSUER_PUBLIC_KEY_HEX` is empty in this commit, so every key is rejected
("license checking is not configured in this build"). To turn it on:

```
python tools/license_tool.py genkey D:\secure\wz_issuer.key   # path OUTSIDE the repo
# paste the printed ISSUER_PUBLIC_KEY_HEX into core/entitlements.py
python tools/license_tool.py issue D:\secure\wz_issuer.key "Jane Doe" --days 365
python tools/license_tool.py check WZP1....
```

The private key must never be committed (the tool refuses to write it
inside the repo). Rotating it invalidates every issued key.

## Marking a feature Pro

1. Register it in `FEATURES` in `core/entitlements.py` (or call
   `register_feature("id", PRO, "Label")` from the feature's module).
2. Gate it:
   - Route: `@requires("id")` under `@bp.route(...)` returns 403
     `{"status": "pro_required"}` for free users.
   - Python: `has_feature("id")`.
   - Front end: `App.hasFeature('id')` (from `GET /api/entitlements`).
3. Unknown ids are treated as not available.

Server-side gating is the real control; the front-end check only hides UI.

## Endpoints

- `GET /api/entitlements`: tier, licensee, expiry, `license_status`, and every
  feature's enabled state. Never returns the key.
- `POST /api/license {"key": ...}`: stores the key only if it validates.
- `DELETE /api/license`: removes the stored key.

## Current gates

| Feature id        | Tier | Effect                                      |
|-------------------|------|---------------------------------------------|
| `no_promo_banner` | pro  | Ad-free: promo banner rotation, sidebar ad card and dashboard sponsored card hidden; plain brand line stays (`App.isPro()` gate; tests: `scripts/test-pro-gates.sh`, `scripts/verify-ads-browser.sh`) |

## Later (Structure A)

Pro feature code can move to a private package that calls
`register_feature()` at import; the gate and the seam stay here.
