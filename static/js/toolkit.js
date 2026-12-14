// v1.5 pages. Extends the global App object from app.js; tables, notes and
// POST helpers come from ai_workstation.js.
//
// Copy rule: say what the code does (clean, reclaim, measure, check, report,
// tune, disable, scan). Nothing here makes a PC or a connection faster.
//
// tkAdd() also registers each async action with the shared Interact layer, so
// every button shows a busy state and cannot be pressed twice.
(function () {
    'use strict';

    const esc = (v) => escapeHtml(v == null ? '' : String(v));
    const fmt = (b) => (b == null ? '—' : App.formatBytes(b));
    const el = (id) => document.getElementById(id);
    const onShow = {};          // page name -> function run when it opens

    function tkAdd(methods) {
        Object.assign(App, methods);
        for (const name of Object.keys(methods)) {
            const fn = methods[name];
            if (!name.startsWith('_') && typeof fn === 'function' && fn.constructor.name === 'AsyncFunction') {
                Interact.wrap(App, name);
            }
        }
    }

    const baseShowPage = App.showPage;
    App.showPage = function (page) {
        baseShowPage.call(this, page);
        try { if (onShow[page]) onShow[page].call(this); } catch (e) { /* never break navigation */ }
    };

    const fail = (d) => App._aiwNote(esc((d && d.message) || 'Something went wrong.'), 'bad');

    // ── #1 Updates ────────────────────────────────────────────
    tkAdd({
        _update: null,

        async checkForUpdates() {
            const label = el('update-status-label');
            label.textContent = 'Checking…';
            label.style.color = 'var(--accent-cyan)';
            let d;
            try { d = await this._aiwGet('/api/updates/check'); }
            catch (e) { d = { state: 'check_failed', error: 'The check could not run.' }; }
            this._renderUpdate(d);
        },

        _renderUpdate(d) {
            this._update = d;
            const label = el('update-status-label'), out = el('update-output');
            if (!label || !out) return;
            const states = {
                up_to_date: ['Up to date', 'var(--accent-green)'],
                update_available: [`Update available: v${d.latest}`, 'var(--accent-cyan)'],
                check_failed: ['Check failed', 'var(--accent-red)'],
            };
            const [text, color] = states[d.state] || states.check_failed;
            label.textContent = text;
            label.style.color = color;
            if (d.state === 'up_to_date') { out.innerHTML = this._aiwNote(`v${esc(d.current)} is the latest version.`, 'ok'); return; }
            if (d.state !== 'update_available') { out.innerHTML = this._aiwNote(esc(d.error || 'The check failed.'), 'bad'); return; }
            out.innerHTML = `
                <div class="aiw-section-title">Update available: v${esc(d.latest)}${d.published ? ` · released ${esc(d.published)}` : ''}</div>
                <div class="tk-pre" style="max-height:220px;">${esc(d.notes || 'No release notes were published.')}</div>
                <div class="aiw-actions">
                    ${d.asset ? `<button class="btn btn-primary" id="update-download-btn" onclick="App.downloadUpdate()">&#x2B07; Download (${esc(d.size_fmt)})</button>`
                              : this._aiwNote('This release has no installer attached yet.', 'warn')}
                    <button class="btn btn-outline" onclick="App.remindUpdateLater()">Remind me later</button>
                    <a href="javascript:void(0)" onclick="App.openExternal(App._update.url)">Open release page</a>
                </div>
                <div id="update-progress"></div>`;
        },

        async downloadUpdate() {
            const r = await this._aiwPost('/api/updates/download', {});
            const box = el('update-progress');
            if (r.status !== 200) { box.innerHTML = fail(r.data); return; }
            const btn = el('update-download-btn');
            if (btn) btn.disabled = true;
            await new Promise(done => this._aiwPoll('/api/updates/status', d => {
                if (d.status === 'downloading' || d.status === 'verifying') {
                    box.innerHTML = this._progressHtml(d.status === 'verifying' ? 'Verifying signature' : 'Downloading', d.progress, d.message);
                    return false;
                }
                return true;
            }, d => { this._renderDownloaded(d); done(); }, 700));
        },

        _renderDownloaded(d) {
            const box = el('update-progress');
            if (d.status !== 'ready') { box.innerHTML = fail(d); this.showNotification('The update was not accepted', 'error'); return; }
            box.innerHTML = this._aiwNote(`✓ ${esc(d.message)}<br>Certificate ${esc(d.signature.thumbprint)}`, 'ok') +
                `<div class="aiw-actions"><button class="btn btn-primary" onclick="App.installUpdate()">Open the installer…</button></div>`;
            this.showNotification('Update downloaded and verified');
        },

        async installUpdate() {
            if (!confirm('Open the verified installer now?\n\nThis app closes so its files can be replaced. Follow the installer to finish.')) return;
            const r = await this._aiwPost('/api/updates/install', { confirm: true });
            el('update-progress').innerHTML = r.status === 200
                ? this._aiwNote(esc(r.data.message) + (r.data.closing ? ' This app is closing.' : ' Close this app before continuing.'), 'ok')
                : fail(r.data);
        },

        async remindUpdateLater() {
            if (!this._update) return;
            await this._aiwPost('/api/updates/remind', { version: this._update.latest });
            el('tk-update-banner').style.display = 'none';
            this.showNotification('OK, reminding you in 3 days', 'info');
        },

        openUpdates() {
            this.showPage('settings');
            if (this._update) this._renderUpdate(this._update);
            el('tk-updates').scrollIntoView({ block: 'center' });
        },

        // Once per launch. Only an available update says anything.
        _updateOnLaunch() {
            this._aiwGet('/api/updates/check').then(d => {
                this._renderUpdate(d);
                if (d.state !== 'update_available' || d.remind_later) return;
                const b = el('tk-update-banner');
                b.style.display = '';
                b.innerHTML = `<span>Update available: <strong>v${esc(d.latest)}</strong> (you have v${esc(d.current)})</span>
                    <button class="btn btn-primary btn-sm" onclick="App.openUpdates()">View update</button>
                    <button class="btn btn-outline btn-sm" onclick="App.remindUpdateLater()">Remind me later</button>`;
            }).catch(() => {});
        },
    });
    document.addEventListener('DOMContentLoaded', () => setTimeout(() => App._updateOnLaunch(), 4000));

    // [v1.5 features append above this line]
})();
