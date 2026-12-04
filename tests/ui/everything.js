// Harness stub for the real dashboard page (scripts/check-interact.sh with
// /harness/dashboard?stub=everything). Fakes the Scan Everything / Optimize
// backend in the page, refuses every other non-GET request, clicks through
// the flow and POSTs what it saw to /result. ?mode=findings stops after the
// scan so the screenshot shows the recommendation list.
(function () {
    const nativeFetch = window.fetch.bind(window);
    const mode = new URLSearchParams(location.search).get('mode') || 'full';
    const json = (o, status) => Promise.resolve(new Response(JSON.stringify(o),
        { status: status || 200, headers: { 'content-type': 'application/json' } }));
    const steps = ['Junk & temporary files', 'Package caches', 'AI model storage', 'Large files',
                   'Old installers', 'Duplicate files', 'Hibernation file', 'Startup programs',
                   'Security posture'];
    const F = (id, kind, category, title, detail, bytes, safety, actionable, destination, page) => ({
        id, kind, category, title, detail, bytes, bytes_fmt: (bytes / 1048576).toFixed(1) + ' MB',
        safety, checked: actionable && safety === 'safe', actionable, destination, page, count: 1 });
    const findings = [
        F('deepclean:user_temp', 'deepclean', 'Junk & temporary files', 'User Temp (%TEMP%)', 'Per-user temporary files left behind by applications. Regenerates automatically — the space is freed right away.', 1288490188, 'safe', true, 'permanent', 'deepclean'),
        F('deepclean:browser_caches', 'deepclean', 'Junk & temporary files', 'Browser Caches (Chrome, Edge, Firefox, Brave)', 'Cached web content only. Cookies, history, saved passwords and bookmarks are never touched.', 734003200, 'safe', true, 'permanent', 'deepclean'),
        F('deepclean:jump_lists', 'deepclean', 'Junk & temporary files', 'Jump Lists & Recent Items', 'Recently-opened file shortcuts behind taskbar jump lists. Goes to the Recycle Bin.', 8388608, 'review', true, 'recycle_bin', 'deepclean'),
        F('deepclean:recycle_bin', 'deepclean', 'Junk & temporary files', 'Recycle Bin', 'Empties the Recycle Bin. This is permanent by definition.', 2147483648, 'caution', true, 'permanent', 'deepclean'),
        F('pkg:pip', 'package_cache', 'Developer & AI caches', 'pip wheel cache', 'Downloaded packages kept to speed up reinstalls; cleared with pip cache purge.', 943718400, 'safe', true, 'permanent', 'ai-storage'),
        F('ai:Ollama', 'ai_models', 'Developer & AI caches', 'Ollama model storage', 'Downloaded AI models. Report only — models are never removed by Optimize.', 19327352832, 'review', false, 'none', 'ai-storage'),
        F('large:0', 'large_file', 'Large files', 'ubuntu-24.04-desktop-amd64.iso', 'C:\\Users\\me\\Downloads\\ubuntu-24.04-desktop-amd64.iso — over 500 MB.', 6228541440, 'review', true, 'recycle_bin', 'largefiles'),
        F('dup:ab12', 'duplicates', 'Duplicate files', 'holiday.mp4 — 2 extra cop(ies)', 'Keeps the oldest copy and moves the 2 other identical copies to the Recycle Bin.', 524288000, 'review', true, 'recycle_bin', 'duplicates'),
        F('startup:HKCU:Spotify', 'startup', 'Startup programs', 'Stop Spotify starting with Windows', 'Launch it when you want music. Reversible — switch it back on from the Startup page.', 0, 'review', true, 'setting', 'speedup'),
        F('posture:3', 'posture', 'Security posture', 'Firewall: Public profile is off', 'Windows Firewall is disabled for the Public network profile.', 0, 'review', false, 'none', 'cybersecurity'),
    ];
    let scanPolls = -1, optPolls = -1, optIds = [];
    window.__seen = [];
    window.fetch = (url, opts) => {
        const u = String(url), method = ((opts && opts.method) || 'GET').toUpperCase();
        if (u.startsWith('/api/everything/scan')) { scanPolls = 0; window.__seen.push('POST scan'); return json({ status: 'scanning' }); }
        if (u.startsWith('/api/everything/status')) {
            if (scanPolls < 0) return json({ status: 'idle', findings: [] });
            scanPolls++;
            const done = Math.min(steps.length, scanPolls);
            const st = steps.map((l, i) => ({ key: l, label: l, status: i < done ? 'done' : i === done ? 'running' : 'pending', found: i < done ? (i % 3) + 1 : 0 }));
            if (scanPolls <= steps.length) return json({ status: 'scanning', progress: Math.round(done / steps.length * 100), current: `Scanning: ${steps[done] || ''}…`, steps: st });
            return json({ status: 'complete', progress: 100, steps: st, findings,
                totals: { safe_fmt: '2.8 GB', review: 7, reclaimable_fmt: '12 GB' } });
        }
        if (u === '/api/optimize') { optPolls = 0; optIds = JSON.parse(opts.body).ids; window.__seen.push('POST optimize ' + optIds.join(',')); return json({ status: 'started' }); }
        if (u.startsWith('/api/optimize/status')) {
            optPolls++;
            if (optPolls < 4) return json({ status: 'running', progress: optPolls * 25, current: 'Cleaning: User Temp (%TEMP%)…' });
            return json({ status: 'complete', progress: 100, restore_point: { created: true, message: 'System Restore point created.' },
                result: { count: 5321, bytes_permanent: 2966226124, bytes_recycled: 6228541440, skipped: 14, settings_changed: 0,
                    message: 'Removed 8.6 GB across 5,321 item(s).',
                    rows: [
                        { label: 'User Temp (%TEMP%)', count: 4210, bytes: 1288490188, destination: 'permanent', skipped: 14, note: 'Deleted permanently — these regenerate automatically.' },
                        { label: 'Browser Caches (Chrome, Edge, Firefox, Brave)', count: 1110, bytes: 734003200, destination: 'permanent', skipped: 0, note: '' },
                        { label: 'pip wheel cache', count: 1, bytes: 943718400, destination: 'permanent', skipped: 0, note: 'pip cache purge' },
                        { label: 'Large files', count: 1, bytes: 6228541440, destination: 'recycle_bin', skipped: 0, note: 'Restorable from the Recycle Bin.' }] } });
        }
        if (method !== 'GET') { window.__seen.push('REFUSED ' + method + ' ' + u); return json({ status: 'ok' }); }
        return nativeFetch(url, opts);
    };
    window.confirm = (m) => { window.__seen.push('confirm: ' + String(m).split('\n')[0]); return true; };

    const out = [];
    const report = () => nativeFetch('/result', { method: 'POST', body: out.join('\n') });
    const q = s => document.querySelector(s);
    const at = (ms, fn) => setTimeout(fn, ms);
    document.addEventListener('DOMContentLoaded', () => {
        at(1500, () => { q('#btn-everything-scan').click(); });
        at(2600, () => out.push('during scan: ' + JSON.stringify({
            scanBtn: q('#btn-everything-scan').textContent.trim(), scanDisabled: q('#btn-everything-scan').disabled,
            optDisabled: q('#btn-optimize').disabled, progress: !!q('#everything-progress .op-progress'),
            skeleton: !!q('#everything-findings .skeleton-row') })));
        at(11000, () => {
            const checked = [...document.querySelectorAll('.finding-check:checked')].map(c => c.value);
            const disabled = [...document.querySelectorAll('.finding-check:disabled')].map(c => c.value);
            out.push('after scan: ' + JSON.stringify({ checked, readonly: disabled,
                optimize: q('#btn-optimize').textContent.trim(), selection: q('#everything-selection').textContent }));
            if (mode === 'findings') { report(); return; }
            q('.finding-check[value="large:0"]').click();
            out.push('after ticking large file: ' + JSON.stringify({ optimize: q('#btn-optimize').textContent.trim(), selection: q('#everything-selection').textContent }));
            q('#btn-optimize').click();
            out.push('during optimize: ' + JSON.stringify({ optimize: q('#btn-optimize').textContent.trim(), scanDisabled: q('#btn-everything-scan').disabled }));
        });
        at(16000, () => {
            if (mode === 'findings') return;
            const panel = q('#everything-result .result-panel');
            out.push('result: ' + JSON.stringify({ title: panel && panel.querySelector('.result-title').textContent.trim(),
                rows: panel ? panel.querySelectorAll('.result-row').length : 0,
                remainingFindings: document.querySelectorAll('.finding').length,
                optimize: q('#btn-optimize').textContent.trim() }));
            out.push('requests: ' + JSON.stringify(window.__seen));
            q('#everything-card').scrollIntoView();
            report();
        });
    });
})();
