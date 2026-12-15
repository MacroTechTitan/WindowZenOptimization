#!/usr/bin/env bash
# Check that Pro hides both the top promo banner rotation and the sidebar ad
# card, and free shows both — through the one server-side is_pro() path.
#  1. Flask test client (scratch settings, in-memory throwaway issuer key, same
#     pattern as test-entitlements.sh) produces the real GET /api/entitlements
#     body for free and pro, and the rendered dashboard.html.
#  2. The real static/js/app.js runs in Node against a minimal DOM stub whose
#     fetch() returns those bodies; we assert what the page ends up showing.
# Real settings.json is never touched; shipped ISSUER_PUBLIC_KEY_HEX stays "".
set -euo pipefail
cd "$(dirname "$0")/.."

SCRATCH=".scratch/pro-gates-test"
echo "Using scratch dir $SCRATCH"
rm -rf "$SCRATCH"; mkdir -p "$SCRATCH"

echo "Checking JS syntax"
node --check static/js/app.js

echo "Collecting server entitlements per tier"
python - "$SCRATCH" <<'PY'
import os, sys, json, secrets
scratch = os.path.abspath(sys.argv[1])
real = os.path.abspath("settings.json")
before = open(real, "rb").read() if os.path.exists(real) else None

import core.config as cfg
cfg.SETTINGS_FILE = os.path.join(scratch, "settings.json")   # isolate writes
import app
from core import entitlements as ent, ed25519
c = app.app.test_client()

assert ent.ISSUER_PUBLIC_KEY_HEX == "", "shipped build must not carry a test key"
cfg.settings.pop("license_key", None)
free = c.get("/api/entitlements").get_json()
assert free["is_pro"] is False, free
html = c.get("/app/dashboard").get_data(as_text=True)
assert html.count('class="sidebar-ad"') == 1, "sidebar ad card missing from dashboard"
assert html.count('class="dash-ad-card dash-resource-link"') == 1, "dashboard resource link missing"
assert "Sponsored" not in html and "SPONSORED" not in html, "own link must not be labelled sponsored"
assert 'id="mtt-brand-content"' in html

sk = secrets.token_bytes(32)                 # throwaway, never persisted
ent.ISSUER_PUBLIC_KEY_HEX = ed25519.public_key(sk).hex()
cfg.settings["license_key"] = ent.make_key({"v": 1, "tier": "pro", "sub": "GateTest"}, sk)
pro = c.get("/api/entitlements").get_json()
assert pro["is_pro"] is True, pro
cfg.settings.pop("license_key", None)

promos = c.get("/api/promos").get_json()
assert promos["promos"], "no promos configured; cannot check the free banner"
for name, body in {"free": free, "pro": pro, "promos": promos}.items():
    json.dump(body, open(os.path.join(scratch, f"{name}.json"), "w"))
print("   free is_pro =", free["is_pro"], "| pro is_pro =", pro["is_pro"])

after = open(real, "rb").read() if os.path.exists(real) else None
assert before == after, "real settings.json was modified"
print("   real settings.json untouched")
PY

echo "Running app.js gate logic in Node for each tier"
node - "$SCRATCH" <<'JS'
const fs = require('fs'), path = require('path'), vm = require('vm');
const dir = process.argv[2];
const load = n => JSON.parse(fs.readFileSync(path.join(dir, n + '.json'), 'utf8'));
const promos = load('promos');

function el(id) { return { id, style: {}, innerHTML: id === 'mtt-brand-content' ? 'BRAND' : '',
                           dataset: {}, addEventListener() {} }; }

async function run(tier, dismissed) {
  const ents = load(tier);
  const nodes = { 'mtt-brand-bar': el('mtt-brand-bar'), 'mtt-brand-content': el('mtt-brand-content') };
  const sidebarAd = el('sidebar-ad'), dashAd = el('dash-ad-card');
  const bySel = { '.sidebar-ad': [sidebarAd], '.dash-ad-card': [dashAd] };
  const ctx = {
    console, setTimeout: () => 0, clearInterval() {}, setInterval: () => 1, URLSearchParams,
    sessionStorage: { getItem: () => (dismissed ? '1' : null), setItem() {} },
    window: { location: { search: '', hash: '' } },
    document: {
      addEventListener() {},
      getElementById: id => nodes[id] || null,
      querySelector: () => null,
      querySelectorAll: sel => sel.split(',').flatMap(s => bySel[s.trim()] || []),
    },
    fetch: async url => ({ ok: true, json: async () => url === '/api/entitlements' ? ents : promos }),
  };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync('static/js/app.js', 'utf8') + '\n;globalThis.App = App;', ctx);
  await ctx.App.initPromoBanner();
  const sideHidden = sidebarAd.style.display === 'none';
  const dashHidden = dashAd.style.display === 'none';
  const brand = nodes['mtt-brand-content'].innerHTML;
  const promoShown = promos.promos.some(p => brand.includes(p.text));
  const label = `${tier}${dismissed ? ' (banner dismissed)' : ''}`;
  console.log(`   ${label}: sidebar ad hidden=${sideHidden} resource link hidden=${dashHidden} promo shown=${promoShown}`);
  const pro = tier === 'pro';
  if (sideHidden !== pro) throw new Error(`${label}: sidebar ad state wrong`);
  if (dashHidden !== pro) throw new Error(`${label}: dashboard resource link state wrong`);
  if (!dismissed && promoShown === pro) throw new Error(`${label}: promo banner state wrong`);
  if (pro && !dismissed && brand !== 'BRAND') throw new Error(`${label}: brand line should stay for Pro`);
}

(async () => {
  await run('free', false);
  await run('pro', false);
  await run('free', true);
  await run('pro', true);   // regression: dismissal used to skip the entitlement load
})().catch(e => { console.error('FAIL:', e.message); process.exit(1); });
JS

rm -rf "$SCRATCH"
echo "PASS"
