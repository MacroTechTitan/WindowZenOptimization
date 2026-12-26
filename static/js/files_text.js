// v1.7 pages: PDF Viewer, Backup, File Tools, Text Tools. Extends the global
// App object; tables, notes and POST helpers come from ai_workstation.js and
// the file picker / clipboard helpers from toolkit.js.
//
// Copy rule: say what the code does. Backup is a one-way copy, never "sync".
// Text tools run on this PC only.
(function () {
    'use strict';

    const esc = (v) => escapeHtml(v == null ? '' : String(v));
    const el = (id) => document.getElementById(id);
    const onShow = {};

    function add(methods) {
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

    // ── #1 PDF Viewer (Maximus PDF, embedded) ─────────────────
    onShow['tk-pdf'] = function () { this._tkPdfInit(); };
    add({
        async _tkPdfInit() {
            if (this._tkPdfStatus) return;
            const d = this._tkPdfStatus = await this._aiwGet('/api/pdf/status');
            if (!d.available) {
                el('tk-pdf-ready').hidden = true;
                el('tk-pdf-missing').hidden = false;
                el('tk-pdf-missing').innerHTML = this._aiwNote(
                    'The PDF viewer is not installed with this copy of the app, so no PDF can be shown here. ' +
                    `Install Maximus PDF (free) instead: <a href="#" onclick="App.tkPdfVisit('${esc(d.maximus_pdf_url)}'); return false;">${esc(d.maximus_pdf_url)}</a>`, 'warn');
                return;
            }
            const frame = el('tk-pdf-frame');
            if (!frame.getAttribute('src')) frame.src = d.viewer_url;
        },
        async tkPdfOpen() {
            const path = el('tk-pdf-path').value.trim();
            const state = el('tk-pdf-state');
            if (!path) { state.textContent = 'Choose a PDF file first, or use Open inside the viewer.'; return; }
            const { status, data } = await this._aiwPost('/api/pdf/open', { path });
            if (status !== 200) { state.textContent = data.message || 'The PDF could not be opened.'; return; }
            state.textContent = `${data.name}${data.size_fmt ? ', ' + data.size_fmt : ''}`;
            el('tk-pdf-frame').src = data.url;
        },
        async tkPdfVisit(url) {
            const r = await this._aiwPost('/api/pdf/visit', { url });
            if (r.status !== 200) this.showNotification(r.data.message || 'The link could not be opened', 'error');
        },
    });

    // ── #2 Backup (one-way copy) ──────────────────────────────
    onShow['tk-backup'] = function () { this._tkBackupLoad(); };
    add({
        async _tkBackupLoad() {
            const d = await this._aiwGet('/api/backup');
            if (d.saved) {
                if (!el('tk-bk-source').value) el('tk-bk-source').value = d.saved.source;
                if (!el('tk-bk-dest').value) el('tk-bk-dest').value = d.saved.dest;
                el('tk-bk-saved').textContent = `Saved for scheduled backup: ${d.saved.source} → ${d.saved.dest}`;
            }
            if (d.job && d.job.status === 'running') this._tkBackupPoll();
            else if (d.job && d.job.result) this._tkBackupResult(d.job);
        },
        _tkBackupPaths() {
            return { source: el('tk-bk-source').value.trim(), dest: el('tk-bk-dest').value.trim() };
        },
        async tkBackupPreview() {
            const box = el('tk-bk-preview');
            el('tk-bk-job').innerHTML = '';
            box.innerHTML = this._aiwNote('⏳ Checking what would be copied (list only, nothing is copied)…');
            const { status, data: d } = await this._aiwPost('/api/backup/preview', this._tkBackupPaths());
            if (status !== 200) { box.innerHTML = fail(d); return; }
            this._tkBackupPreviewData = d;
            const more = d.files > d.sample.length ? `<div class="aiw-sub">…and ${(d.files - d.sample.length).toLocaleString()} more.</div>` : '';
            box.innerHTML = this._aiwNote(esc(d.message), d.files ? '' : 'ok') +
                (d.sample.length ? this._aiwTable([
                    { label: 'Would be copied', mono: true, html: f => esc(f.path) },
                    { label: 'Size', num: true, html: f => esc(f.bytes_fmt) },
                ], d.sample) + more : '') +
                (d.files ? `<div class="tk-row"><button class="btn btn-primary" onclick="App.tkBackupStart()">Copy ${d.files.toLocaleString()} file(s) now</button>
                    <span class="aiw-sub">Copies only. Nothing is deleted here or at the destination.</span></div>` : '');
        },
        async tkBackupStart() {
            const p = this._tkBackupPreviewData;
            if (!p) return;
            if (!confirm(`Copy ${p.files.toLocaleString()} file(s) (${p.bytes_fmt}) to:\n${p.dest}\n\nThis only copies. Nothing is deleted here or at the destination.`)) return;
            const { status, data } = await this._aiwPost('/api/backup/start',
                { source: p.source, dest: p.dest, preview_id: p.preview_id, confirm: true });
            if (status !== 200) { el('tk-bk-job').innerHTML = fail(data); return; }
            el('tk-bk-preview').innerHTML = '';
            this._tkBackupPreviewData = null;
            this._tkBackupPoll();
        },
        _tkBackupPoll() {
            clearInterval(this._tkBackupTimer);
            const tick = async () => {
                let j;
                try { j = await this._aiwGet('/api/backup/status'); } catch (_) { return; }
                if (j.status === 'running') {
                    const pct = j.expected ? Math.min(100, Math.round(100 * j.done / j.expected)) : null;
                    el('tk-bk-job').innerHTML = this._aiwNote(`⏳ Copying to ${esc(j.dest)}… ${j.done.toLocaleString()}${j.expected ? ' of ' + j.expected.toLocaleString() : ''} file(s)${pct != null ? ` (${pct}%)` : ''}<br><span class="aiw-sub mono">${esc(j.current || '')}</span>`);
                    return;
                }
                clearInterval(this._tkBackupTimer);
                this._tkBackupResult(j);
            };
            this._tkBackupTimer = setInterval(tick, 1000);
            tick();
        },
        _tkBackupResult(j) {
            const r = j.result || {};
            const errs = (r.errors || []).map(e => `${esc(e.path)}: ${esc(e.error)}`).join('<br>');
            el('tk-bk-job').innerHTML = this._aiwNote(
                `<strong>${esc(j.message || '')}</strong>` +
                (r.dest ? `<br>Destination: <span class="mono">${esc(r.dest)}</span>` : '') +
                (r.files != null ? `<br>Copied: ${r.files.toLocaleString()} file(s), ${esc(r.bytes_fmt)} · Skipped (unchanged): ${(r.skipped || 0).toLocaleString()} · Errors: ${r.error_count || 0}` : '') +
                (errs ? `<br>${errs}` : ''), j.status === 'complete' && !r.error_count ? 'ok' : 'warn');
            if (this.refreshLogs) this.refreshLogs();
        },
        async tkBackupSave() {
            const { status, data } = await this._aiwPost('/api/backup/save', this._tkBackupPaths());
            el('tk-bk-saved').textContent = data.message || '';
            this.showNotification(data.message || 'Not saved', status === 200 ? 'success' : 'error');
        },
    });

    // v1.7-sections
})();
