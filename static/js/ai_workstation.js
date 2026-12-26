// v1.3 AI Workstation pages. Extends the global App object from app.js.
//
// Copy rule for this file: describe what the code does (frees VRAM, clears
// caches, reduces contention, reports state). It never claims to make a GPU
// or a model faster, because it cannot.
//
// Every action here is user-selected, confirmed in a dialog first, and then
// decided again on the server — the browser never has the last word.
(function () {
    'use strict';

    const esc = (v) => escapeHtml(v == null ? '' : String(v));
    const fmt = (b) => (b == null ? '—' : App.formatBytes(b));

    Object.assign(App, {
        _aiw: {},

        // ── Shared helpers ────────────────────────────────────
        async _aiwGet(url) {
            const res = await fetch(url);
            return res.json();
        },

        async _aiwPost(url, body) {
            const res = await fetch(url, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body || {})
            });
            let data = {};
            try { data = await res.json(); } catch (_) { /* empty body */ }
            return { status: res.status, data };
        },

        // POST that handles the shared restore-point gate (HTTP 409 +
        // status=restore_point_failed): ask once, then resend with the flag.
        async _aiwPostGuarded(url, body) {
            let r = await this._aiwPost(url, body);
            // v1.7: say why (System Protection off / not elevated / recent
            // point) and offer the fix; retry once protection is turned on.
            for (let i = 0; i < 2 && r.status === 409 && r.data.status === 'restore_point_failed'; i++) {
                const choice = this._rpResolve ? await this._rpResolve(r.data)
                    : (confirm(`A System Restore point could not be created:\n\n${r.data.message}\n\n` +
                               `Nothing was removed. Continue WITHOUT a restore point? ` +
                               `Items still go to the Recycle Bin.`) ? 'continue' : 'cancel');
                if (choice === 'cancel') {
                    return { status: 499, data: { status: 'cancelled', message: 'Cancelled — nothing was removed.' } };
                }
                r = await this._aiwPost(url, choice === 'continue' ? { ...body, proceed_without_restore_point: true } : body);
            }
            return r;
        },

        _aiwEmpty(msg) {
            return `<div class="aiw-empty">${msg}</div>`;
        },

        _aiwNote(html, tone) {
            return `<div class="aiw-note ${tone || ''}">${html}</div>`;
        },

        _aiwFlag(level, text) {
            return `<span class="aiw-flag ${esc(level)}">${esc(text || level)}</span>`;
        },

        // cols: [{label, num?, html: row => safe html}]
        _aiwTable(cols, rows, rowClass) {
            if (!rows || !rows.length) return '';
            return `<div class="aiw-table-wrap"><table class="aiw-table">
                <thead><tr>${cols.map(c => `<th class="${c.num ? 'num' : ''}">${esc(c.label)}</th>`).join('')}</tr></thead>
                <tbody>${rows.map(r => `<tr class="${rowClass ? rowClass(r) : ''}">${
                    cols.map(c => `<td class="${c.num ? 'num' : ''} ${c.mono ? 'mono' : ''}">${c.html(r)}</td>`).join('')
                }</tr>`).join('')}</tbody></table></div>`;
        },

        _aiwBusy(btn, busy, label) {
            if (!btn) return;
            if (busy) { btn.dataset.label = btn.innerHTML; btn.disabled = true; btn.innerHTML = '⏳ ' + (label || 'Working…'); }
            else { btn.disabled = false; if (btn.dataset.label) btn.innerHTML = btn.dataset.label; }
        },

        _aiwChecked(cls) {
            return Array.from(document.querySelectorAll(`.${cls}:checked`)).map(c => c.value);
        },

        // Called after every page switch (wrapped around App.showPage below).
        aiwPageShown(page) {
            if (this._dashGpuTimer) { clearInterval(this._dashGpuTimer); this._dashGpuTimer = null; }
            if (page === 'dashboard') {
                this.dashGpuRefresh();
                this._dashGpuTimer = setInterval(() => this.dashGpuRefresh(), 15000);
            }
            if (page === 'aiw-gpu' && !this._aiw.gpu) this.aiwGpuRefresh();
            // Fast read-only reports load on first visit; the package-cache
            // scan walks large folders, so it stays on its button.
            if (page === 'aiw-caches' && !this._aiw.cachesLoaded) {
                this._aiw.cachesLoaded = true;
                this.aiwHfScan(); this.aiwOllamaList(); this.aiwDockerScan();
            }
            if (page === 'aiw-datasets' && !this._aiw.dsRootsLoaded) this.aiwDatasetsLoadRoots();
            if (page === 'aiw-workload') { this.aiwAiProcs(); this.aiwDiskLoad(); }
            if (page === 'aiw-readiness' && !this._aiw.readyLoaded) { this._aiw.readyLoaded = true; this.aiwReadiness(); }
            if (page === 'aiw-session') {
                this.aiwPowerLoad();
                // Surface anything still suspended (e.g. after a crash) right away.
                this._aiwGet('/api/quiet/candidates').then(d => { this._aiw.quiet = d; this._aiwQuietActive(d.suspended); }).catch(() => {});
            }
        },

        // ── #9 Dataset sprawl (report only) ───────────────────
        async aiwDatasetsLoadRoots() {
            try {
                const d = await this._aiwGet('/api/datasets/report');
                this._aiw.dsRootsLoaded = true;
                document.getElementById('aiw-ds-roots').innerHTML = (d.suggested_roots || []).map(r => `
                    <label style="font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--text-secondary);cursor:pointer;display:block;">
                        <input type="checkbox" class="aiw-ds-root" value="${esc(r.path)}" ${r.default_on ? 'checked' : ''} style="vertical-align:middle;">
                        ${esc(r.label)} <span style="color:var(--text-muted);">${esc(r.path)}</span>
                        ${r.cloud_synced ? `<span style="color:var(--accent-yellow);"> ☁ cloud-synced — online-only files are skipped</span>` : ''}
                    </label>`).join('') || '<span style="color:var(--text-muted);font-size:12px;">No standard folders found — add one below.</span>';
            } catch (e) { /* ignore */ }
        },

        async _aiwPoll(url, isDone, onDone, ms) {
            const key = '_poll_' + url;
            if (this[key]) clearInterval(this[key]);
            this[key] = setInterval(async () => {
                let d;
                try { d = await this._aiwGet(url); } catch (e) { return; }
                if (!isDone(d)) return;
                clearInterval(this[key]); this[key] = null;
                onDone(d);
            }, ms || 1200);
        },

        // Flag list renderer shared by #14, #15, #19.
        _aiwFlags(flags) {
            return (flags || []).map(f => `<div style="display:flex;gap:10px;align-items:baseline;margin:6px 0;">
                ${this._aiwFlag(f.level)}<span style="font-size:12px;color:var(--text-secondary);">${esc(f.text)}</span></div>`).join('');
        },

        // ── #20 Pre-run checklist (one click, report only) ────
        async aiwPrerun() {
            const btn = document.getElementById('btn-aiw-prerun');
            const el = document.getElementById('aiw-prerun');
            const drive = (document.getElementById('aiw-prerun-drive')?.value || '').trim();
            this._aiwBusy(btn, true, 'Checking…');
            try {
                const res = await fetch('/api/prerun-check' + (drive ? '?drive=' + encodeURIComponent(drive) : ''));
                const d = await res.json();
                if (!res.ok) { el.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
                el.innerHTML = this._aiwNote(`<strong>${esc(d.summary)}</strong> <span class="aiw-sub" style="display:inline;">Target drive ${esc(d.drive)}</span>`,
                        d.warnings ? 'warn' : 'ok') +
                    this._aiwTable([
                        { label: '', html: l => this._aiwFlag(l.status) },
                        { label: 'Check', html: l => `<strong>${esc(l.label)}</strong><span class="aiw-sub">${esc(l.text)}</span>` },
                        { label: 'Fix with', html: l => `<a href="javascript:void(0)" onclick="App.showPage('${esc(l.page)}')" style="font-size:11px;white-space:nowrap;">#${l.fix} →</a>` },
                    ], d.lines);
            } catch (e) {
                this.showNotification('Checklist failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #19 AI-readiness report (itemised, no score) ──────
        async aiwReadiness() {
            const btn = document.getElementById('btn-aiw-ready');
            const el = document.getElementById('aiw-ready');
            this._aiwBusy(btn, true, 'Checking…');
            try {
                const d = await this._aiwGet('/api/ai-readiness');
                el.innerHTML = this._aiwTable([
                    { label: '', html: i => this._aiwFlag(i.level) },
                    { label: 'Item', html: i => `<strong>${esc(i.label)}</strong><span class="aiw-sub">${esc(i.value)}</span>` },
                    { label: 'What it means', html: i => `<span style="font-size:12px;color:var(--text-secondary);">${esc(i.text)}</span>` },
                    { label: '', html: i => i.page ? `<a href="javascript:void(0)" onclick="App.showPage('${esc(i.page)}')" style="font-size:11px;white-space:nowrap;">Open →</a>` : '' },
                ], d.items) + `<div class="aiw-sub" style="margin-top:8px;">${esc(d.note)}</div>`;
            } catch (e) {
                this.showNotification('Readiness check failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #18 Local AI endpoints (report only) ──────────────
        async aiwAiPorts() {
            const btn = document.getElementById('btn-aiw-ports');
            const el = document.getElementById('aiw-ports');
            this._aiwBusy(btn, true, 'Scanning…');
            try {
                const d = await this._aiwGet('/api/ai-ports');
                el.innerHTML = this._aiwNote(esc(d.message), d.exposed_count ? 'warn' : 'ok') + this._aiwTable([
                    { label: 'Port', num: true, html: e => esc(e.port) },
                    { label: 'Program', html: e => `${esc(e.process || 'unknown')} <span class="aiw-sub">PID ${esc(e.pid || '—')}${e.ai_tool ? ' · ' + esc(e.ai_tool) : ''}</span>` },
                    { label: 'Usually', html: e => esc(e.usual_service || '—') },
                    { label: 'Reachable', html: e => `${this._aiwFlag(e.exposed ? 'watch' : (e.this_app ? 'info' : 'good'), e.exposed ? 'network' : 'this PC')}<span class="aiw-sub">${esc(e.address)} · ${esc(e.note)}</span>` },
                ], d.endpoints);
            } catch (e) {
                this.showNotification('Port scan failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #17 Disk-full guard (alert only) ──────────────────
        _aiwDiskRender(d) {
            const el = document.getElementById('aiw-disk');
            if (!el) return;
            const w = d.watch || {};
            const watching = w.watching ? this._aiwNote(
                `${this._aiwFlag(w.level || 'good')} <strong>Watching ${esc(w.drive)}</strong> since ${esc(w.started_at)} — alert at ${esc(w.threshold_fmt)} free.<br>` +
                `${esc(w.message || '')}<br><span class="aiw-sub">Free ${esc(w.free_fmt)} · ${esc(w.rate_fmt)} · threshold in ${esc(w.eta_threshold)} · full in ${esc(w.eta_full)} · checked ${esc(w.last_check || '—')}</span>` +
                `<div class="aiw-actions"><button class="btn btn-outline" onclick="App.aiwDiskStop()">⏹ Stop watching</button></div>`,
                w.level === 'low' ? 'bad' : (w.level === 'watch' ? 'warn' : 'ok')) : '';
            el.innerHTML = watching + this._aiwTable([
                { label: 'Drive', html: x => `${esc(x.drive)} <span class="aiw-sub">${esc(x.fstype)}</span>` },
                { label: 'Free', num: true, html: x => esc(x.free_fmt) },
                { label: 'Size', num: true, html: x => esc(x.total_fmt) },
                { label: 'Used', num: true, html: x => esc(x.percent_used) + '%' },
                { label: '', html: x => `<button class="btn btn-outline" style="padding:4px 10px;font-size:11px;" onclick="App.aiwDiskWatch('${esc(x.drive)}')">👁 Watch</button>` },
            ], d.drives) + `<div class="aiw-actions">
                    <span class="aiw-sub" style="display:inline;">Alert when free space drops to</span>
                    <input type="number" id="aiw-disk-gb" class="aiw-input" value="${w.threshold_gb || 10}" min="0.1" step="1" style="width:70px;"> <span class="aiw-sub" style="display:inline;">GB or</span>
                    <input type="number" id="aiw-disk-pct" class="aiw-input" value="${w.threshold_pct != null ? w.threshold_pct : 5}" min="0" max="50" style="width:60px;"> <span class="aiw-sub" style="display:inline;">% of the drive (whichever is larger)</span>
                </div>`;
        },

        async aiwDiskLoad() {
            try {
                const d = await this._aiwGet('/api/disk-guard');
                this._aiw.disk = d;
                this._aiwDiskRender(d);
            } catch (e) { /* ignore */ }
        },

        async aiwDiskWatch(drive) {
            const threshold_gb = parseFloat(document.getElementById('aiw-disk-gb')?.value || '10');
            const threshold_pct = parseFloat(document.getElementById('aiw-disk-pct')?.value || '5');
            const { data: d } = await this._aiwPost('/api/disk-guard/watch', { drive, threshold_gb, threshold_pct });
            if (d.status !== 'ok') { this.showNotification(d.message || 'Could not start the watch', 'error'); return; }
            this.showNotification(`Watching ${drive} — alert at ${d.watch.threshold_fmt} free`, 'success');
            this._aiwLastAlert = d.watch.alert_seq || 0;
            this.aiwDiskLoad();
        },

        async aiwDiskStop() {
            await this._aiwPost('/api/disk-guard/stop', {});
            this.aiwDiskLoad();
        },

        // Global poll: alerts reach the user on any page while a watch runs.
        async _aiwDiskPoll() {
            try {
                const d = await this._aiwGet('/api/disk-guard');
                const w = d.watch || {};
                if (w.watching && (w.alert_seq || 0) > (this._aiwLastAlert || 0)) {
                    const last = (w.alerts || [])[w.alerts.length - 1];
                    this._aiwLastAlert = w.alert_seq;
                    if (last) this.showNotification(`⚠ ${last.message}`, last.level === 'low' ? 'error' : 'warning');
                }
                if (this.currentPage === 'aiw-workload') this._aiwDiskRender(d);
            } catch (e) { /* server busy or closed */ }
        },

        // ── #16 AI processes right now (report only) ──────────
        async aiwAiProcs() {
            const btn = document.getElementById('btn-aiw-procs');
            const el = document.getElementById('aiw-procs');
            this._aiwBusy(btn, true, 'Sampling…');
            try {
                const d = await this._aiwGet('/api/ai-processes');
                el.innerHTML = this._aiwNote(`${d.count} AI-tool process(es) · ${esc(d.total_rss_fmt)} RAM · ${esc(d.total_vram_fmt)} GPU memory` +
                        (d.vram_note ? `<br><span class="aiw-sub">${esc(d.vram_note)}</span>` : '')) +
                    (d.processes.length ? this._aiwTable([
                        { label: 'Process', html: r => `${esc(r.name)} <span class="aiw-sub">PID ${r.pid} · ${esc(r.label)}${r.detail ? ' · ' + esc(r.detail) : ''}</span>` },
                        { label: 'CPU', num: true, html: r => esc(r.cpu_percent) + '%' },
                        { label: 'RAM', num: true, html: r => esc(r.rss_fmt) },
                        { label: 'GPU mem', num: true, html: r => esc(r.vram_fmt) },
                        { label: 'Disk read', num: true, html: r => esc(r.read_rate_fmt) },
                        { label: 'Disk write', num: true, html: r => esc(r.write_rate_fmt) },
                        { label: 'Uptime', num: true, html: r => esc(r.uptime) },
                    ], d.processes) : this._aiwEmpty('No AI-tool processes are running.'));
            } catch (e) {
                this.showNotification('Could not read AI processes', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #15 Thermal & throttle watch (report only) ────────
        async aiwThermal() {
            const btn = document.getElementById('btn-aiw-thermal');
            const el = document.getElementById('aiw-thermal');
            this._aiwBusy(btn, true, 'Reading…');
            try {
                const d = await this._aiwGet('/api/thermal');
                const cpu = d.cpu;
                el.innerHTML = this._aiwNote(esc(d.note), d.throttling_now ? 'bad' : '') +
                    this._aiwTable([
                        { label: 'GPU', html: g => `${esc(g.name)}${(g.throttle_reasons || []).length ? `<span class="aiw-sub">${g.throttle_reasons.map(t => esc(t.label)).join(', ')}</span>` : ''}` },
                        { label: 'Temp', num: true, html: g => g.temp_c == null ? '—' : esc(g.temp_c) + ' °C' },
                        { label: 'Busy', num: true, html: g => g.util_percent == null ? '—' : esc(g.util_percent) + '%' },
                        { label: 'Status', html: g => `${this._aiwFlag(g.level)} <span class="aiw-sub" style="display:inline;">${esc(g.text)}</span>` },
                    ], d.gpus) +
                    `<div class="aiw-section" style="margin-top:12px;"><div class="aiw-section-title">CPU</div>
                        <div class="aiw-kv">
                            <span>Load now</span><span>${esc(cpu.load_percent)}%</span>
                            <span>Performance</span><span>${cpu.performance_percent == null ? '—' : esc(cpu.performance_percent) + '% of rated'}</span>
                            <span>Limit</span><span>${esc(cpu.limit_text)}</span>
                            <span>Temperature</span><span>${esc(cpu.temp_text)}</span>
                        </div>
                        ${cpu.temps.map(t => `<div class="aiw-sub">${esc(t.name)}: ${esc(t.c)} °C — ${esc(t.source)}</div>`).join('')}
                    </div>` +
                    (d.flags.length ? `<div>${this._aiwFlags(d.flags)}</div>` : '');
            } catch (e) {
                this.showNotification('Thermal read failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #14 Page-file advisor (advice only) ───────────────
        async aiwPagefile() {
            const btn = document.getElementById('btn-aiw-pf');
            const el = document.getElementById('aiw-pf');
            this._aiwBusy(btn, true, 'Checking…');
            try {
                const d = await this._aiwGet('/api/pagefile/advice');
                el.innerHTML = `<div class="aiw-kv" style="margin-bottom:10px;">
                        <span>RAM</span><span>${esc(d.ram_fmt)}</span>
                        <span>Managed by</span><span>${d.automatic ? 'Windows (automatic)' : 'manual settings'}</span>
                        <span>RAM + page file</span><span>${esc(d.commit_limit_fmt)}</span>
                    </div>` +
                    this._aiwTable([
                        { label: 'Page file', html: f => esc(f.name) },
                        { label: 'Size now', num: true, html: f => esc(f.allocated_fmt) },
                        { label: 'In use', num: true, html: f => esc(f.current_fmt) },
                        { label: 'Peak', num: true, html: f => esc(f.peak_fmt) },
                        { label: 'Drive free', num: true, html: f => esc(f.drive_free_fmt) },
                    ], d.files) +
                    `<div style="margin-top:10px;">${this._aiwFlags(d.flags)}</div>` +
                    (d.suggestion ? this._aiwNote(`<strong>Suggested:</strong> ${esc(d.suggestion.text)}<ol style="margin:8px 0 0 18px;">${
                        d.manual_steps.map(s => `<li>${esc(s)}</li>`).join('')}</ol>`, 'warn') : '') +
                    `<div class="aiw-sub">${esc(d.note)}</div>`;
            } catch (e) {
                this.showNotification('Page-file check failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #13 Quiet mode (suspend, never kill) ──────────────
        _aiwQuietActive(list) {
            const el = document.getElementById('aiw-quiet-active');
            if (!el) return;
            el.innerHTML = (list && list.length)
                ? this._aiwNote(`⏸ <strong>${list.length} process(es) suspended</strong>: ${
                    [...new Set(list.map(s => s.name))].map(esc).join(', ')} — press <strong>Resume all</strong> when your run is done.`, 'warn')
                : '';
        },

        async aiwQuietList() {
            const btn = document.getElementById('btn-aiw-quiet-list');
            const el = document.getElementById('aiw-quiet-list');
            this._aiwBusy(btn, true, 'Listing…');
            try {
                const d = await this._aiwGet('/api/quiet/candidates');
                this._aiw.quiet = d;
                this._aiwQuietActive(d.suspended);
                el.innerHTML = this._aiwNote(esc(d.note)) + this._aiwTable([
                    { label: '', html: a => `<input type="checkbox" class="aiw-quiet-pick" value="${esc(a.name)}" onchange="App._aiwQuietSel()">` },
                    { label: 'App', html: a => `${esc(a.name)} <span class="aiw-sub">${a.count} process(es)</span>` },
                    { label: 'In RAM', num: true, html: a => esc(a.rss_fmt) },
                ], d.apps);
                this._aiwQuietSel();
            } catch (e) {
                this.showNotification('Could not list apps', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwQuietSel() {
            const btn = document.getElementById('btn-aiw-quiet-go');
            if (btn) btn.disabled = this._aiwChecked('aiw-quiet-pick').length === 0;
        },

        async aiwQuietSuspend() {
            const names = this._aiwChecked('aiw-quiet-pick');
            const apps = (this._aiw.quiet?.apps || []).filter(a => names.includes(a.name));
            if (!apps.length) return;
            if (!confirm(`Suspend these apps until you resume them?\n\n${apps.map(a => `  • ${a.name} (${a.count} process(es))`).join('\n')}\n\n` +
                         `They are paused, not closed — no work is lost. Their windows will not respond until resumed. ` +
                         `They are resumed automatically when this app closes.`)) return;
            const tokens = apps.flatMap(a => a.tokens);
            const out = document.getElementById('aiw-quiet-result');
            const { data: d } = await this._aiwPost('/api/quiet/suspend', { tokens, confirm: true });
            if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
            out.innerHTML = this._aiwNote(`⏸ Suspended ${d.suspended.length} process(es).` +
                (d.errors.length ? `<br>${d.errors.length} could not be suspended (access denied or exited).` : ''), d.errors.length ? 'warn' : 'ok');
            this.aiwQuietList();
        },

        async aiwQuietResume() {
            const { data: d } = await this._aiwPost('/api/quiet/resume', { confirm: true });
            const out = document.getElementById('aiw-quiet-result');
            if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Failed.'), 'bad'); return; }
            out.innerHTML = this._aiwNote(d.resumed.length || d.gone.length
                ? `▶ Resumed ${d.resumed.length} process(es)${d.gone.length ? `; ${d.gone.length} had already exited` : ''}.`
                : 'Nothing was suspended.', 'ok');
            this._aiwQuietActive(d.still_suspended);
            if (this._aiw.quiet) this.aiwQuietList();
        },

        // ── #12 Power plan (reversible) ───────────────────────
        async aiwPowerLoad() {
            const el = document.getElementById('aiw-power');
            try {
                const d = await this._aiwGet('/api/power-plan');
                this._aiw.power = d;
                if (d.error) { el.innerHTML = this._aiwNote(`Power plans could not be read: ${esc(d.error)}`, 'warn'); return; }
                const btn = (target, plan, label) => plan
                    ? `<button class="btn btn-primary" onclick="App.aiwPowerSet('${target}')" ${d.active && d.active.guid === plan.guid ? 'disabled' : ''}>⚡ Switch to ${esc(plan.name || label)}</button>`
                    : `<span class="aiw-sub" style="display:inline;">${label}: not available on this machine</span>`;
                el.innerHTML = `<div class="aiw-kv" style="margin-bottom:10px;">
                        <span>Active plan</span><span>${esc(d.active ? d.active.name : 'unknown')} ${d.on_compute_plan ? this._aiwFlag('good', 'compute plan') : ''}</span>
                        <span>Saved to restore</span><span>${d.prior ? esc(d.prior.name) : '—'}</span>
                    </div>
                    <div class="aiw-actions">
                        ${btn('high', d.high, 'High Performance')}
                        ${btn('ultimate', d.ultimate, 'Ultimate Performance')}
                        ${d.prior ? `<button class="btn btn-outline" onclick="App.aiwPowerRestore()">↩ Restore ${esc(d.prior.name)}</button>` : ''}
                    </div>`;
            } catch (e) {
                el.innerHTML = this._aiwNote('Power plans could not be read.', 'warn');
            }
        },

        async aiwPowerSet(target) {
            const plan = this._aiw.power && this._aiw.power[target];
            if (!plan) return;
            if (!confirm(`Switch the power plan to "${plan.name}" for a compute session?\n\n` +
                         `Your current plan (${this._aiw.power.active ? this._aiw.power.active.name : 'unknown'}) is saved and ` +
                         `can be restored with one click or from the Undo log.`)) return;
            const { data: d } = await this._aiwPost('/api/power-plan/set', { target, confirm: true });
            document.getElementById('aiw-power-result').innerHTML =
                this._aiwNote(esc(d.message || 'Done.'), d.status === 'ok' ? 'ok' : (d.status === 'noop' ? '' : 'bad'));
            this.aiwPowerLoad();
        },

        async aiwPowerRestore() {
            const prior = this._aiw.power && this._aiw.power.prior;
            if (!prior || !confirm(`Restore the power plan to "${prior.name}"?`)) return;
            const { data: d } = await this._aiwPost('/api/power-plan/restore', { confirm: true });
            document.getElementById('aiw-power-result').innerHTML =
                this._aiwNote(esc(d.message || 'Done.'), d.status === 'ok' ? 'ok' : 'warn');
            this.aiwPowerLoad();
        },

        // ── #11 Free inactive memory (EmptyWorkingSet) ────────
        async aiwRamList() {
            const btn = document.getElementById('btn-aiw-ram-list');
            const el = document.getElementById('aiw-ram-list');
            this._aiwBusy(btn, true, 'Listing…');
            try {
                const d = await this._aiwGet('/api/ram/processes');
                this._aiw.ram = d;
                document.getElementById('aiw-ram-elev').textContent = d.elevated
                    ? '(running as Administrator)' : '(needs the app to run as Administrator — skipped otherwise)';
                el.innerHTML = this._aiwTable([
                    { label: '', html: r => r.protected
                        ? `<span title="${esc(r.protected_reason)}">🔒</span>`
                        : `<input type="checkbox" class="aiw-ram-pick" value="${esc(r.token)}" onchange="App._aiwRamSel()">` },
                    { label: 'Process', html: r => `${esc(r.name)} <span class="aiw-sub">PID ${r.pid}${r.protected ? ' · ' + esc(r.protected_reason) : ''}</span>` },
                    { label: 'In RAM', num: true, html: r => esc(r.rss_fmt) },
                    { label: 'Uptime', num: true, html: r => esc(r.uptime) },
                ], d.processes, r => r.protected ? 'aiw-muted' : '');
                this._aiwRamSel();
            } catch (e) {
                this.showNotification('Could not list processes', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwRamSel() {
            const btn = document.getElementById('btn-aiw-ram-trim');
            const sb = document.getElementById('aiw-ram-standby');
            if (btn) btn.disabled = !(this._aiwChecked('aiw-ram-pick').length || (sb && sb.checked));
        },

        async aiwRamTrim() {
            const tokens = this._aiwChecked('aiw-ram-pick');
            const standby = document.getElementById('aiw-ram-standby')?.checked;
            const rows = (this._aiw.ram?.processes || []).filter(r => tokens.includes(r.token));
            if (!rows.length && !standby) return;
            if (!confirm(`Free inactive memory?\n\n${rows.map(r => `  • ${r.name} (PID ${r.pid}) — ${r.rss_fmt}`).join('\n')}` +
                         (standby ? '\n  • flush the system standby list' : '') +
                         `\n\nThis is temporary: Windows refills memory as programs need it. Nothing is closed.`)) return;
            const out = document.getElementById('aiw-ram-result');
            const { data: d } = await this._aiwPost('/api/ram/trim', { tokens, confirm: true, standby });
            if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
            const lines = [`✓ ${esc(d.bytes_fmt)} moved out of working sets (temporary).`];
            d.trimmed.forEach(t => lines.push(`${esc(t.name)}: ${esc(t.before_fmt)} → ${esc(t.after_fmt)}`));
            d.refused.forEach(r => lines.push(`✗ ${esc(r.name || r.token)} — ${esc(r.reason)}`));
            d.errors.forEach(r => lines.push(`✗ ${esc(r.name || r.token)} — ${esc(r.message)}`));
            if (d.standby) lines.push(`Standby list: ${esc(d.standby.message)}`);
            out.innerHTML = this._aiwNote(lines.join('<br>'), d.errors.length ? 'warn' : 'ok');
            setTimeout(() => this.aiwRamList(), 800);
        },

        // ── #10 Training runs & checkpoints (Recycle Bin) ─────
        async aiwRunsScan() {
            const roots = this._aiwChecked('aiw-ds-root');
            if (!roots.length) { this.showNotification('Select at least one folder', 'warning'); return; }
            const btn = document.getElementById('btn-aiw-runs-scan');
            const el = document.getElementById('aiw-runs-list');
            this._aiwBusy(btn, true, 'Scanning…');
            el.innerHTML = this._aiwEmpty(`Scanning ${roots.length} folder(s)…`);
            const { status, data } = await this._aiwPost('/api/runs/scan', { roots });
            if (status !== 200) { this._aiwBusy(btn, false); el.innerHTML = this._aiwNote(esc(data.message || 'Refused.'), 'bad'); return; }
            this._aiwPoll('/api/runs/report', d => d.status !== 'scanning', d => {
                this._aiwBusy(btn, false);
                this._aiw.runs = d;
                this.renderAiwRuns();
            });
        },

        renderAiwRuns() {
            const d = this._aiw.runs;
            const el = document.getElementById('aiw-runs-list');
            if (!d) return;
            if (d.status === 'error') { el.innerHTML = this._aiwNote(esc(d.message), 'bad'); return; }
            el.innerHTML = (d.dirs || []).length
                ? this._aiwNote(`${d.dirs.length} run-output folder(s), ${esc(d.total_fmt)} in total. ${esc(d.note)}`) + this._aiwTable([
                    { label: '', html: r => `<input type="checkbox" class="aiw-runs-pick" value="${esc(r.id)}" onchange="App._aiwRunsSel()">` },
                    { label: 'Folder', html: r => `<strong>${esc(r.name)}</strong> <span class="aiw-sub" style="word-break:break-all;">${esc(r.path)}</span>${
                        r.evidence.length ? `<span class="aiw-sub">Contains: ${esc(r.evidence.join(', '))}</span>` : ''}${
                        r.warning ? `<span class="aiw-sub" style="color:var(--accent-yellow);">⚠ ${esc(r.warning)}</span>` : ''}` },
                    { label: 'Size', num: true, html: r => esc(r.bytes_fmt) },
                    { label: 'Last written', num: true, html: r => `${esc(r.newest)}<span class="aiw-sub">${r.age_days != null ? r.age_days + ' days ago' : ''}</span>` },
                    { label: '', html: r => this._revealBtnHtml(r.path, 'Open') },
                ], d.dirs)
                : this._aiwEmpty('No training-output folders found in the chosen folders.');
            this._aiwRunsSel();
        },

        _aiwRunsSel() {
            const btn = document.getElementById('btn-aiw-runs-remove');
            if (btn) btn.disabled = this._aiwChecked('aiw-runs-pick').length === 0;
        },

        async aiwRunsRemove() {
            const ids = this._aiwChecked('aiw-runs-pick');
            const rows = (this._aiw.runs?.dirs || []).filter(r => ids.includes(r.id));
            if (!rows.length) return;
            const warn = rows.filter(r => r.warning).length;
            if (!confirm(`Remove ${rows.length} run-output folder(s)?\n\n${rows.map(r => `  • ${r.path} (${r.bytes_fmt})`).join('\n')}` +
                         (warn ? `\n\n${warn} of them have no ML files inside — make sure they are really training output.` : '') +
                         `\n\nA System Restore point is created first, then they go to the Recycle Bin.`)) return;
            const out = document.getElementById('aiw-runs-result');
            out.innerHTML = this._aiwEmpty('Creating a restore point and removing…');
            const d = await this._aiwRemoveFlow('/api/runs/remove', { ids, confirm: true }, out);
            if (d) {
                const gone = new Set(d.recycled.map(p => p.toLowerCase()));
                this._aiw.runs.dirs = this._aiw.runs.dirs.filter(r => !gone.has(r.path.toLowerCase()));
                this.renderAiwRuns();
            }
        },

        async aiwDatasetsScan() {
            const roots = this._aiwChecked('aiw-ds-root');
            if (!roots.length) { this.showNotification('Select at least one folder', 'warning'); return; }
            const min_mb = parseInt(document.getElementById('aiw-ds-min').value, 10) || 100;
            const btn = document.getElementById('btn-aiw-ds-scan');
            const el = document.getElementById('aiw-ds-list');
            this._aiwBusy(btn, true, 'Scanning…');
            el.innerHTML = this._aiwEmpty(`Scanning ${roots.length} folder(s)…`);
            const { status, data } = await this._aiwPost('/api/datasets/scan', { roots, min_mb });
            if (status !== 200) { this._aiwBusy(btn, false); el.innerHTML = this._aiwNote(esc(data.message || 'Refused.'), 'bad'); return; }
            this._aiwPoll('/api/datasets/report', d => d.status !== 'scanning', d => {
                this._aiwBusy(btn, false);
                if (d.status === 'error') { el.innerHTML = this._aiwNote(esc(d.message), 'bad'); return; }
                el.innerHTML = this._aiwNote(`<strong>${esc(d.headline)}</strong>` +
                        (d.truncated ? `<br>Stopped listing at ${d.files} files.` : ''), d.total_bytes ? 'warn' : 'ok') +
                    (d.groups || []).map(g => `
                        <div class="aiw-section">
                            <div style="display:flex;gap:10px;align-items:center;margin-bottom:6px;">
                                <strong style="font-size:12px;flex:1;word-break:break-all;">${esc(g.folder)}</strong>
                                <span class="mono" style="color:var(--accent-cyan);">${esc(g.bytes_fmt)}</span>
                                ${this._revealBtnHtml(g.folder, 'Open folder')}
                            </div>
                            ${this._aiwTable([
                                { label: 'File', html: f => esc(f.name) },
                                { label: 'Size', num: true, html: f => esc(f.bytes_fmt) },
                                { label: 'Modified', num: true, html: f => esc(f.modified) },
                            ], g.files)}
                        </div>`).join('') +
                    (d.groups && d.groups.length ? `<div class="aiw-sub">To delete one, open <a href="javascript:void(0)" onclick="App.showPage('largefiles')">Large Files</a>, point it at the folder, and remove per file (Recycle Bin).</div>` : '');
            });
        },

        // ── #1 GPU & VRAM monitor (read-only) ─────────────────
        _aiwGpuCard(g) {
            const pct = (g.vram_total && g.vram_used != null) ? Math.round(100 * g.vram_used / g.vram_total) : null;
            const kv = [];
            if (g.vram_used != null) kv.push(['VRAM used', `${esc(g.vram_used_fmt)} of ${esc(g.vram_total_fmt)}`]);
            else kv.push(['VRAM', `${esc(g.vram_total_fmt)}${g.vram_source ? ` <span class="aiw-sub">${esc(g.vram_source)}</span>` : ''}`]);
            if (g.util_percent != null) kv.push(['Utilisation', `${g.util_percent}%`]);
            if (g.temp_c != null) kv.push(['Temperature', `${g.temp_c} °C`]);
            if (g.power_w != null) kv.push(['Power', `${g.power_w} W${g.power_limit_w ? ' / ' + g.power_limit_w + ' W' : ''}`]);
            if (g.driver_version) kv.push(['Driver', esc(g.driver_version) + (g.driver_date ? ` (${esc(g.driver_date)})` : '')]);
            const throttle = (g.throttle_reasons || []).length
                ? `<div style="margin-top:6px;">${g.throttle_reasons.map(t => this._aiwFlag(t.key.includes('thermal') ? 'warn' : 'info', t.label)).join(' ')}</div>` : '';
            return `<div class="aiw-card">
                <div class="aiw-card-title">${esc(g.name)}</div>
                <div>${this._aiwFlag(g.kind === 'discrete' ? 'good' : 'info', g.kind)} ${this._aiwFlag('info', g.vendor.toUpperCase())}</div>
                ${pct != null ? `<div class="aiw-meter"><div style="width:${pct}%"></div></div>` : ''}
                <div class="aiw-kv" style="margin-top:8px;">${kv.map(([k, v]) => `<span>${k}</span><span>${v}</span>`).join('')}</div>
                ${throttle}
                <div class="aiw-sub" style="margin-top:8px;line-height:1.6;">${esc(g.depth)}</div>
            </div>`;
        },

        async aiwGpuRefresh() {
            const btn = document.getElementById('btn-aiw-gpu-refresh');
            this._aiwBusy(btn, true, 'Reading…');
            try {
                const d = await this._aiwGet('/api/gpu/status?processes=1');
                this._aiw.gpu = d;
                this.renderAiwGpu();
            } catch (e) {
                this.showNotification('Could not read GPU state', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        renderAiwGpu() {
            const d = this._aiw.gpu;
            if (!d) return;
            const cards = document.getElementById('aiw-gpu-cards');
            const head = d.cuda_version ? this._aiwNote(`CUDA (driver) ${esc(d.cuda_version)} · read at ${esc(d.collected_at)}`) : '';
            cards.innerHTML = (d.empty_state ? this._aiwNote(esc(d.empty_state), 'warn') : head) +
                (d.gpus.length ? `<div class="aiw-cards">${d.gpus.map(g => this._aiwGpuCard(g)).join('')}</div>` : '');

            const procs = document.getElementById('aiw-gpu-procs');
            const ppv = d.per_process_vram || {};
            const rows = d.processes || [];
            procs.innerHTML = this._aiwNote(esc(ppv.note || ''), ppv.available ? '' : 'warn') + (rows.length
                ? this._aiwTable([
                    { label: 'Process', html: r => `${esc(r.name)} <span class="aiw-sub">PID ${r.pid}${r.ai_label ? ' · ' + esc(r.ai_label) : ''}</span>` },
                    { label: 'VRAM', num: true, html: r => esc(r.vram_fmt) },
                    { label: 'GPU %', num: true, html: r => r.gpu_util == null ? '—' : esc(r.gpu_util) },
                    { label: 'Engines', mono: true, html: r => esc((r.engines || []).join(', ') || '—') },
                    { label: 'Source', mono: true, html: r => esc(r.vram_source) },
                ], rows.slice(0, 60))
                : this._aiwEmpty('No process is using GPU memory right now.'));
        },

        // Shared Recycle-Bin removal flow for #5 / #10. Handles both server
        // gates: no restore point (409 restore_point_failed) and a batch too
        // big for the Recycle Bin (409 needs_permanent) — each needs its own OK.
        async _aiwRemoveFlow(url, body, resultEl) {
            let r = await this._aiwPostGuarded(url, body);
            if (r.status === 409 && r.data.status === 'needs_permanent') {
                if (!confirm(`${r.data.message}\n\nDelete PERMANENTLY instead? This cannot be undone ` +
                             `(the items would have to be downloaded or regenerated again).`)) {
                    resultEl.innerHTML = this._aiwNote('Cancelled — nothing was removed.', 'warn');
                    return null;
                }
                r = await this._aiwPostGuarded(url, { ...body, allow_permanent: true });
            }
            const d = r.data;
            if (d.status !== 'ok') {
                resultEl.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), d.status === 'cancelled' ? 'warn' : 'bad');
                return null;
            }
            const where = d.permanent ? 'permanently deleted' : 'moved to the Recycle Bin';
            const rp = d.restore_point && d.restore_point.created ? 'Restore point created first. ' : '';
            resultEl.innerHTML = this._aiwNote(`✓ ${d.recycled.length} item(s) ${where} — ${esc(d.bytes_fmt)}. ${rp}` +
                (d.blocked.length ? `<br>${d.blocked.length} item(s) were protected and left alone.` : ''), 'ok') +
                `<div id="${resultEl.id}-log"></div>`;
            this.showNotification(`${d.bytes_fmt} ${where}`, 'success');
            if (this.renderActivitySummary) this.renderActivitySummary(`${resultEl.id}-log`);
            return d;
        },

        // ── #5 HuggingFace cache manager ──────────────────────
        async aiwHfScan() {
            const btn = document.getElementById('btn-aiw-hf-scan');
            const el = document.getElementById('aiw-hf-list');
            this._aiwBusy(btn, true, 'Scanning…');
            try {
                const d = await this._aiwGet('/api/hf-cache/scan');
                this._aiw.hf = d;
                if (!d.repos.length) {
                    el.innerHTML = this._aiwEmpty(d.hubs.length ? 'The HuggingFace cache is empty.' : 'No HuggingFace cache found on this machine.');
                    return;
                }
                const rows = [];
                d.repos.forEach(repo => {
                    rows.push({ repo, top: true });
                    if (repo.revisions.length > 1) repo.revisions.forEach(rev => rows.push({ repo, rev }));
                });
                el.innerHTML = this._aiwNote(`${d.repos.length} cached repo(s), ${esc(d.total_fmt)} in total` +
                        (d.older_revision_bytes ? ` · <strong>${esc(d.older_revision_fmt)}</strong> in older revisions` : '') +
                        `<br><span class="aiw-sub">${esc(d.note)}</span>`) +
                    this._aiwTable([
                        { label: '', html: r => `<input type="checkbox" class="aiw-hf-pick" value="${esc(r.repo.path + '|' + (r.top ? '*' : r.rev.revision))}" onchange="App._aiwHfSel()">` },
                        { label: 'Repo / revision', html: r => r.top
                            ? `<strong>${esc(r.repo.name)}</strong> <span class="aiw-sub">${esc(r.repo.kind)} · ${r.repo.revisions.length} revision(s)${r.repo.duplicate_revisions ? ' · duplicate revisions' : ''}</span>`
                            : `<span style="padding-left:18px;" class="mono">↳ ${esc(r.rev.revision.slice(0, 12))}</span> ${r.rev.refs.length ? this._aiwFlag('good', r.rev.refs.join(', ')) : ''} ${r.rev.older_revision ? this._aiwFlag('warn', 'older revision') : ''}` },
                        { label: 'Size', num: true, html: r => esc(r.top ? r.repo.bytes_fmt : r.rev.bytes_fmt) },
                        { label: 'Last used', num: true, html: r => esc(r.top ? r.repo.last_access_str : r.rev.last_access_str) },
                    ], rows, r => r.top ? '' : 'aiw-muted');
                this._aiwHfSel();
            } catch (e) {
                this.showNotification('HuggingFace scan failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwHfSel() {
            const btn = document.getElementById('btn-aiw-hf-remove');
            if (btn) btn.disabled = this._aiwChecked('aiw-hf-pick').length === 0;
        },

        async aiwHfRemove() {
            const ids = this._aiwChecked('aiw-hf-pick');
            if (!ids.length) return;
            const labels = ids.map(id => {
                const [path, rev] = id.split('|');
                const repo = this._aiw.hf.repos.find(r => r.path === path);
                return rev === '*' ? `  • ${repo.name} — all revisions (${repo.bytes_fmt})`
                    : `  • ${repo.name} @ ${rev.slice(0, 12)} (${repo.revisions.find(x => x.revision === rev).bytes_fmt})`;
            });
            if (!confirm(`Remove ${ids.length} item(s) from the HuggingFace cache?\n\n${labels.join('\n')}\n\n` +
                         `A System Restore point is created first, then they go to the Recycle Bin.`)) return;
            const out = document.getElementById('aiw-hf-result');
            out.innerHTML = this._aiwEmpty('Creating a restore point and removing…');
            const d = await this._aiwRemoveFlow('/api/hf-cache/remove', { ids, confirm: true }, out);
            if (d) this.aiwHfScan();
        },

        // ── #6 Ollama model manager (ollama rm) ───────────────
        async aiwOllamaList() {
            const btn = document.getElementById('btn-aiw-ollama-list');
            const el = document.getElementById('aiw-ollama-list');
            this._aiwBusy(btn, true, 'Listing…');
            try {
                const d = await this._aiwGet('/api/ollama/models');
                this._aiw.ollama = d;
                el.innerHTML = this._aiwNote(esc(d.note), d.report_only ? 'warn' : '') + (d.models.length
                    ? this._aiwTable([
                        { label: '', html: m => m.removable ? `<input type="checkbox" class="aiw-ollama-pick" value="${esc(m.name)}" onchange="App._aiwOllamaSel()">` : '' },
                        { label: 'Model', html: m => `${esc(m.name)} ${m.loaded ? this._aiwFlag('good', 'loaded now') : ''} ${m.unused ? this._aiwFlag('warn', 'unused') : ''}` },
                        { label: 'Size', num: true, html: m => esc(m.bytes_fmt) },
                        { label: 'Pulled', num: true, html: m => esc(m.modified || '—') },
                    ], d.models)
                    : this._aiwEmpty(d.present ? 'No models pulled.' : 'Ollama is not installed on this machine.'));
                this._aiwOllamaSel();
            } catch (e) {
                this.showNotification('Could not list Ollama models', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwOllamaSel() {
            const btn = document.getElementById('btn-aiw-ollama-rm');
            if (btn) btn.disabled = this._aiwChecked('aiw-ollama-pick').length === 0;
        },

        async aiwOllamaRemove() {
            const names = this._aiwChecked('aiw-ollama-pick');
            if (!names.length) return;
            const loaded = (this._aiw.ollama?.models || []).filter(m => names.includes(m.name) && m.loaded);
            if (!confirm(`Remove ${names.length} Ollama model(s) with "ollama rm"?\n\n${names.map(n => '  • ' + n).join('\n')}` +
                         (loaded.length ? `\n\n${loaded.length} of them are loaded right now.` : '') +
                         `\n\nThis is permanent; re-download with "ollama pull".`)) return;
            const out = document.getElementById('aiw-ollama-result');
            const { data: d } = await this._aiwPost('/api/ollama/remove', { names, confirm: true });
            if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
            const lines = [];
            if (d.removed.length) lines.push(`✓ Removed: ${d.removed.map(esc).join(', ')}`);
            d.refused.forEach(r => lines.push(`✗ ${esc(r.path)} — ${esc(r.reason)}`));
            d.errors.forEach(r => lines.push(`✗ ${esc(r.path)} — ${esc(r.error)}`));
            out.innerHTML = this._aiwNote(lines.join('<br>'), d.errors.length || d.refused.length ? 'warn' : 'ok');
            if (d.removed.length) this.showNotification(`Removed ${d.removed.length} Ollama model(s)`, 'success');
            this.aiwOllamaList();
        },

        // ── #7 Package caches (tool's own purge) ──────────────
        async aiwPkgScan() {
            const btn = document.getElementById('btn-aiw-pkg-scan');
            const el = document.getElementById('aiw-pkg-list');
            this._aiwBusy(btn, true, 'Scanning…');
            try {
                const d = await this._aiwGet('/api/pkg-cache/scan');
                this._aiw.pkg = d;
                el.innerHTML = this._aiwTable([
                    { label: '', html: c => c.cleanable ? `<input type="checkbox" class="aiw-pkg-pick" value="${esc(c.key)}" onchange="App._aiwPkgSel()">` : '' },
                    { label: 'Cache', html: c => `${esc(c.label)}${c.dirs.map(x => `<span class="aiw-sub">${esc(x)}</span>`).join('')}${c.note ? `<span class="aiw-sub">${esc(c.note)}</span>` : ''}` },
                    { label: 'Size', num: true, html: c => c.present ? esc(c.bytes_fmt) : 'not installed' },
                    { label: 'How it is cleared', mono: true, html: c => esc(c.method || '—') },
                ], d.caches, c => c.present ? '' : 'aiw-muted') +
                    `<div class="aiw-sub" style="margin-top:8px;">Total ${esc(d.total_fmt)} · ${esc(d.note)}</div>`;
                this._aiwPkgSel();
            } catch (e) {
                this.showNotification('Package-cache scan failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwPkgSel() {
            const btn = document.getElementById('btn-aiw-pkg-clean');
            if (btn) btn.disabled = this._aiwChecked('aiw-pkg-pick').length === 0;
        },

        async aiwPkgClean() {
            const keys = this._aiwChecked('aiw-pkg-pick');
            const rows = (this._aiw.pkg?.caches || []).filter(c => keys.includes(c.key));
            if (!rows.length) return;
            if (!confirm(`Clear ${rows.length} package cache(s)?\n\n${rows.map(c => `  • ${c.label} (${c.bytes_fmt}) — ${c.method}`).join('\n')}\n\n` +
                         `Packages are downloaded again the next time they are installed. This can take a few minutes for large caches.`)) return;
            const btn = document.getElementById('btn-aiw-pkg-clean');
            const out = document.getElementById('aiw-pkg-result');
            this._aiwBusy(btn, true, 'Clearing…');
            try {
                const { data: d } = await this._aiwPost('/api/pkg-cache/clean', { keys, confirm: true });
                if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
                const bad = d.results.filter(r => r.status !== 'ok' || (r.errors || []).length);
                out.innerHTML = this._aiwNote(`✓ ${esc(d.bytes_fmt)} freed.<br>` + d.results.map(r =>
                    `${esc(r.label || r.key)}: ${r.status === 'refused' ? esc(r.message) : esc(r.bytes_fmt) + ' via ' + esc(r.method)}${
                        (r.errors || []).length ? ' — ' + esc(r.errors[0].error) : ''}`).join('<br>'), bad.length ? 'warn' : 'ok');
                this.showNotification(`Package caches cleared — ${d.bytes_fmt}`, 'success');
                this.aiwPkgScan();
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #8 Docker reclaimer (scoped prunes) ───────────────
        async aiwDockerScan() {
            const btn = document.getElementById('btn-aiw-docker-scan');
            const el = document.getElementById('aiw-docker-list');
            this._aiwBusy(btn, true, 'Scanning…');
            try {
                const d = await this._aiwGet('/api/docker/report');
                this._aiw.docker = d;
                if (d.report_only) { el.innerHTML = this._aiwNote(esc(d.note), 'warn'); this._aiwDockerSel(); return; }
                el.innerHTML = this._aiwTable([
                    { label: '', html: c => `<input type="checkbox" class="aiw-docker-pick" value="${esc(c.key)}" onchange="App._aiwDockerSel()">` },
                    { label: 'Category', html: c => `${esc(c.label)}<span class="aiw-sub">${esc(c.detail)}</span>${
                        (c.items || []).slice(0, 5).map(i => `<span class="aiw-sub">• ${esc(i)}</span>`).join('')}` },
                    { label: 'Size', num: true, html: c => esc(c.bytes_fmt) },
                    { label: 'Command', mono: true, html: c => esc(c.command) },
                ], d.categories) + `
                    <div class="aiw-note bad" style="margin-top:12px;">
                        <label style="cursor:pointer;"><input type="checkbox" id="aiw-docker-allin" onchange="App._aiwDockerSel()">
                        <strong>Also run <code>${esc(d.system_prune_all.command)}</code></strong> (separate opt-in)</label>
                        <span class="aiw-sub">${esc(d.system_prune_all.warning)}</span>
                    </div>
                    <div class="aiw-sub">${esc(d.note)} Images total ${esc(d.images_total || '—')}, reclaimable ${esc(d.images_reclaimable || '—')}.</div>`;
                this._aiwDockerSel();
            } catch (e) {
                this.showNotification('Docker scan failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwDockerSel() {
            const btn = document.getElementById('btn-aiw-docker-prune');
            const allIn = document.getElementById('aiw-docker-allin');
            if (btn) btn.disabled = !(this._aiwChecked('aiw-docker-pick').length || (allIn && allIn.checked));
        },

        async aiwDockerPrune() {
            const cats = this._aiwChecked('aiw-docker-pick');
            const allIn = document.getElementById('aiw-docker-allin')?.checked;
            const rows = (this._aiw.docker?.categories || []).filter(c => cats.includes(c.key));
            if (!rows.length && !allIn) return;
            const lines = rows.map(c => `  • ${c.label} — ${c.command}`);
            if (!confirm(`Run these Docker prune commands?\n\n${lines.join('\n') || '  (none)'}\n\nPruned items are permanently removed.`)) return;
            if (allIn && !confirm(`ALSO run "docker system prune -a -f"?\n\n${this._aiw.docker.system_prune_all.warning}\n\nThis is the blanket prune. Continue?`)) return;
            if (allIn) cats.push('system_prune_all');
            const btn = document.getElementById('btn-aiw-docker-prune');
            const out = document.getElementById('aiw-docker-result');
            this._aiwBusy(btn, true, 'Pruning…');
            try {
                const { data: d } = await this._aiwPost('/api/docker/prune', { categories: cats, confirm: true, opt_in_system_prune_all: !!allIn });
                if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
                out.innerHTML = this._aiwNote(`✓ ${esc(d.bytes_fmt)} reclaimed.<br>` + d.results.map(r =>
                    `${esc(r.command || r.key)}: ${r.status === 'ok' ? esc(r.bytes_fmt) : '✗ ' + esc(r.message)}`).join('<br>'),
                    d.results.some(r => r.status !== 'ok') ? 'warn' : 'ok');
                this.aiwDockerScan();
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #3 GPU contention (advisory) ──────────────────────
        async aiwContention() {
            const btn = document.getElementById('btn-aiw-contention');
            const el = document.getElementById('aiw-contention');
            this._aiwBusy(btn, true, 'Checking…');
            try {
                const d = await this._aiwGet('/api/gpu/contention');
                const tone = d.compute_present && d.contenders.length ? 'warn' : (d.compute_present ? 'ok' : '');
                const compute = d.compute_processes.length
                    ? `<div class="aiw-sub" style="margin-bottom:8px;">Compute work seen: ${d.compute_processes.map(c => esc(c.name) + ' (' + esc(c.label) + ')').join(', ')}</div>` : '';
                el.innerHTML = this._aiwNote(esc(d.message), tone) + compute + this._aiwTable([
                    { label: 'App', html: r => `${esc(r.name)} <span class="aiw-sub">${r.pids.length} process(es)</span>` },
                    { label: 'Type', html: r => esc(r.category) },
                    { label: 'VRAM', num: true, html: r => esc(r.vram_fmt) },
                    { label: 'GPU %', num: true, html: r => esc(r.gpu_util) },
                ], d.contenders);
            } catch (e) {
                this.showNotification('Contention check failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        // ── #4 Compute caches (allowlisted, permanent) ────────
        async aiwComputeCacheScan() {
            const btn = document.getElementById('btn-aiw-cc-scan');
            const el = document.getElementById('aiw-cc-list');
            this._aiwBusy(btn, true, 'Scanning…');
            try {
                const d = await this._aiwGet('/api/compute-cache/scan');
                this._aiw.cc = d;
                el.innerHTML = this._aiwTable([
                    { label: '', html: r => r.cleanable ? `<input type="checkbox" class="aiw-cc-pick" value="${esc(r.key)}" onchange="App._aiwCcSel()">` : '' },
                    { label: 'Cache', html: r => `${esc(r.label)}<span class="aiw-sub">${esc(r.what)}</span>${
                        r.locations.map(l => `<span class="aiw-sub">${esc(l.path)}</span>`).join('')}` },
                    { label: 'Size', num: true, html: r => r.present ? esc(r.bytes_fmt) : 'not present' },
                ], d.targets) + `<div class="aiw-section" style="margin-top:12px;"><div class="aiw-section-title">Not cleared here</div>${
                    d.reference.map(r => `<div class="aiw-sub" style="margin-bottom:4px;"><strong>${esc(r.label)}:</strong> ${esc(r.note)}</div>`).join('')}</div>`;
                this._aiwCcSel();
            } catch (e) {
                this.showNotification('Compute-cache scan failed', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwCcSel() {
            const btn = document.getElementById('btn-aiw-cc-clean');
            if (btn) btn.disabled = this._aiwChecked('aiw-cc-pick').length === 0;
        },

        async aiwComputeCacheClean() {
            const keys = this._aiwChecked('aiw-cc-pick');
            const rows = (this._aiw.cc?.targets || []).filter(t => keys.includes(t.key));
            if (!rows.length) return;
            if (!confirm(`Permanently clear ${rows.length} compute cache(s)?\n\n${
                rows.map(r => `  • ${r.label} — ${r.bytes_fmt}`).join('\n')}\n\nThey rebuild automatically; the next run that needs them starts slower. Close GPU apps first so no file is in use.`)) return;
            const out = document.getElementById('aiw-cc-result');
            const { data: d } = await this._aiwPost('/api/compute-cache/clean', { keys, confirm: true });
            if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
            const errs = d.results.reduce((n, r) => n + r.errors.length, 0);
            out.innerHTML = this._aiwNote(`✓ ${esc(d.bytes_fmt)} freed. ` +
                d.results.map(r => `${esc(r.label)}: ${esc(r.bytes_fmt)}`).join(' · ') +
                (errs ? `<br>${errs} item(s) were in use and left in place.` : ''), errs ? 'warn' : 'ok');
            this.showNotification(`Compute caches cleared — ${d.bytes_fmt}`, 'success');
            this.aiwComputeCacheScan();
        },

        // ── #2 VRAM reclaimer (confirm-per-process) ───────────
        async aiwVramList() {
            const btn = document.getElementById('btn-aiw-vram-list');
            const el = document.getElementById('aiw-vram-list');
            this._aiwBusy(btn, true, 'Listing…');
            document.getElementById('aiw-vram-result').innerHTML = '';
            try {
                const d = await this._aiwGet('/api/vram/holders');
                this._aiw.vram = d;
                const rows = d.processes || [];
                const amount = d.mode === 'vram' ? 'VRAM' : 'RAM';
                el.innerHTML = this._aiwNote(esc(d.note), d.mode === 'vram' ? '' : 'warn') + (rows.length
                    ? this._aiwTable([
                        { label: '', html: r => r.protected
                            ? `<span title="${esc(r.protected_reason)}">🔒</span>`
                            : `<input type="checkbox" class="aiw-vram-pick" value="${esc(r.token)}" onchange="App._aiwVramSel()">` },
                        { label: 'Process', html: r => `${esc(r.name)} <span class="aiw-sub">PID ${r.pid}${r.ai_label ? ' · ' + esc(r.ai_label) : ''}${r.protected ? ' · protected: ' + esc(r.protected_reason) : ''}</span>` },
                        { label: amount, num: true, html: r => esc(d.mode === 'vram' ? r.vram_fmt : r.rss_fmt) },
                        { label: 'Uptime', num: true, html: r => esc(r.uptime) },
                        { label: 'Flag', html: r => r.likely_stale
                            ? `${this._aiwFlag('warn', 'likely stale')}<span class="aiw-sub">${esc(r.stale_reasons.join('; '))}</span>` : '' },
                    ], rows, r => r.protected ? 'aiw-muted' : '')
                    : this._aiwEmpty(d.mode === 'vram' ? 'No process is holding VRAM.' : 'No AI-tool processes are running.'));
                this._aiwVramSel();
            } catch (e) {
                this.showNotification('Could not list VRAM holders', 'error');
            } finally { this._aiwBusy(btn, false); }
        },

        _aiwVramSel() {
            const n = this._aiwChecked('aiw-vram-pick').length;
            const btn = document.getElementById('btn-aiw-vram-kill');
            if (btn) btn.disabled = n === 0;
        },

        async aiwVramTerminate(elevateTokens) {
            const tokens = elevateTokens || this._aiwChecked('aiw-vram-pick');
            if (!tokens.length) return;
            const rows = (this._aiw.vram?.processes || []).filter(r => tokens.includes(r.token));
            const list = rows.map(r => `  • ${r.name} (PID ${r.pid}) — ${r.vram_fmt !== '—' ? r.vram_fmt + ' VRAM' : r.rss_fmt + ' RAM'}`).join('\n');
            const question = elevateTokens
                ? `Retry as Administrator? Windows will show a UAC prompt for each:\n\n${list}`
                : `Terminate ${rows.length} process(es)?\n\n${list}\n\nAny unsaved work in them is lost. This cannot be undone.`;
            if (!confirm(question)) return;
            const out = document.getElementById('aiw-vram-result');
            const { data: d } = await this._aiwPost('/api/vram/terminate', { tokens, confirm: true, elevate: !!elevateTokens });
            if (d.status !== 'ok') { out.innerHTML = this._aiwNote(esc(d.message || 'Refused.'), 'bad'); return; }
            const lines = [];
            if (d.terminated.length) lines.push(`✓ Terminated: ${d.terminated.map(t => esc(t.name) + ' (PID ' + t.pid + ')').join(', ')}`);
            if (d.elevated.length) lines.push(`⏳ Elevated request sent for: ${d.elevated.map(t => esc(t.name)).join(', ')}`);
            d.refused.forEach(r => lines.push(`✗ ${esc(r.name || r.token)} — ${esc(r.reason)}`));
            d.errors.forEach(r => lines.push(`✗ ${esc(r.name)} — ${esc(r.message)}`));
            d.needs_elevation.forEach(r => lines.push(`🔐 ${esc(r.name)} (PID ${r.pid}) — needs Administrator`));
            out.innerHTML = this._aiwNote(lines.join('<br>'), d.terminated.length ? 'ok' : 'warn');
            if (d.terminated.length) this.showNotification(`Terminated ${d.terminated.length} process(es)`, 'success');
            if (d.needs_elevation.length && !elevateTokens) {
                return this.aiwVramTerminate(d.needs_elevation.map(r => r.token));
            }
            this.refreshLogs && this.refreshLogs();
            setTimeout(() => this.aiwVramList(), 1200);
        },

        async dashGpuRefresh() {
            const body = document.getElementById('dash-gpu-body');
            if (!body) return;
            try {
                const d = await this._aiwGet('/api/gpu/status');
                if (!d.gpus || !d.gpus.length) {
                    body.innerHTML = this._aiwEmpty(esc(d.empty_state || 'No GPU detected.'));
                    return;
                }
                body.innerHTML = `<div class="aiw-cards">${d.gpus.map(g => {
                    const pct = (g.vram_total && g.vram_used != null) ? Math.round(100 * g.vram_used / g.vram_total) : null;
                    const line = g.vram_used != null
                        ? `${esc(g.vram_used_fmt)} / ${esc(g.vram_total_fmt)} VRAM`
                        : `${esc(g.vram_total_fmt)} VRAM · usage not reported`;
                    const extra = [g.util_percent != null ? `${g.util_percent}% busy` : '',
                                   g.temp_c != null ? `${g.temp_c} °C` : ''].filter(Boolean).join(' · ');
                    return `<div class="aiw-card" style="padding:10px 12px;">
                        <div class="aiw-card-title" style="font-size:12px;">${esc(g.name)}</div>
                        ${pct != null ? `<div class="aiw-meter"><div style="width:${pct}%"></div></div>` : ''}
                        <div class="aiw-sub">${line}${extra ? ' · ' + extra : ''}</div>
                    </div>`;
                }).join('')}</div>` + (d.empty_state ? `<div class="aiw-sub" style="margin-top:8px;">${esc(d.empty_state)}</div>` : '');
            } catch (e) {
                body.innerHTML = this._aiwEmpty('GPU state unavailable.');
            }
        },
    });

    // Disk-guard alerts must reach the user on any page, so this one poll is
    // global. It is a cheap read; the first check also catches a watch that
    // was started before a page reload.
    setInterval(() => App._aiwDiskPoll(), 10000);

    // Hook page switches without editing app.js's showPage.
    const baseShowPage = App.showPage;
    App.showPage = function (page) {
        baseShowPage.call(this, page);
        try { this.aiwPageShown(page); } catch (e) { /* never break navigation */ }
    };
})();
