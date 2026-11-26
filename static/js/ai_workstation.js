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
            if (r.status === 409 && r.data.status === 'restore_point_failed') {
                if (!confirm(`A System Restore point could not be created:\n\n${r.data.message}\n\n` +
                             `Nothing was removed. Continue WITHOUT a restore point? ` +
                             `Items still go to the Recycle Bin.`)) {
                    return { status: 499, data: { status: 'cancelled', message: 'Cancelled — nothing was removed.' } };
                }
                r = await this._aiwPost(url, { ...body, proceed_without_restore_point: true });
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

    // Hook page switches without editing app.js's showPage.
    const baseShowPage = App.showPage;
    App.showPage = function (page) {
        baseShowPage.call(this, page);
        try { this.aiwPageShown(page); } catch (e) { /* never break navigation */ }
    };
})();
