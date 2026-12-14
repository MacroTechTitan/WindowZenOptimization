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

    // ── Shared: Windows file/folder picker ────────────────────
    tkAdd({
        async tkPick(inputId, kind) {
            const r = await this._aiwPost('/api/pick-path', { kind });
            if (r.data.path) el(inputId).value = r.data.path;
            else if (!r.data.available) this.showNotification('The picker needs the desktop window. Type or paste the path instead.', 'info');
        },

        _tkRows(list, what) {
            return list.map(e => `${esc(e.path)}: ${esc(e.error || e.reason)}`).join('<br>') || what || '';
        },
    });

    // ── #2 Malware scan ───────────────────────────────────────
    onShow['tk-malware'] = function () { this.tkMalStatus(); this.tkQuarantineList(); };
    tkAdd({
        async tkMalStatus() {
            const d = await this._aiwGet('/api/malware/status');
            el('tk-mal-scope').textContent = d.scope;
            const ready = d.installed && d.database_ready;
            el('tk-mal-controls').style.display = ready ? '' : 'none';
            el('tk-mal-setup').innerHTML = ready
                ? `<div class="aiw-actions"><span class="aiw-sub">ClamAV ${esc(d.engine_version)} · signatures from ${esc(d.database_date)}${d.database_stale ? ' · <span style="color:var(--accent-yellow);">older than a week, update them before scanning</span>' : ''}</span>
                     <button class="btn btn-outline btn-sm" onclick="App.tkMalUpdate()">Update signatures</button></div>
                   <label class="tk-check"><input type="checkbox" ${d.auto_update ? 'checked' : ''} onchange="App.tkMalAuto(this.checked)"> Update signatures daily while this app is open</label>`
                : `<div class="aiw-note">The scanner is not set up yet. It downloads ClamAV and its signature database from the ClamAV project: about <strong>${esc(d.download_size)}</strong>, one time. After that, scans work offline. A scan uses roughly 1&nbsp;GB of memory while it runs.</div>
                   <div class="aiw-actions"><button class="btn btn-primary" onclick="App.tkMalSetup('${esc(d.download_size)}')">&#x2B07; Set up scanner…</button></div>`;
            this._tkMalJob(d.job);
            if (d.job.status === 'running') this._tkMalWatch();
        },

        _tkMalJob(j) {
            const title = { setup: 'Downloading scanner components', update: 'Updating signatures', scan: 'Scanning' }[j.kind] || '';
            el('tk-mal-job').innerHTML = j.status === 'running'
                ? this._progressHtml(title, j.progress, j.message) +
                  '<div class="aiw-actions"><button class="btn btn-outline btn-sm" onclick="App.tkMalCancel()">Cancel</button></div>'
                : (j.status === 'failed' ? this._aiwNote(esc(j.message), 'bad')
                    : j.status === 'cancelled' ? this._aiwNote('Cancelled.', 'warn') : '');
            if (j.kind === 'scan' && j.status === 'done') this._tkMalFindings(j);
            else if (j.status === 'running') el('tk-mal-result').innerHTML = '';
        },

        _tkMalWatch() {
            return new Promise(done => this._aiwPoll('/api/malware/status', d => {
                this._tkMalJob(d.job);
                return d.job.status !== 'running';
            }, d => { if (d.job.kind !== 'scan') this.tkMalStatus(); done(d.job); }, 900));
        },

        async _tkMalStart(url, body) {
            const r = await this._aiwPost(url, body);
            if (r.status !== 200) { el('tk-mal-job').innerHTML = fail(r.data); return null; }
            const job = await this._tkMalWatch();
            this.showNotification(job.message, job.status === 'done' && !(job.findings || []).length ? 'success' : 'warn');
            return job;
        },

        async tkMalSetup(size) {
            if (!confirm(`Download the ClamAV scanner and its signature database (about ${size})?`)) return;
            await this._tkMalStart('/api/malware/setup', { confirm: true });
        },
        async tkMalUpdate() { await this._tkMalStart('/api/malware/update', {}); },
        async tkMalScan(preset) {
            const path = preset || el('tk-mal-path').value.trim();
            if (!path) { this.showNotification('Choose a file or folder first', 'warn'); return; }
            await this._tkMalStart('/api/malware/scan', { path });
        },
        async tkMalCancel() { await this._aiwPost('/api/malware/cancel', {}); },
        async tkMalAuto(enabled) {
            await this._aiwPost('/api/malware/auto-update', { enabled });
            this.showNotification(`Daily signature updates ${enabled ? 'on' : 'off'}`);
        },

        _tkMalFindings(j) {
            const s = j.summary || {}, f = (j.findings || []).filter(x => x.state === 'found');
            const notes = [];
            if (s.not_scanned) notes.push(`${s.not_scanned} file(s) could not be read (in use, or they need administrator rights)`);
            if (s.unreadable_folders) notes.push(`${s.unreadable_folders} folder(s) could not be opened`);
            if (s.cloud_only) notes.push(`${s.cloud_only} online-only cloud file(s) were skipped so they would not be downloaded`);
            if (s.truncated) notes.push('the folder is very large, so only the first 300,000 files were scanned');
            notes.push('files over 500 MB are not checked in full');
            el('tk-mal-result').innerHTML =
                this._aiwNote(`<strong>${esc(j.message)}</strong><br>${esc(j.target || '')}<br>Note: ${notes.map(esc).join('; ')}.`, (j.findings || []).length ? 'bad' : 'ok') +
                (f.length ? this._aiwTable([
                    { label: '', html: r => `<input type="checkbox" class="tk-mal-pick" value="${esc(r.path)}">` },
                    { label: 'File', mono: true, html: r => esc(r.path) },
                    { label: 'Detection', html: r => esc(r.detection) },
                    { label: 'Size', num: true, html: r => esc(r.size_fmt) },
                ], f) + '<div class="aiw-actions"><button class="btn btn-danger" onclick="App.tkMalQuarantine()">Move selected to quarantine…</button></div>' : '');
        },

        async tkMalQuarantine() {
            const paths = this._aiwChecked('tk-mal-pick');
            if (!paths.length) { this.showNotification('Select at least one file', 'warn'); return; }
            if (!confirm(`Move ${paths.length} file(s) to quarantine?\n\nThey stop being usable where they are. You can restore them from the Quarantine list.`)) return;
            const { data } = await this._aiwPost('/api/malware/quarantine', { paths, confirm: true });
            await this.tkMalStatus();
            el('tk-mal-job').innerHTML = this._aiwNote(esc(data.message) + (data.errors && data.errors.length ? '<br>' + this._tkRows(data.errors) : ''), data.status === 'ok' ? 'ok' : 'bad');
            this.tkQuarantineList();
        },

        async tkQuarantineList() {
            const d = await this._aiwGet('/api/malware/quarantine');
            el('tk-quarantine').innerHTML = this._aiwTable([
                { label: '', html: r => `<input type="checkbox" class="tk-q-pick" value="${esc(r.id)}">` },
                { label: 'Original location', mono: true, html: r => esc(r.path) },
                { label: 'Detection', html: r => esc(r.detection) },
                { label: 'Size', num: true, html: r => esc(r.size_fmt) },
                { label: 'Quarantined', html: r => esc(r.quarantined_at) },
            ], d.items) || this._aiwEmpty('Quarantine is empty.');
        },

        async tkQuarantineAction(action) {
            const ids = this._aiwChecked('tk-q-pick');
            if (!ids.length) { this.showNotification('Select at least one item', 'warn'); return; }
            if (!confirm(action === 'restore'
                ? `Restore ${ids.length} file(s) to where they were?\n\nOnly do this if you trust them: ClamAV flagged them.`
                : `Permanently delete ${ids.length} quarantined file(s)?\n\nThis cannot be undone.`)) return;
            const { data } = await this._aiwPost(`/api/malware/quarantine/${action}`, { ids, confirm: true });
            this.showNotification(data.message, data.status === 'ok' ? 'success' : 'error');
            await this.tkQuarantineList();
        },
    });

    // ── #3 Network toolkit ────────────────────────────────────
    // The former Internet Optimizer page is part of Network now.
    const showAnyPage = App.showPage;
    App.showPage = function (page) { showAnyPage.call(this, page === 'internet' ? 'network' : page); };
    onShow.network = function () {
        if (!this._netDiag) this.netDiagnose();
        if (!this._tkConn) this.tkConnection();
    };
    tkAdd({
        async tkSpeedTest() {
            const box = el('tk-speed');
            const r = await this._aiwPost('/api/net/speed-test', {});
            if (r.status !== 200) { box.innerHTML = fail(r.data); return; }
            await new Promise(done => this._aiwPoll('/api/net/speed-test', d => {
                if (d.status === 'running') box.innerHTML = this._progressHtml('Measuring', d.progress, d.message);
                return d.status !== 'running';
            }, d => {
                const m = d.result;
                box.innerHTML = d.status !== 'done' ? fail(d) : `<div class="aiw-cards">
                    ${[['Download', m.down_mbps, 'Mbps'], ['Upload', m.up_mbps, 'Mbps'], ['Latency', m.ping_ms, 'ms']].map(([k, v, u]) =>
                        `<div class="aiw-card"><div class="aiw-sub">${k}</div><div class="tk-big">${esc(v)} <small>${u}</small></div></div>`).join('')}
                    </div><div class="aiw-sub">Jitter ${esc(m.jitter_ms)} ms · used ${esc(m.data_used)} · measured ${esc(m.measured_at)}</div>${m.unsteady ? this._aiwNote('The test server paused or refused part of this test, so these numbers may be lower than your real speed. Wait a few minutes and measure again.', 'warn') : ''}`;
                this.showNotification(d.status === 'done' ? 'Speed measured' : 'The speed test did not finish', d.status === 'done' ? 'success' : 'error');
                done();
            }, 500));
        },

        async tkConnection() {
            const d = await this._aiwGet('/api/net/connection');
            this._tkConn = true;
            const list = v => v.length ? v.map(esc).join('<br>') : '—';
            el('tk-connection').innerHTML = this._aiwTable([
                { label: 'Adapter', html: r => `${esc(r.name)}<span class="aiw-sub">${esc(r.description)}</span>` },
                { label: 'State', html: r => `${this._aiwFlag(r.connected ? 'good' : 'unknown', r.connected ? 'Connected' : (r.status || 'Unknown'))}<span class="aiw-sub">${esc(r.link)}</span>` },
                { label: 'Local IP', mono: true, html: r => list(r.ipv4.concat(r.ipv6)) },
                { label: 'Gateway', mono: true, html: r => list(r.gateway) },
                { label: 'DNS servers', mono: true, html: r => list(r.dns) },
            ], d.adapters, r => r.connected ? '' : 'aiw-muted') || this._aiwEmpty('Windows did not return any adapter details.');
        },

        async tkPublicIp() {
            const { status, data } = await this._aiwPost('/api/net/public-ip', {});
            el('tk-public-ip').innerHTML = status === 200
                ? this._aiwNote(`Public IP: <strong>${esc(data.ip)}</strong>${data.country ? ` (${esc(data.country)})` : ''}. This is the address websites see.`)
                : fail(data);
        },

        async tkProbe(kind) {
            const box = el('tk-probe');
            const r = await this._aiwPost('/api/net/probe', { kind, host: el('tk-probe-host').value });
            if (r.status !== 200) { box.innerHTML = fail(r.data); return; }
            const draw = d => {
                box.innerHTML = (d.summary ? this._aiwNote(esc(d.summary), d.status === 'done' ? '' : 'warn') : '') + `<div class="tk-pre">${esc(d.output || 'Waiting for the first reply…')}</div>`;
            };
            await new Promise(done => this._aiwPoll('/api/net/probe', d => { draw(d); return d.status !== 'running'; }, () => done(), 700));
        },
        async tkProbeStop() { await this._aiwPost('/api/net/probe', { cancel: true }); },
    });

    // ── #4 Activity monitor ───────────────────────────────────
    onShow['tk-activity'] = function () { this.tkActivity(); this.tkNetActivity(); };
    tkAdd({
        async tkActivity() {
            const d = await this._aiwGet('/api/usage/processes?sort=' + el('tk-act-sort').value);
            el('tk-act-summary').innerHTML = `<div class="aiw-sub" style="margin-bottom:10px;">Memory in use: ${esc(d.memory.used_fmt)} of ${esc(d.memory.total_fmt)} (${esc(d.memory.percent)}%) · All network adapters: ${esc(d.network.down_mbps)} Mbps down, ${esc(d.network.up_mbps)} Mbps up · ${esc(d.count)} processes</div>`;
            this._tkProcs = d.processes;
            el('tk-act-procs').innerHTML = this._aiwTable([
                { label: 'Program', html: r => esc(r.name) },
                { label: 'PID', num: true, html: r => esc(r.pid) },
                { label: 'Memory', num: true, html: r => esc(r.rss_fmt) },
                { label: 'CPU', num: true, html: r => `${esc(r.cpu)}%` },
                { label: '', html: r => r.protected
                    ? `<span class="aiw-sub" title="${esc(r.protected_reason)}">Protected</span>`
                    : `<button class="btn btn-outline btn-sm" onclick="App.tkEndTask('${esc(r.token)}')">End task…</button>` },
            ], d.processes);
        },

        async tkEndTask(token) {
            const p = this._tkProcs.find(x => x.token === token);
            if (!p || !confirm(`End ${p.name} (PID ${p.pid})?\n\nUnsaved work in it is lost. This cannot be undone.`)) return;
            const { data } = await this._aiwPost('/api/usage/end-task', { token, confirm: true });
            const why = (data.refused || []).concat(data.needs_elevation || [], data.errors || []).map(x => x.reason || x.message)[0];
            const ok = (data.terminated || []).length > 0;
            el('tk-act-result').innerHTML = this._aiwNote(esc(ok ? `${p.name} was ended.` : (why || data.message || 'It could not be ended.')), ok ? 'ok' : 'warn');
            this.showNotification(ok ? `${p.name} ended` : `${p.name} was not ended`, ok ? 'success' : 'warn');
            await this.tkActivity();
        },

        async tkNetActivity() {
            const d = await this._aiwGet('/api/usage/network');
            el('tk-act-note').textContent = d.note + (d.limited ? ' Some connections have no owner listed because the app is not running as administrator.' : '');
            el('tk-act-net').innerHTML = this._aiwTable([
                { label: 'Program', html: r => `<details><summary>${esc(r.name)}${r.pid ? ` <span class="aiw-sub" style="display:inline;">PID ${esc(r.pid)}</span>` : ''}</summary>${
                    r.connections.map(c => `<div class="aiw-sub">${esc(c.protocol)} ${esc(c.remote)} port ${esc(c.port)} ${esc(c.state)}</div>`).join('')}</details>` },
                { label: 'Established', num: true, html: r => esc(r.established) },
                { label: 'All connections', num: true, html: r => esc(r.total) },
                { label: 'Remote hosts', num: true, html: r => esc(r.hosts) },
            ], d.processes) || this._aiwEmpty('No program has a connection to another host.');
        },
    });

    // ── #5 Background services and scheduled tasks ────────────
    tkAdd({
        async tkBackground() {
            const d = await this._aiwGet('/api/background/scan');
            this._tkBg = {};
            d.services.concat(d.tasks).forEach(r => { this._tkBg[r.key] = r.display; });
            const pick = { label: '', html: r => r.offer ? `<input type="checkbox" class="tk-bg-pick" value="${esc(r.key)}" aria-label="Select ${esc(r.display)}">` : '' };
            const name = { label: 'Name', html: r => `${esc(r.display)}<span class="aiw-sub">${esc(r.publisher || 'Unknown publisher')}</span>` +
                (r.reason ? `<span class="aiw-sub">Not offered: ${esc(r.reason)}</span>` : '') +
                (r.caution ? `<span class="aiw-sub" style="color:var(--accent-yellow);">${esc(r.caution)}</span>` : '') };
            const muted = r => r.offer ? '' : 'aiw-muted';
            el('tk-bg-disabled').innerHTML = d.disabled.length ? `<div class="aiw-section-title">Disabled by this app</div>` + this._aiwTable([
                { label: 'Item', html: r => esc(r.display) },
                { label: 'Type', html: r => r.kind === 'service' ? 'Service' : 'Scheduled task' },
                { label: 'Changed', html: r => esc(r.changed_at) },
                { label: '', html: r => `<button class="btn btn-outline btn-sm" data-key="${esc(r.key)}" onclick="App.tkBackgroundRestore(this.dataset.key)">Restore</button>` },
            ], d.disabled) : '';
            el('tk-bg-list').innerHTML = (d.elevated ? '' : this._aiwNote('Changing services needs administrator rights, and this app is not running as administrator now.', 'warn')) +
                '<div class="aiw-section-title" style="margin-top:14px;">Services</div>' + (this._aiwTable([pick, name,
                    { label: 'Starts', html: r => esc(r.start) },
                    { label: 'Running', html: r => r.running ? 'Yes' : 'No' },
                    { label: 'Memory', num: true, html: r => esc(r.memory_fmt || '—') },
                ], d.services, muted) || this._aiwEmpty('No services from installed apps were found.')) +
                '<div class="aiw-section-title" style="margin-top:14px;">Scheduled tasks</div>' + (d.tasks_ok ? (this._aiwTable([pick, name,
                    { label: 'Runs', html: r => esc(r.start) },
                    { label: 'Last run', html: r => esc(r.last_run || '—') },
                    { label: 'Next run', html: r => esc(r.next_run || '—') },
                ], d.tasks, muted) || this._aiwEmpty('No tasks from installed apps were found.')) : this._aiwNote('Windows did not return the task list.', 'bad'));
        },

        async _tkBgChange(url, keys) {
            const { data } = await this._aiwPost(url, { keys, confirm: true });
            el('tk-bg-result').innerHTML = this._aiwNote(esc(data.message) + (data.errors && data.errors.length ? '<br>' + this._tkRows(data.errors) : ''), data.status === 'ok' ? 'ok' : 'bad');
            this.showNotification(data.message, data.status === 'ok' ? 'success' : 'error');
            await this.tkBackground();
        },

        async tkBackgroundDisable() {
            const keys = this._aiwChecked('tk-bg-pick');
            if (!keys.length) { this.showNotification('Select at least one item', 'warn'); return; }
            if (!confirm(`Disable ${keys.length} background item(s)?\n\n${keys.map(k => '• ' + this._tkBg[k]).join('\n')}\n\nYou can restore each one here or from the Undo log.`)) return;
            await this._tkBgChange('/api/background/disable', keys);
        },
        async tkBackgroundRestore(key) { await this._tkBgChange('/api/background/restore', [key]); },
    });

    // ── #6 Drive health and retrim ────────────────────────────
    onShow['tk-drives'] = function () { if (!this._tkDrivesLoaded) this.tkDrives(); };
    tkAdd({
        async tkDrives() {
            const d = await this._aiwGet('/api/drives');
            this._tkDrivesLoaded = true;
            const tone = { OK: 'good', Warning: 'warn', Failing: 'fail' };
            el('tk-drives').innerHTML = (d.elevated ? '' : this._aiwNote('Retrim, wear and temperature need administrator rights, and this app is not running as administrator now.', 'warn')) +
                (d.drives.length ? `<div class="aiw-cards">${d.drives.map(r => `<div class="aiw-card">
                    <div class="aiw-card-title">${esc(r.letter)}: ${esc(r.label)} <span class="aiw-sub" style="display:inline;">${esc(r.model)}</span></div>
                    ${r.used_percent == null ? '' : `<div class="aiw-meter"><div style="width:${r.used_percent}%"></div></div>`}
                    <div class="aiw-kv">
                        <span>Free</span><span>${esc(r.free_fmt)} of ${esc(r.size_fmt)}${r.low_space ? ' ' + this._aiwFlag('warn', 'Low') : ''}</span>
                        <span>Type</span><span>${esc(r.type)} ${esc(r.bus)}</span>
                        <span>Health</span><span>${this._aiwFlag(tone[r.health] || 'unknown', r.health)}</span>
                        <span>TRIM</span><span>${esc(r.trim)}</span>
                        ${r.wear_percent == null ? '' : `<span>Wear used</span><span>${esc(r.wear_percent)}%</span>`}
                        ${r.temperature_c == null ? '' : `<span>Temperature</span><span>${esc(r.temperature_c)} °C</span>`}
                        ${r.power_on_hours == null ? '' : `<span>Powered on</span><span>${esc(r.power_on_hours)} hours</span>`}
                    </div>
                    <div class="aiw-actions">
                        ${r.can_retrim ? `<button class="btn btn-primary btn-sm" onclick="App.tkDriveJob('retrim','${esc(r.letter)}')">Run retrim…</button>` : ''}
                        ${r.can_analyze ? `<button class="btn btn-outline btn-sm" onclick="App.tkDriveJob('analyze','${esc(r.letter)}')">Check fragmentation</button>` : ''}
                    </div></div>`).join('')}</div>`
                    : this._aiwEmpty(d.ok ? 'No drives with a letter were found.' : 'Windows did not return drive details.'));
        },

        async tkDriveJob(action, letter) {
            if (action === 'retrim' && !confirm(`Run Windows' own retrim on drive ${letter}:?\n\nNo files are deleted. It can take a few minutes.`)) return;
            const box = el('tk-drives-job');
            const r = await this._aiwPost('/api/drives/job', { action, letters: [letter], confirm: true });
            if (r.status !== 200) { box.innerHTML = fail(r.data); return; }
            await new Promise(done => this._aiwPoll('/api/drives/job', d => {
                if (d.status === 'running') box.innerHTML = this._aiwNote('⏳ ' + esc(d.message));
                return d.status !== 'running';
            }, d => {
                const ok = d.status === 'done' && d.results.every(x => x.ok);
                box.innerHTML = this._aiwNote(d.results.map(x => esc(x.message)).join('<br>') || esc(d.message), ok ? 'ok' : 'bad');
                this.showNotification(ok ? 'Drive task finished' : 'The drive task did not finish', ok ? 'success' : 'error');
                done();
            }, 1000));
        },
    });

    // ── #7 Unused apps and leftovers ──────────────────────────
    tkAdd({
        async tkUnused() {
            const box = el('tk-unused');
            box.innerHTML = this._aiwNote('⏳ Reading the list of installed apps…');
            const d = await this._aiwGet('/api/apps/unused?months=' + encodeURIComponent(el('tk-unused-months').value));
            const flagged = d.apps.filter(a => a.unused);
            box.innerHTML = (flagged.length
                ? this._aiwNote(`<strong>${flagged.length}</strong> app(s) not opened in ${d.months} months or more` + (d.unused_bytes ? `, about <strong>${esc(d.unused_fmt)}</strong> by their own size figures` : '') + '.', 'warn')
                : this._aiwNote(`No app with a record was last opened more than ${d.months} months ago.`, 'ok')) +
                (d.not_recorded ? this._aiwNote(`Windows has no last-opened record for ${d.not_recorded} app(s). They are listed as “not recorded” and are not flagged.`) : '') +
                (this._aiwTable([
                    { label: 'App', html: r => `${esc(r.name)}<span class="aiw-sub">${esc(r.publisher || '')}</span>` },
                    { label: 'Last opened', html: r => r.last_used ? `${esc(r.last_used)}${r.source === 'running now' ? ' (running now)' : ''}` + (r.unused ? ' ' + this._aiwFlag('warn', `${r.months} months`) : '') : 'Not recorded' },
                    { label: 'Installed', html: r => esc(r.install_date || '—') },
                    { label: 'Size', num: true, html: r => esc(r.size_fmt || '—') },
                ], d.apps) || this._aiwEmpty('No installed apps were found.'));
        },

        async tkLeftovers() {
            const box = el('tk-left-list');
            el('tk-left-result').innerHTML = '';
            const r = await this._aiwPost('/api/leftovers/scan', {});
            if (r.status !== 200) { box.innerHTML = fail(r.data); return; }
            box.innerHTML = this._aiwNote('⏳ Looking for leftovers…');
            await new Promise(done => this._aiwPoll('/api/leftovers/report', d => d.status !== 'scanning', d => { this._tkLeft(d); done(); }, 1000));
        },

        _tkLeft(d) {
            el('tk-left-list').innerHTML = d.status !== 'complete' ? fail(d) :
                (d.notes || []).map(n => this._aiwNote(esc(n), 'warn')).join('') + (d.items.length
                    ? this._aiwNote(`${d.items.length} item(s), ${esc(d.total_fmt)}`) + this._aiwTable([
                        { label: '', html: r => `<input type="checkbox" class="tk-left-pick" value="${esc(r.path)}" aria-label="Select ${esc(r.path)}">` },
                        { label: 'Item', html: r => `<span class="tk-path">${esc(r.path)}</span><span class="aiw-sub">${esc(r.reason)}</span>` },
                        { label: 'Type', html: r => esc(r.category) },
                        { label: 'Last change', html: r => esc(r.last_change) },
                        { label: 'Size', num: true, html: r => esc(r.bytes_fmt) },
                    ], d.items)
                    : this._aiwEmpty('No leftovers were found.'));
        },

        async tkLeftoversRemove() {
            const ids = this._aiwChecked('tk-left-pick');
            if (!ids.length) { this.showNotification('Select at least one item', 'warn'); return; }
            if (!confirm(`Move ${ids.length} item(s) to the Recycle Bin?\n\n${ids.slice(0, 12).join('\n')}${ids.length > 12 ? `\n…and ${ids.length - 12} more` : ''}`)) return;
            const d = await this._aiwRemoveFlow('/api/leftovers/remove', { ids, confirm: true }, el('tk-left-result'));
            if (d) this._tkLeft(await this._aiwGet('/api/leftovers/report'));
        },
    });

    // ── #8 Useful free tools ──────────────────────────────────
    onShow['tk-tools'] = function () { this.tkTools(); };
    tkAdd({
        async tkTools() {
            const { tools } = await this._aiwGet('/api/useful-tools');
            const groups = {};
            tools.forEach(t => { (groups[t.category || 'Other'] = groups[t.category || 'Other'] || []).push(t); });
            el('tk-tools').innerHTML = Object.entries(groups).map(([name, list]) =>
                `<div class="aiw-section-title" style="margin-top:14px;">${esc(name)}</div>` + this._aiwTable([
                    { label: 'Tool', html: t => `<strong>${esc(t.name)}</strong><span class="aiw-sub">${esc(t.url)}</span>` },
                    { label: 'What it does', html: t => esc(t.what) },
                    { label: '', html: t => `<button class="btn btn-outline btn-sm" data-url="${esc(t.url)}" onclick="App.tkOpenLink(this.dataset.url)">Open</button>` },
                ], list)).join('') || this._aiwEmpty('The tool list could not be read.');
        },
        async tkOpenLink(url) {
            const r = await this._aiwPost('/api/promos/open', { url });
            if (r.status !== 200) this.showNotification(r.data.message || 'The link could not be opened', 'error');
        },
    });

    // ── #9 Utilities and audit log ────────────────────────────
    onShow['tk-utilities'] = function () { this._tkNotesLoad(); this._tkBin(); };
    onShow['tk-audit'] = function () { this.tkAudit(); };
    tkAdd({
        async tkCopy(text, done) {
            if (!text) { this.showNotification('There is nothing to copy yet', 'warn'); return; }
            try { await navigator.clipboard.writeText(text); } catch (_) {
                const t = document.createElement('textarea');
                t.value = text; document.body.appendChild(t); t.select();
                const ok = document.execCommand('copy'); t.remove();
                if (!ok) { this.showNotification('Copying was blocked. Select the text and press Ctrl+C.', 'error'); return; }
            }
            this.showNotification(done || 'Copied', 'success');
        },

        // Editing stays off until the saved notes are loaded, so a failed load
        // can never be saved over the real file.
        async _tkNotesLoad() {
            if (this._tkNotesReady) return;
            const box = el('tk-notes'), state = el('tk-notes-state');
            try {
                const d = await this._aiwGet('/api/notes');
                box.value = this._tkNotesSaved = d.text;
                box.disabled = false;
                this._tkNotesReady = true;
                box.oninput = () => {
                    state.textContent = 'Not saved yet';
                    clearTimeout(this._tkNotesTimer);
                    this._tkNotesTimer = setTimeout(() => this.tkNotesSave(), 800);
                };
            } catch (e) { state.textContent = 'Your notes could not be loaded.'; }
        },
        async tkNotesSave() {
            if (!this._tkNotesReady) return;
            clearTimeout(this._tkNotesTimer);
            const text = el('tk-notes').value, state = el('tk-notes-state');
            let r;
            try { r = await this._aiwPost('/api/notes', { text }); } catch (_) { r = { status: 0, data: {} }; }
            state.textContent = r.status !== 200 ? (r.data.message || 'Not saved') : el('tk-notes').value === text ? 'Saved' : 'Not saved yet';
        },

        async tkChecksum() {
            const box = el('tk-sum-result');
            box.innerHTML = this._aiwNote('⏳ Calculating…');
            const path = el('tk-sum-path').value.trim();
            const { data: d, status } = await this._aiwPost('/api/util/checksum', { path, text: path ? '' : el('tk-sum-text').value, expected: el('tk-sum-expected').value });
            if (status !== 200) { box.innerHTML = fail(d); return; }
            box.innerHTML = (d.compare ? this._aiwNote(`<strong>${d.compare.match ? '✓' : '✗'} ${esc(d.compare.message)}</strong>`, d.compare.match ? 'ok' : 'bad') : '') +
                `<div class="aiw-sub">${esc(d.what)}, ${esc(d.size_fmt)}</div>` +
                `<pre class="tk-pre">MD5      ${esc(d.sums.md5)}\nSHA-1    ${esc(d.sums.sha1)}\nSHA-256  ${esc(d.sums.sha256)}</pre>`;
        },

        async tkPassword() {
            const { data: d, status } = await this._aiwPost('/api/util/password', { length: Number(el('tk-pw-length').value), sets: this._aiwChecked('tk-pw-set') });
            if (status !== 200) { this.showNotification(d.message, 'error'); return; }
            el('tk-pw').value = d.password;
        },

        async _tkBin() {
            const d = await this._aiwGet('/api/util/recycle-bin');
            this._tkBinInfo = d;
            el('tk-bin').innerHTML = this._aiwNote(d.items ? `${d.items.toLocaleString()} item(s), <strong>${esc(d.bytes_fmt)}</strong>, across all drives.` : 'The Recycle Bin is empty.');
        },
        async tkBinEmpty() {
            await this._tkBin();
            const b = this._tkBinInfo;
            if (!b.items) { this.showNotification('The Recycle Bin is already empty', 'info'); return; }
            if (!confirm(`Permanently delete ${b.items} item(s) (${b.bytes_fmt}) in the Recycle Bin on all drives?\n\nThis cannot be undone.`)) return;
            const { data: d } = await this._aiwPost('/api/util/recycle-bin/empty', { confirm: true });
            await this._tkBin();
            el('tk-bin').innerHTML += this._aiwNote(esc(d.message), d.status === 'ok' ? 'ok' : 'bad');
            this.showNotification(d.message, d.status === 'ok' ? 'success' : 'error');
        },

        async tkSpecs() {
            const { text } = await this._aiwGet('/api/util/specs');
            el('tk-specs').hidden = false;
            el('tk-specs').textContent = text;
            await this.tkCopy(text, 'System specs copied');
        },

        _tkAuditQuery() {
            const q = new URLSearchParams({ q: el('tk-audit-q').value, kind: el('tk-audit-kind').value });
            const days = Number(el('tk-audit-days').value);
            if (days) {
                const t = new Date(); t.setDate(t.getDate() - days + 1);
                q.set('since', `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}`);
            }
            return q.toString();
        },
        tkAuditSoon() { clearTimeout(this._tkAuditTimer); this._tkAuditTimer = setTimeout(() => this.tkAudit(), 250); },
        async tkAudit() {
            const d = await this._aiwGet('/api/audit?' + this._tkAuditQuery());
            const kinds = { operation: 'Operation', change: 'Change', activity: 'Activity' };
            el('tk-audit').innerHTML = (d.total > d.rows.length ? this._aiwNote(`Showing the newest ${d.rows.length} of ${d.total}. An export includes all of them.`) : '') +
                (d.rows.length ? this._aiwTable([
                    { label: 'Time', mono: true, html: r => esc(r.time) },
                    { label: 'Type', html: r => esc(kinds[r.kind] || r.kind) },
                    { label: 'What', html: r => `${esc(r.what)}${r.detail ? `<span class="aiw-sub">${esc(r.detail)}</span>` : ''}` },
                    { label: 'Result', html: r => esc(r.status) },
                ], d.rows) : this._aiwEmpty('Nothing recorded for this filter.'));
        },
        tkAuditExport(format) {
            const a = document.createElement('a');
            a.href = `/api/audit/export?format=${format}&${this._tkAuditQuery()}`;
            document.body.appendChild(a); a.click(); a.remove();
        },
        async tkAuditClear() {
            if (!confirm('Delete the whole audit log?\n\nThis cannot be undone. Export it first if you want a copy.')) return;
            await this._aiwPost('/api/audit/clear', { confirm: true });
            await this.tkAudit();
        },
    });

    // ── #10 Startup Manager ───────────────────────────────────
    tkAdd({
        async refreshStartupItems() {
            const boxes = ['startup-items-list', 'speedup-startup-list'].map(el).filter(Boolean);
            let html;
            try {
                const d = await this._aiwGet('/api/startup-items');
                html = this._tkStartup(d.items || []);
            } catch (e) { html = this._aiwNote('Startup items could not be read.', 'bad'); }
            boxes.forEach(b => { b.innerHTML = html; });
        },

        _tkStartup(items) {
            const tone = { High: 'fail', Medium: 'warn', Low: 'good' };
            const table = list => this._aiwTable([
                { label: 'Program', html: r => `${esc(r.display)}<span class="aiw-sub">${esc(r.publisher || 'Unknown publisher')}</span><span class="aiw-sub tk-path">${esc(r.path)}</span>` +
                    `<span class="aiw-sub">${esc(r.needs_admin && !r.system ? 'Requires administrator rights' : r.recommendation || '')}</span>` +
                    (r.caution ? `<span class="aiw-sub" style="color:var(--accent-yellow);">${esc(r.caution)}</span>` : '') },
                { label: 'Source', html: r => esc(r.source || r.hive) },
                { label: 'Impact', html: r => tone[r.impact] ? this._aiwFlag(tone[r.impact], r.impact) : esc(r.impact) },
                { label: 'Starts', html: r => r.can_toggle ? `<label class="toggle"><input type="checkbox" ${r.enabled ? 'checked' : ''} data-name="${esc(r.name)}" data-hive="${esc(r.hive)}" aria-label="Start ${esc(r.display)} with Windows" onchange="App.toggleStartupItem(this)"><span class="toggle-slider"></span></label>` : (r.enabled ? 'On' : 'Off') },
            ], list, r => r.system ? 'aiw-muted' : '');
            const own = items.filter(r => !r.system), sys = items.filter(r => r.system);
            return (items.some(r => r.impact !== 'Not measured') ? '' : this._aiwNote('Impact is Windows’ own measurement from the last start. It is not available now; reading it needs administrator rights.')) +
                (own.length ? table(own) : this._aiwEmpty('No startup programs you would need to manage were found.')) +
                (sys.length ? `<details style="margin-top:12px;"><summary class="aiw-section-title">System and protected items (${sys.length})</summary>${table(sys)}</details>` : '');
        },

        async toggleStartupItem(input) {
            const { name, hive } = input.dataset, enabled = input.checked;
            input.disabled = true;
            let r;
            try { r = await this._aiwPost('/api/startup-items/toggle', { name, hive, enabled }); } catch (_) { r = { status: 0, data: {} }; }
            if (r.status !== 200) {
                input.checked = !enabled; input.disabled = false;
                this.showNotification(r.data.message || 'The change was not made', 'error');
                return;
            }
            this.showNotification(`“${name}” will ${enabled ? 'start' : 'no longer start'} with Windows`, 'success');
            this.refreshUndoLog();
            await this.refreshStartupItems();
        },
    });

    // ── #12 Privacy cleaner ───────────────────────────────────
    tkAdd({
        async tkPrivacy() {
            const d = await this._aiwGet('/api/privacy/scan');
            this._tkPriv = {};
            const groups = {};
            d.items.forEach(i => { this._tkPriv[i.id] = i; (groups[i.group] = groups[i.group] || []).push(i); });
            el('tk-privacy').innerHTML = Object.entries(groups).map(([name, list]) =>
                `<div class="aiw-section-title" style="margin-top:14px;">${esc(name)}</div>` +
                (list.some(i => i.running) ? this._aiwNote(`${esc(name)} is running. Cookies and history are left alone until you close it, and cache files in use are skipped. This app will not close it for you.`, 'warn') : '') +
                this._aiwTable([
                    { label: '', html: i => `<input type="checkbox" class="tk-priv-pick" value="${esc(i.id)}" aria-label="${esc(name + ' ' + i.label)}" ${i.running && i.must_close ? 'disabled' : ''}>` },
                    { label: 'What', html: i => `${esc(i.label)}<span class="aiw-sub">${esc(i.note)}</span>` },
                    { label: 'Amount', num: true, html: i => esc(i.amount || '—') },
                ], list)).join('') || this._aiwEmpty('Nothing to show.');
        },

        async tkPrivacyClear() {
            const ids = this._aiwChecked('tk-priv-pick');
            if (!ids.length) { this.showNotification('Select at least one item', 'warn'); return; }
            const names = ids.map(i => `• ${this._tkPriv[i].group}: ${this._tkPriv[i].label}`).join('\n');
            const signOut = ids.some(i => i.endsWith(':cookies')) ? '\n\nClearing cookies signs you out of websites.' : '';
            if (!confirm(`Permanently clear these?\n\n${names}${signOut}\n\nThis cannot be undone.`)) return;
            const box = el('tk-privacy-result');
            box.innerHTML = this._aiwNote('⏳ Creating a restore point, then clearing…');
            const { data: d } = await this._aiwPostGuarded('/api/privacy/clear', { ids, confirm: true });
            if (d.status !== 'ok') { box.innerHTML = this._aiwNote(esc(d.message || 'Nothing was cleared.'), 'warn'); return; }
            box.innerHTML = this._aiwNote(`<strong>${esc(d.message)}</strong>` + d.rows.map(r => `<br>${esc(r.label)}: ${r.error ? esc(r.error) : r.count ? 'cleared' : 'nothing to clear'}` +
                (r.skipped && !r.error ? ` (${r.skipped} file(s) in use were skipped)` : '')).join(''), d.rows.some(r => r.error) ? 'warn' : 'ok');
            await this.tkPrivacy();
            await this.showCleanupResult('tk-privacy-result');
        },
    });

    // ── #13 Power and thermal ─────────────────────────────────
    onShow['tk-power'] = function () { this.tkPower(); };
    tkAdd({
        async tkPower() { await Promise.all([this._tkPlans(), this._tkBattery(), this._tkThermal()]); },

        async _tkPlans() {
            const d = await this._aiwGet('/api/power-plan');
            this._tkPower = d;
            el('tk-power').innerHTML = d.error ? this._aiwNote(`Power plans could not be read: ${esc(d.error)}`, 'bad') :
                this._aiwTable([
                    { label: 'Plan', html: p => esc(p.name || p.guid) + (p.active ? ' ' + this._aiwFlag('good', 'Active') : '') },
                    { label: '', html: p => p.active ? '' : `<button class="btn btn-outline btn-sm" data-guid="${esc(p.guid)}" onclick="App.tkPlanSet(this.dataset.guid)">Use this plan</button>` },
                ], d.plans) + (d.prior ? `<div class="aiw-actions"><button class="btn btn-primary" onclick="App.tkPlanRestore()">↩ Back to ${esc(d.prior.name)}</button></div>` : '');
        },
        async tkPlanSet(guid) {
            const plan = this._tkPower.plans.find(p => p.guid === guid);
            if (!confirm(`Switch to the “${plan.name}” power plan?\n\nYour current plan is saved, and you can switch back here.`)) return;
            await this._tkPlanDone('/api/power-plan/set', { guid, confirm: true });
        },
        async tkPlanRestore() { await this._tkPlanDone('/api/power-plan/restore', { confirm: true }); },
        async _tkPlanDone(url, body) {
            const { data: d } = await this._aiwPost(url, body);
            el('tk-power-result').innerHTML = this._aiwNote(esc(d.message), d.status === 'error' ? 'bad' : 'ok');
            await this._tkPlans();
        },

        async _tkBattery() {
            const d = await this._aiwGet('/api/battery');
            el('tk-battery-panel').hidden = !d.present;
            if (!d.present) return;
            const mwh = v => v == null ? 'Not reported' : `${Number(v).toLocaleString()} mWh`;
            el('tk-battery').innerHTML = `<div class="aiw-cards">${d.batteries.map(b => `<div class="aiw-card">
                <div class="aiw-card-title">${esc(b.name)} <span class="aiw-sub" style="display:inline;">${esc(b.manufacturer)} ${esc(b.chemistry)}</span></div>
                <div class="aiw-kv">
                    <span>Capacity when new</span><span>${mwh(b.design_mwh)}</span>
                    <span>Full charge now</span><span>${mwh(b.full_mwh)}</span>
                    <span>Wear</span><span>${b.wear_percent == null ? 'Not reported' : `${esc(b.wear_percent)}%`}</span>
                    <span>Charge cycles</span><span>${b.cycles == null ? 'Not reported' : esc(b.cycles)}</span>
                </div></div>`).join('')}</div>` + (d.usage.length ? `<div class="aiw-section-title" style="margin-top:14px;">Recent use</div>` + this._aiwTable([
                    { label: 'Time', mono: true, html: u => esc(u.time) },
                    { label: 'State', html: u => esc(u.state) },
                    { label: 'Power', html: u => esc(u.source) },
                    { label: 'Charge', num: true, html: u => `${esc(u.charge_percent)}%` },
                ], d.usage) : '');
        },
        async tkBatteryOpen() {
            const r = await this._aiwPost('/api/battery/open', {});
            if (r.status !== 200) this.showNotification(r.data.message, 'error');
        },

        async _tkThermal() {
            const box = el('tk-thermal');
            box.innerHTML = this._aiwNote('⏳ Reading sensors…');
            const d = await this._aiwGet('/api/thermal');
            box.innerHTML = (d.cpu.temps.length
                ? this._aiwTable([
                    { label: 'CPU sensor', html: t => `${esc(t.name)}<span class="aiw-sub">${esc(t.source)}</span>` },
                    { label: 'Temperature', num: true, html: t => `${esc(t.c)} °C` },
                ], d.cpu.temps)
                : this._aiwNote('CPU temperature sensors are not available on this system.')) +
                `<div class="aiw-kv" style="margin-top:10px;"><span>CPU limit</span><span>${esc(d.cpu.limit_text)}</span>` +
                d.gpus.map(g => `<span>${esc(g.name)}</span><span>${esc(g.text)}</span>`).join('') + '</div>' +
                `<div class="aiw-sub" style="margin-top:8px;">${esc(d.note)}</div>`;
        },
    });

    // ── #14 Scheduled maintenance ─────────────────────────────
    onShow.maintenance = function () { this.tkSched(); };
    tkAdd({
        _tkDays: ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'],

        async tkSched() {
            const d = await this._aiwGet('/api/schedule');
            this._tkSchedule = d;
            const on = d.scheduled, off = d.unavailable ? 'disabled' : '';
            const opt = (v, label, sel) => `<option value="${esc(v)}" ${String(v) === String(sel) ? 'selected' : ''}>${esc(label)}</option>`;
            el('tk-sched').innerHTML =
                (!d.known ? this._aiwNote('Windows did not report its scheduled tasks, so this may be out of date.', 'warn') : '') +
                (d.unavailable ? this._aiwNote(esc(d.unavailable), 'warn') : '') +
                `<div class="aiw-kv">
                    <span>Status</span><span>${on ? (d.enabled ? this._aiwFlag('good', 'On') : 'Switched off in Task Scheduler') : 'Off'}</span>
                    ${on ? `<span>Next run</span><span>${esc(d.next || 'Not planned')}</span>
                    <span>Last run</span><span>${d.last ? esc(d.last) + (d.last_ok ? '' : ' (did not finish cleanly; see the audit log)') : 'Not yet'}</span>` : ''}
                </div>
                <div style="margin:12px 0;">${d.choices.map(c => `<label class="tk-check" style="display:block;margin:6px 0;">
                    <input type="checkbox" class="tk-sched-pick" value="${esc(c.id)}" ${on && d.actions.includes(c.id) ? 'checked' : ''} ${off}> ${esc(c.label)}
                    <span class="aiw-sub">${esc(c.note)}</span></label>`).join('')}</div>
                <div class="tk-row">
                    <select id="tk-sched-freq" class="tk-select" aria-label="How often" onchange="App.tkSchedDays()" ${off}>
                        ${opt('weekly', 'Every week', d.frequency)}${opt('monthly', 'Every month', d.frequency)}</select>
                    <select id="tk-sched-day" class="tk-select" aria-label="Day" ${off}></select>
                    <input id="tk-sched-time" class="tk-input" type="time" aria-label="Time" value="${esc(d.time || '12:00')}" style="max-width:140px;" ${off}>
                    <button class="btn btn-primary" onclick="App.tkSchedSave()" ${off}>${on ? 'Save changes' : 'Create schedule'}</button>
                    ${on ? '<button class="btn btn-outline" onclick="App.tkSchedRemove()">Remove schedule</button>' : ''}
                </div>`;
            this.tkSchedDays(d.day);
        },
        tkSchedDays(day) {
            const monthly = el('tk-sched-freq').value === 'monthly';
            const list = monthly ? Array.from({ length: 28 }, (_, i) => [i + 1, `Day ${i + 1}`]) : this._tkDays.map(x => [x, x]);
            el('tk-sched-day').innerHTML = list.map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
            if (day && list.some(([v]) => String(v) === String(day))) el('tk-sched-day').value = day;
        },
        async tkSchedSave() {
            const actions = this._aiwChecked('tk-sched-pick');
            if (!actions.length) { this.showNotification('Choose at least one action', 'warn'); return; }
            const names = this._tkSchedule.choices.filter(c => actions.includes(c.id)).map(c => '• ' + c.label).join('\n');
            const warn = actions.includes('bin') ? '\n\nEach run empties the Recycle Bin for good. Files in it cannot be restored afterwards.' : '';
            if (!confirm(`Run these automatically?\n\n${names}${warn}\n\nYou can remove the schedule here at any time.`)) return;
            await this._tkSchedDone('/api/schedule/set', { actions, frequency: el('tk-sched-freq').value,
                day: el('tk-sched-day').value, time: el('tk-sched-time').value, confirm: true });
        },
        async tkSchedRemove() {
            if (confirm('Remove the maintenance schedule?')) await this._tkSchedDone('/api/schedule/remove', { confirm: true });
        },
        async _tkSchedDone(url, body) {
            const { data: d } = await this._aiwPost(url, body);
            el('tk-sched-result').innerHTML = this._aiwNote(esc(d.message), d.status === 'ok' ? 'ok' : 'bad');
            await this.tkSched();
        },
    });

    // [v1.5 features append above this line]
})();
