# TitanShield → WindowZen Public Threat-Intel Feed Contract (v1)

This is the agreed interface between TitanShield (producer) and WindowZen
Optimizer (consumer, v1.6 feature #1). Build both ends to THIS document so the
WindowZen widget ships live instead of stubbed. It is deliberately minimal,
public, read-only, and honest — no secrets, no user data, no PII.

STATUS: contract draft. TitanShield must publish the endpoint below before
WindowZen v1.6 #1 ships live; until then WindowZen reads `feed_url` and shows a
"feed not configured / unreachable" empty state (never fabricated data).

--------------------------------------------------------------------------------
## 1. Endpoint
--------------------------------------------------------------------------------
- URL (production): https://shield.macrotechtitan.com/feed/v1/intel.json
- Method: GET, public, no auth, no cookies.
- Content-Type: application/json; charset=utf-8
- CORS: allow GET from any origin (the WindowZen desktop app and the shield
  site both read it). Also safe for a browser-side widget later.
- Caching: send an ETag and Last-Modified; honor If-None-Match (304). Set
  Cache-Control: public, max-age=3600 (feed is expected to refresh hourly or
  slower). WindowZen caches the last good copy locally with its timestamp.
- Compression: gzip.
- Size budget: keep the full document under ~2 MB. If indicator lists grow past
  that, paginate (see §6) rather than bloat one file.
- Versioning: the path carries the major version (/feed/v1/). A breaking change
  = a new /feed/v2/ path; v1 keeps serving until consumers migrate.

--------------------------------------------------------------------------------
## 2. Top-level document shape
--------------------------------------------------------------------------------
    {
      "feed_version": "1.0",
      "generated_at": "2026-12-15T18:00:00Z",   // ISO 8601 UTC, when built
      "source": "TitanShield",
      "source_url": "https://shield.macrotechtitan.com",
      "license": "open-source / public intel; see source_url",
      "summary": {
        "malicious_ips": 1234,
        "malicious_domains": 5678,
        "phishing_hosts": 910,
        "kev_items": 42,
        "last_indicator_added": "2026-12-15T17:45:00Z"
      },
      "feeds": {
        "malicious_ips":     { "count": 1234, "updated_at": "..." , "indicators": [ ... ] },
        "malicious_domains": { "count": 5678, "updated_at": "..." , "indicators": [ ... ] },
        "phishing_hosts":    { "count": 910,  "updated_at": "..." , "indicators": [ ... ] },
        "kev_items":         { "count": 42,   "updated_at": "..." , "indicators": [ ... ] }
      },
      "attribution": "Aggregated from public open-source threat intelligence."
    }

- `summary` is what the WindowZen dashboard tile and the shield site header
  render WITHOUT downloading every indicator — counts + recency only. A consumer
  that just wants the headline numbers can read `summary` and stop.
- `feeds` holds the actual indicator lists for local correlation. A consumer may
  skip categories it doesn't use.
- Every category and the document itself carry an `updated_at` / `generated_at`
  so the UI can honestly show "last updated N ago" and flag staleness.

--------------------------------------------------------------------------------
## 3. Indicator object shapes
--------------------------------------------------------------------------------
Keep indicators flat and small. One shape per category.

IP indicator (malicious_ips):
    { "ip": "203.0.113.5", "first_seen": "2026-12-10T00:00:00Z", "category": "c2|scanner|malware|botnet", "confidence": "high|medium|low" }

Domain / host indicator (malicious_domains, phishing_hosts):
    { "host": "bad.example.com", "first_seen": "2026-12-11T00:00:00Z", "category": "phishing|malware|c2", "confidence": "high|medium|low" }

KEV item (kev_items — known exploited vulnerabilities, DISPLAY ONLY):
    { "cve": "CVE-2026-12345", "name": "short title", "added": "2026-12-12", "source": "CISA KEV", "url": "https://..." }

- `confidence` and `category` are optional-but-preferred; WindowZen shows them
  when present and degrades gracefully when absent.
- No free-text blobs, no HTML, no per-victim data, no personal data — ever.
- Indicators are lowercase-normalized (hosts) and plain dotted-quad / plain
  hostname (no scheme, no path) so WindowZen can match them against the remote
  host of a live connection directly.

--------------------------------------------------------------------------------
## 4. How WindowZen uses it (consumer behavior — honest scope)
--------------------------------------------------------------------------------
- Dashboard tile + TitanShield panel render `summary` counts + "last updated".
- LOCAL CORRELATION is read-only and on-demand: WindowZen compares the
  `malicious_ips` / `malicious_domains` / `phishing_hosts` indicators against the
  machine's CURRENT active network connections (existing connection table). A
  live connection whose remote host/IP matches a known-bad indicator is flagged
  with the owning process.
- No auto-block, no firewall write, no auto-kill in v1.6. Any action on a flagged
  connection goes through the existing confirmed, denylisted end-task path.
- Honest label, verbatim intent: "Open-source threat intelligence from
  TitanShield. WindowZen checks your current connections against this list on
  demand. This is not real-time protection or a firewall."
- "No matches found in your current connections" is the common, honest result —
  show it plainly, never a fake "you're protected" badge.
- Offline: WindowZen serves the last cached copy with its real timestamp and
  marks it stale; it never invents indicators.

--------------------------------------------------------------------------------
## 5. Producer requirements (TitanShield side)
--------------------------------------------------------------------------------
- Aggregate ONLY from public, redistributable open-source intel (e.g.
  URLhaus/abuse.ch, PhishTank, OpenPhish, Spamhaus DROP, CISA KEV) and respect
  each source's license/attribution. Put attribution in the document.
- Rebuild on a schedule (hourly or slower); set generated_at honestly to the
  build time, not request time.
- Never include a source that forbids redistribution. Never include anything
  derived from a specific person or a WindowZen user. The feed is one-directional:
  WindowZen never uploads anything to produce it.
- Serve a stable empty-but-valid document if a source is temporarily down
  (counts reflect what's actually present; don't 500 the whole feed).
- Static hosting is fine (build the JSON, serve as a static asset behind the CDN)
  — no live DB query per request needed.

--------------------------------------------------------------------------------
## 6. Growth path (not required for v1)
--------------------------------------------------------------------------------
- If a category's indicator list outgrows the 2 MB budget: keep `summary` + a
  per-category `indicators_url` pointing at a paginated sub-file, and WindowZen
  fetches those lazily only for categories it correlates against.
- A future `/feed/v1/intel.delta.json` (only indicators added since a timestamp)
  can cut bandwidth; additive, non-breaking.

--------------------------------------------------------------------------------
## 7. WindowZen config
--------------------------------------------------------------------------------
- WindowZen stores `titanshield_feed_url` (default the production URL in §1) and
  a refresh interval (default off / on-demand; optional opt-in schedule).
- If the URL is blank/unreachable/invalid-shape, the widget shows "feed not
  configured" — it NEVER shows placeholder/fake intel.
