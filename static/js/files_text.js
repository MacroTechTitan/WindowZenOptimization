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

    // ── #3 File Tools ─────────────────────────────────────────
    onShow['tk-files'] = function () { this._tkRenameUndoInfo(); };
    add({
        // (a) Batch renamer
        _tkRenameRules() {
            const rules = {
                find: el('tk-rn-find').value, replace: el('tk-rn-replace').value,
                match_case: el('tk-rn-matchcase').checked, strip: el('tk-rn-strip').value,
                prefix: el('tk-rn-prefix').value, suffix: el('tk-rn-suffix').value, case: el('tk-rn-case').value,
            };
            if (el('tk-rn-num').checked) {
                rules.number = { position: el('tk-rn-numpos').value, start: Number(el('tk-rn-start').value),
                                 pad: Number(el('tk-rn-pad').value), sep: '_' };
            }
            return rules;
        },
        async tkRenamePreview() {
            const box = el('tk-rn-result');
            const { status, data: d } = await this._aiwPost('/api/ftools/rename/preview', {
                folder: el('tk-rn-folder').value.trim(), rules: this._tkRenameRules(),
                include_hidden: el('tk-rn-hidden').checked, collisions: el('tk-rn-coll').value });
            if (status !== 200) { box.innerHTML = fail(d); return; }
            this._tkRenamePlan = d;
            const c = d.counts;
            const rows = d.rows.filter(r => r.status !== 'unchanged');
            box.innerHTML = this._aiwNote(`${c.rename} file(s) will be renamed, ${c.unchanged} keep their name, ${c.skip} skipped.` +
                    (d.hidden_skipped ? ` ${d.hidden_skipped} hidden/system file(s) left alone.` : '') + ' Nothing has been renamed yet.') +
                this._aiwTable([
                    { label: 'Now', mono: true, html: r => esc(r.old) },
                    { label: 'Will be', mono: true, html: r => r.status === 'skip' ? '<span class="aiw-sub">—</span>' : esc(r.new) },
                    { label: '', html: r => r.status === 'skip' ? this._aiwFlag('warn', 'skipped: ' + r.note) : (r.note ? esc(r.note) : '') },
                ], rows.slice(0, 500)) +
                (rows.length > 500 ? `<div class="aiw-sub">…and ${rows.length - 500} more.</div>` : '') +
                (c.rename ? `<div class="tk-row"><button class="btn btn-primary" onclick="App.tkRenameApply()">Rename ${c.rename} file(s)</button></div>` : '');
        },
        async tkRenameApply() {
            const p = this._tkRenamePlan;
            if (!p || !confirm(`Rename ${p.counts.rename} file(s) in\n${p.folder}?\n\nExisting files are never overwritten. You can undo this afterwards.`)) return;
            const { status, data } = await this._aiwPost('/api/ftools/rename/apply', { plan_id: p.plan_id, confirm: true });
            this._tkRenamePlan = null;
            el('tk-rn-result').innerHTML = this._aiwNote(esc(data.message) + (data.errors && data.errors.length ? '<br>' + this._tkRows(data.errors) : ''), status === 200 && !(data.errors || []).length ? 'ok' : 'warn');
            this._tkRenameUndoInfo();
        },
        async _tkRenameUndoInfo() {
            const { undo } = await this._aiwGet('/api/ftools/rename/undo');
            this._tkUndo = undo;
            const b = el('tk-rn-undo-btn');
            b.hidden = !undo;
            if (undo) b.title = `${undo.count} file(s) in ${undo.folder} at ${undo.at}`;
        },
        async tkRenameUndo() {
            const u = this._tkUndo;
            if (!u || !confirm(`Put back the original names of ${u.count} file(s) in\n${u.folder}\n(renamed ${u.at})?`)) return;
            const { status, data } = await this._aiwPost('/api/ftools/rename/undo', { id: u.id, confirm: true });
            el('tk-rn-result').innerHTML = this._aiwNote(esc(data.message) + (data.errors && data.errors.length ? '<br>' + this._tkRows(data.errors) : ''), status === 200 ? 'ok' : 'bad');
            this._tkRenameUndoInfo();
        },

        // (b) What's taking space — report only
        async tkUsageScan() {
            const box = el('tk-du-result');
            const { status, data } = await this._aiwPost('/api/ftools/usage/scan', { path: el('tk-du-path').value.trim() });
            if (status !== 200) { box.innerHTML = fail(data); return; }
            clearInterval(this._tkDuTimer);
            const tick = async () => {
                const j = await this._aiwGet('/api/ftools/usage/status');
                if (j.status === 'running') { box.innerHTML = this._aiwNote(`⏳ Measuring ${esc(j.root)}… ${(j.files || 0).toLocaleString()} files so far`); return; }
                clearInterval(this._tkDuTimer);
                if (j.status !== 'complete') { box.innerHTML = fail(j); return; }
                this._tkUsageShow(null, j);
            };
            this._tkDuTimer = setInterval(tick, 1000);
            tick();
        },
        async tkUsageOpen(path) { this._tkUsageShow(path); },
        async _tkUsageShow(path, job) {
            const box = el('tk-du-result');
            const r = await fetch('/api/ftools/usage/node' + (path ? '?path=' + encodeURIComponent(path) : ''));
            const n = await r.json();
            if (!r.ok) { box.innerHTML = fail(n); return; }
            const rows = n.children.slice();
            if (n.files_here) rows.push({ name: '(files directly in this folder)', bytes: n.files_here, bytes_fmt: n.files_here_fmt, files: null, deeper: false });
            rows.sort((a, b) => b.bytes - a.bytes);
            const max = Math.max(1, ...rows.map(c => c.bytes));
            const bar = c => `<div class="tk-du-bar"><span style="width:${Math.max(0.5, 100 * c.bytes / max).toFixed(1)}%"></span></div>`;
            box.innerHTML =
                `<div class="tk-row">${n.parent ? `<button class="btn btn-outline btn-sm" data-p="${esc(n.parent)}" onclick="App.tkUsageOpen(this.dataset.p)">↑ Up</button>` : ''}
                 <strong class="mono">${esc(n.path)}</strong><span class="aiw-sub">${esc(n.bytes_fmt)} in ${n.files.toLocaleString()} file(s)</span></div>` +
                (job && job.unreadable ? this._aiwNote(`${job.unreadable.toLocaleString()} item(s) could not be read (access denied or in use) and are not counted.`, 'warn') : '') +
                this._aiwTable([
                    { label: 'Folder', html: c => c.deeper ? `<a href="#" data-p="${esc(c.path)}" onclick="App.tkUsageOpen(this.dataset.p); return false;">${esc(c.name)}</a>` : esc(c.name) },
                    { label: 'Size', num: true, html: c => esc(c.bytes_fmt) },
                    { label: '', html: c => bar(c) },
                    { label: 'Share', num: true, html: c => n.bytes ? (100 * c.bytes / n.bytes).toFixed(1) + '%' : '' },
                ], rows) +
                (n.more_children ? `<div class="aiw-sub">${n.more_children} smaller folder(s) not listed.</div>` : '');
        },

        // (c) Empty folders
        async tkEmptyScan() {
            const box = el('tk-ef-result');
            box.innerHTML = this._aiwNote('⏳ Searching…');
            const { status, data: d } = await this._aiwPost('/api/ftools/empty/scan', { path: el('tk-ef-path').value.trim() });
            if (status !== 200) { box.innerHTML = fail(d); return; }
            if (!d.items.length) { box.innerHTML = this._aiwNote('No empty folders found.', 'ok'); return; }
            box.innerHTML = this._aiwNote(`${d.items.length} empty folder(s) found. Nothing has been removed.`) +
                this._aiwTable([
                    { label: '', html: i => i.removable ? `<input type="checkbox" class="tk-ef-pick" value="${esc(i.path)}">` : '' },
                    { label: 'Empty folder', mono: true, html: i => esc(i.path) },
                    { label: '', html: i => !i.removable ? this._aiwFlag('warn', i.reason) : (i.has_bin ? '' : this._aiwFlag('warn', 'no Recycle Bin on this drive')) },
                ], d.items) +
                `<div class="tk-row"><button class="btn btn-danger" onclick="App.tkEmptyRemove()">Remove selected&hellip;</button></div>`;
        },
        async tkEmptyRemove(opts) {
            opts = opts || {};
            const paths = opts.paths || this._aiwChecked('tk-ef-pick');
            if (!paths.length) { this.showNotification('Select at least one folder', 'warn'); return; }
            if (!opts.again && !confirm(`Remove ${paths.length} empty folder(s)?\n\nThey go to the Recycle Bin. A System Restore point is made first.`)) return;
            const body = { paths, confirm: true, proceed_without_restore_point: !!opts.noRp, allow_permanent: !!opts.permanent };
            const { status, data: d } = await this._aiwPost('/api/ftools/empty/remove', body);
            const box = el('tk-ef-result');
            if (status === 409 && d.status === 'needs_permanent') {
                if (confirm(`${d.message}\n\nRemove them PERMANENTLY? Only folders that are still completely empty are removed.`)) {
                    return this.tkEmptyRemove({ ...opts, paths, again: true, permanent: true });
                }
                return;
            }
            if (status === 409 && d.status === 'restore_point_failed') {
                box.innerHTML = this._aiwNote(`Nothing was removed. <button class="btn btn-outline btn-sm" onclick="App.tkEmptyRemoveNoRp()">Continue without a restore point</button>`, 'warn') + '<div id="tk-ef-rp"></div>';
                this._rpHelp('tk-ef-rp', () => this.tkEmptyRemove({ ...opts, paths, again: true }), d);
                this._tkEfPending = { ...opts, paths, again: true };
                return;
            }
            box.innerHTML = this._aiwNote(esc(d.message) + ((d.errors || []).length ? '<br>' + this._tkRows(d.errors) : '') +
                ((d.blocked || []).length ? '<br>' + this._tkRows(d.blocked) : ''), status === 200 ? 'ok' : 'bad');
            if (this.refreshLogs) this.refreshLogs();
        },
        async tkEmptyRemoveNoRp() {
            const p = this._tkEfPending;
            if (!p) return;
            this._tkEfPending = null;
            return this.tkEmptyRemove({ ...p, noRp: true });
        },

        // (d) Secure shredder
        async tkShredCheck() {
            const box = el('tk-sh-result');
            const { status, data: d } = await this._aiwPost('/api/ftools/shred/check', { path: el('tk-sh-path').value.trim() });
            if (status !== 200) { box.innerHTML = fail(d); return; }
            this._tkShred = d;
            box.innerHTML = this._aiwNote(
                `<strong>${esc(d.warning)}</strong><br>File: <span class="mono">${esc(d.path)}</span> (${esc(d.size_fmt)})` +
                `<br><span class="aiw-sub">${esc(d.note)}</span>` +
                `<div class="tk-row"><input id="tk-sh-confirm" class="tk-input" style="max-width:320px;" placeholder="Type the file name to confirm" aria-label="Type the file name to confirm">` +
                `<button class="btn btn-danger" onclick="App.tkShred()">Shred permanently</button>` +
                `<button class="btn btn-outline" onclick="document.getElementById('tk-sh-result').innerHTML=''">Cancel</button></div>`, 'bad');
        },
        async tkShred() {
            const s = this._tkShred;
            if (!s) return;
            const typed = el('tk-sh-confirm').value;
            if (typed !== s.name) { this.showNotification(`Type the exact file name: ${s.name}`, 'warn'); return; }
            if (!confirm(`${s.warning}\n\nShred ${s.name}?`)) return;
            const { status, data } = await this._aiwPost('/api/ftools/shred', { path: s.path, confirm: true, confirm_name: typed });
            this._tkShred = null;
            el('tk-sh-result').innerHTML = this._aiwNote(esc(data.message), status === 200 ? 'ok' : 'bad');
            if (status === 200) el('tk-sh-path').value = '';
            if (this.refreshLogs) this.refreshLogs();
        },
    });

    // ── #4 Text Tools (runs on this PC only) ─────────────────
    const TEXT_HELP = {
        email: 'Removes quoted replies, signatures and extra blank lines, and rejoins hard-wrapped lines.',
        combine: 'Merges lists, removes duplicates (ignoring case) and drops addresses that are not valid. Add each list or CSV, then Run.',
        case: 'Sentence and Title case also lower-case names and acronyms; check the result.',
        dedupe: 'Keeps the first copy of each line, in order. Blank lines are kept.',
        replace: 'Count matches first, then Run to replace them all.',
        split: 'Shows the columns, or extracts one column. Rows with a different number of columns are reported, not guessed.',
    };
    onShow['tk-text'] = function () { this.tkTextTool(); };
    add({
        _tkSources: [],
        tkTextTool() {
            const tool = el('tk-tx-tool').value;
            document.querySelectorAll('.tk-tx-opts').forEach(d => { d.hidden = d.dataset.tool !== tool; });
            el('tk-tx-help').textContent = TEXT_HELP[tool] || '';
        },
        async tkTextLoad() {
            const { status, data } = await this._aiwPost('/api/text/load', { path: el('tk-tx-path').value.trim() });
            if (status !== 200) { this.showNotification(data.message, 'error'); return; }
            el('tk-tx-in').value = data.text;
            this._tkTextLoadedName = data.name;
            this.showNotification(`Opened ${data.name}`, 'success');
        },
        tkTextAddSource() {
            const text = el('tk-tx-in').value;
            if (!text.trim()) { this.showNotification('Paste a list or open a file first', 'warn'); return; }
            this._tkSources.push({ name: this._tkTextLoadedName || `Pasted list ${this._tkSources.length + 1}`, text });
            this._tkTextLoadedName = null;
            el('tk-tx-in').value = '';
            this._tkTextSources();
        },
        tkTextRemoveSource(i) { this._tkSources.splice(i, 1); this._tkTextSources(); },
        _tkTextSources() {
            el('tk-tx-sources').innerHTML = this._tkSources.length
                ? this._tkSources.map((s, i) => `${esc(s.name)} (${s.text.split('\n').filter(l => l.trim()).length} lines) <a href="#" onclick="App.tkTextRemoveSource(${i}); return false;">remove</a>`).join('<br>')
                : 'No lists added yet. The text in the box above is used if you Run now.';
        },
        async tkTextCount() {
            const { status, data } = await this._aiwPost('/api/text/find-replace', {
                text: el('tk-tx-in').value, find: el('tk-tx-find').value, regex: el('tk-tx-regex').checked,
                ignore_case: el('tk-tx-ricase').checked, apply: false });
            el('tk-tx-summary').innerHTML = status === 200 ? this._aiwNote(`${data.matches.toLocaleString()} match(es). Nothing replaced yet.`) : fail(data);
        },
        async tkTextRun() {
            const tool = el('tk-tx-tool').value, text = el('tk-tx-in').value;
            const radio = document.querySelector('input[name="tk-tx-case"]:checked');
            const calls = {
                email: ['/api/text/email-clean', { text, strip_quotes: el('tk-tx-quotes').checked, strip_signature: el('tk-tx-sig').checked, join_wrapped: el('tk-tx-wrap').checked }],
                combine: ['/api/text/combine', { sources: this._tkSources.length ? this._tkSources : [{ name: 'Pasted list', text }], keep_name: el('tk-tx-keepname').checked }],
                case: ['/api/text/case', { text, mode: radio ? radio.value : 'upper' }],
                dedupe: ['/api/text/dedupe', { text, trim: el('tk-tx-trim').checked, ignore_case: el('tk-tx-icase').checked }],
                replace: ['/api/text/find-replace', { text, find: el('tk-tx-find').value, replace: el('tk-tx-repl').value, regex: el('tk-tx-regex').checked, ignore_case: el('tk-tx-ricase').checked, apply: true }],
                split: ['/api/text/split', { text, delimiter: el('tk-tx-delim').value, column: el('tk-tx-col').value.trim(), header: el('tk-tx-header').checked }],
            };
            const [url, body] = calls[tool];
            const { status, data: d } = await this._aiwPost(url, body);
            const sum = el('tk-tx-summary');
            if (status !== 200) { sum.innerHTML = fail(d); return; }
            let out = d.result == null ? '' : d.result, note = '';
            if (tool === 'email') {
                const s = d.stats;
                note = `Removed ${s.quoted_lines} quoted line(s)${s.reply_chain_removed ? ' (reply chain)' : ''}` +
                    `${s.signature_removed ? ', the signature' : ''}${s.footer_lines ? `, ${s.footer_lines} "Sent from" line(s)` : ''}; rejoined ${s.lines_joined} wrapped line(s).`;
            } else if (tool === 'combine') {
                const s = d.summary;
                out = d.csv;
                note = `In: ${s.total_in.toLocaleString()} · Duplicates removed: ${s.duplicates_removed.toLocaleString()} · Invalid dropped: ${s.invalid_dropped.toLocaleString()} · Out: <strong>${s.total_out.toLocaleString()}</strong>` +
                    (s.rows_without_email ? ` · ${s.rows_without_email} row(s) had no address` : '') +
                    (d.invalid.length ? `<br>Not valid: <span class="mono">${d.invalid.slice(0, 20).map(esc).join(', ')}${d.invalid.length > 20 ? '…' : ''}</span>` : '') +
                    (d.notes.length ? '<br>' + d.notes.map(esc).join('<br>') : '');
                this._tkTextSaveName = 'combined-emails.csv';
            } else if (tool === 'dedupe') {
                note = `Removed ${d.removed.toLocaleString()} duplicate line(s); ${d.kept.toLocaleString()} unique line(s) kept.`;
            } else if (tool === 'replace') {
                note = `Replaced ${d.matches.toLocaleString()} match(es).`;
            } else if (tool === 'split') {
                note = `${d.row_count.toLocaleString()} row(s), up to ${d.columns} column(s).` +
                    (d.ragged_count ? ` ${d.ragged_count} row(s) have a different number of columns (rows ${d.ragged_rows.slice(0, 10).join(', ')}${d.ragged_count > 10 ? '…' : ''}).` : '') +
                    (d.column ? ` Extracted column ${d.column}${d.missing ? `; ${d.missing} row(s) did not have it` : ''}.` : '');
                if (!d.column) {
                    out = d.rows.map(r => r.join('\t')).join('\n');
                    const cols = Array.from({ length: d.columns }, (_, i) => ({ label: String(i + 1), mono: true, html: r => esc(r[i] == null ? '' : r[i]) }));
                    note += this._aiwTable(cols, d.rows.slice(0, 50)) + (d.row_count > 50 ? '<div class="aiw-sub">First 50 rows shown.</div>' : '');
                }
            }
            if (tool !== 'combine') this._tkTextSaveName = tool === 'split' && !d.column ? 'columns.tsv' : 'result.txt';
            sum.innerHTML = note ? this._aiwNote(note, 'ok') : '';
            el('tk-tx-out').value = out;
        },
        tkTextReuse() {
            const out = el('tk-tx-out').value;
            if (!out) { this.showNotification('There is no result yet', 'warn'); return; }
            el('tk-tx-in').value = out;
        },
        async tkTextSave() {
            const text = el('tk-tx-out').value;
            if (!text) { this.showNotification('There is no result to save yet', 'warn'); return; }
            const filename = this._tkTextSaveName || 'result.txt';
            const { status, data } = await this._aiwPost('/api/text/save', { text, filename });
            if (status !== 200) { this.showNotification(data.message, 'error'); return; }
            if (data.saved) { this.showNotification(`Saved to ${data.path}`, 'success'); return; }
            if (data.available) return;                     // the user cancelled the Save dialog
            const a = document.createElement('a');          // browser: a local download of the same text
            a.href = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
            a.download = filename;
            document.body.appendChild(a); a.click(); a.remove();
            setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        },
    });

    // ── #5a System Protection helper (shared by every restore-point gate) ──
    // Turns protection ON or restarts elevated; there is no "turn off".
    const RP_TITLES = {
        protection_off: 'System Protection is off',
        not_admin: 'WindowZen is not running as administrator',
        recent_exists: 'A recent restore point already covers this',
        policy: 'System Restore is turned off by a policy',
        unknown: 'Windows did not make a restore point',
    };
    add({
        // Render the specific reason + fix buttons into #targetId. ``retry``
        // re-runs the original action once protection has been turned on.
        async _rpHelp(targetId, retry, data) {
            const box = el(targetId);
            if (!box) return;
            this._rpRetry = retry || null;
            let d = data && data.diagnosis;
            if (!d) { try { d = await this._aiwGet('/api/system-protection/status'); } catch (_) { return; } }
            const msg = (data && data.message) || d.message;
            const buttons = [
                d.can_enable ? `<button class="btn btn-primary btn-sm" onclick="App.spEnable()">Turn on System Protection</button>` : '',
                d.can_relaunch ? `<button class="btn btn-outline btn-sm" onclick="App.spRelaunch()">Restart WindowZen as administrator</button>` : '',
            ].join(' ');
            box.innerHTML = this._aiwNote(`<strong>${esc(RP_TITLES[d.reason] || RP_TITLES.unknown)}.</strong> ${esc(msg)}` +
                (buttons.trim() ? `<div class="tk-row">${buttons}</div>` : ''), d.reason === 'recent_exists' ? 'ok' : 'warn');
        },
        async _spEnableCall() {
            const { status, data } = await this._aiwPost('/api/system-protection/enable', { confirm: true });
            this.showNotification(data.message || 'System Protection was not changed', data.status === 'ok' ? 'success' : data.status === 'declined' ? 'info' : 'error');
            return status === 200 && data.status === 'ok';
        },
        async _spRelaunchCall() {
            const { data } = await this._aiwPost('/api/system-protection/relaunch-admin', { confirm: true });
            this.showNotification(data.message || 'WindowZen did not restart', data.status === 'ok' ? 'success' : data.status === 'declined' ? 'info' : 'error');
            return data.status === 'ok';
        },
        async spEnable() {
            if (!confirm('Turn on System Protection for the Windows drive?\n\nWindows will ask for administrator permission. ' +
                         'This only turns protection on; WindowZen never turns it off or deletes restore points.')) return;
            if (await this._spEnableCall() && this._rpRetry) {
                const retry = this._rpRetry;
                this._rpRetry = null;
                retry();
            }
        },
        async spRelaunch() {
            if (!confirm('Restart WindowZen as administrator?\n\nWindows will ask for permission. WindowZen closes and opens again; ' +
                         'run the action again afterwards. Nothing has been changed yet.')) return;
            await this._spRelaunchCall();
        },
        // Dialog-style gates (no panel to render into): 'retry' | 'continue' | 'cancel'.
        async _rpResolve(data) {
            let d = data.diagnosis;
            if (!d) { try { d = await this._aiwGet('/api/system-protection/status'); } catch (_) { d = {}; } }
            const msg = data.message || d.message || '';
            const head = `A System Restore point could not be created.\n\n${msg}\n\n`;
            if (d.can_enable && confirm(head + `Turn on System Protection for ${d.drive} now? Windows will ask for administrator permission.`)) {
                if (await this._spEnableCall()) return 'retry';
            } else if (!d.can_enable && d.can_relaunch && confirm(head + 'Restart WindowZen as administrator now? Nothing has been changed yet.')) {
                await this._spRelaunchCall();
                return 'cancel';
            }
            return confirm(head + 'Nothing was changed. Continue WITHOUT a restore point?') ? 'continue' : 'cancel';
        },
    });

    // v1.7-sections
})();
