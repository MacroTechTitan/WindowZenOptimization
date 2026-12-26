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

    // v1.7-sections
})();
