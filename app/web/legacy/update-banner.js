// The dashboard's "devbox vX.Y.Z is available" banner, from GET /api/updates.
// describe() is pure; in a page the banner fills #update and refreshes on focus and every minute.
(function (root) {
  const safeUrl = (u) => (typeof u === 'string' && /^https:\/\//i.test(u) ? u : '');
  const DISMISSED = 'devbox.update.dismissed';
  const QUIET = 7 * 24 * 3600 * 1000;  // how long "Later" also covers newer patches of that minor

  const minor = (v) => String(v).split('.').slice(0, 2).join('.');

  // True when the "Later" record STORED hides VERSION at NOW. Every merge ships a patch release,
  // so "Later" on X.Y.Z keeps later X.Y patches quiet for a week; a new minor, or any release once
  // the week is over, shows again. A record from before this is a bare version and hides only it.
  function dismissedFor(stored, version, now) {
    if (!stored || !version) return false;
    let rec;
    try { rec = JSON.parse(stored); } catch (e) { rec = null; }
    if (!rec || typeof rec !== 'object') return stored === version;
    if (rec.version === version) return true;
    return minor(rec.version) === minor(version) && now - Number(rec.at) < QUIET;
  }

  // The command groups a Docker install chooses from; native and Kubernetes have one or none.
  function commandGroups(how) {
    if (!how) return [];
    const groups = [['', how.commands], ['Work profile (Docker Desktop), from ~/devbox-work', how.work_profile],
      ['From a checkout', how.checkout]];
    return groups.filter(([, commands]) => commands && commands.length).map(([label, commands]) => ({label, commands}));
  }

  // A failed or rolled-back update stays shown until a later one succeeds.
  function outcome(r) {
    if (!r || typeof r !== 'object') return '';
    if (r.state === 'rolled_back') return `The update to ${r.to} did not start, so devbox went back to ${r.from}: ${r.error}`;
    if (r.state === 'failed') return `The update to ${r.to} failed: ${r.error}`;
    return '';
  }

  function describe(s) {
    if (!s || typeof s !== 'object') return null;
    const result = outcome(s.last_result);
    if (s.running) return {version: '', title: 'Updating devbox…', detail: 'devbox restarts when the new release is in place; this page reconnects.', notes: '', url: '', groups: [], warning: '', result: '', canUpdate: false};
    if (!s.available || !s.latest) {
      return result ? {version: '', title: 'devbox update', detail: '', notes: '', url: '', groups: [], warning: '', result, canUpdate: false} : null;
    }
    const how = s.instructions || {};
    return {
      version: s.latest.version,
      result,
      canUpdate: s.kind === 'native',
      verified: !!s.latest.verified,
      safe: s.safe && !s.safe.ok ? s.safe.reason : '',
      title: `devbox v${s.latest.version} is available`,
      detail: `This is v${s.current}. ${how.text || ''}`.trim(),
      notes: typeof s.latest.notes === 'string' ? s.latest.notes : '',
      url: safeUrl(s.latest.url),
      groups: s.kind === 'native' ? [] : commandGroups(how),
      warning: s.kind === 'native' && !s.latest.verified
        ? 'This release has no signed checksums, so it is never installed automatically.' : '',
    };
  }

  function el(tag, text, cls) {
    const e = root.document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }

  function commandBlock(group) {
    const box = el('div', undefined, 'update-commands');
    if (group.label) box.append(el('div', group.label, 'dx-muted'));
    const code = el('pre', group.commands.join('\n'));
    const copy = el('button', 'Copy', 'dx-btn sm');
    copy.type = 'button';
    copy.onclick = async () => {
      try { await root.navigator.clipboard.writeText(code.textContent); copy.textContent = 'Copied'; }
      catch (e) { copy.textContent = 'Select and copy'; }
    };
    box.append(code, copy);
    return box;
  }

  // POST /api/updates/apply, asking again for a busy moment or an unverified release.
  async function updateNow(status, extra = {}) {
    status.textContent = 'Starting the update…';
    try {
      const r = await root.fetch('/api/updates/apply', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(extra)});
      const body = await r.json().catch(() => ({}));
      if (r.status === 409 && body.error === 'busy') return offer(status, `Not now: ${body.reason}.`, 'Update anyway', {...extra, force: true});
      if (r.status === 409 && body.error === 'unverified') return offer(status, 'This release has no signed checksums.', 'Install it unverified', {...extra, unverified: true});
      if (!r.ok) throw new Error(body.error || `HTTP ${r.status}`);
      status.textContent = 'Updating; devbox restarts in a moment and this page reconnects.';
    } catch (e) { status.textContent = `Could not start the update: ${e.message}`; }
  }

  function offer(status, text, label, extra) {
    status.textContent = text + ' ';
    const again = el('button', label, 'dx-btn sm');
    again.type = 'button';
    again.onclick = () => updateNow(status, extra);
    status.append(again);
  }

  function render(box, d) {
    box.replaceChildren();
    let dismissed = '';
    try { dismissed = root.localStorage.getItem(DISMISSED) || ''; } catch (e) {}
    box.hidden = !d || (!!d.version && dismissedFor(dismissed, d.version, Date.now()));
    if (box.hidden) return;
    const head = el('div', undefined, 'update-head');
    head.append(el('strong', d.title));
    if (d.url) { const a = el('a', 'Release', 'dx-link'); a.href = d.url; a.target = '_blank'; a.rel = 'noopener'; head.append(a); }
    if (d.version) {
      const later = el('button', 'Later', 'dx-btn sm ghost');
      later.type = 'button';
      later.onclick = () => { try { root.localStorage.setItem(DISMISSED, JSON.stringify({version: d.version, at: Date.now()})); } catch (e) {} box.hidden = true; };
      head.append(later);
    }
    box.append(head);
    if (d.detail) box.append(el('div', d.detail, 'dx-muted'));
    if (d.result) box.append(el('div', d.result, 'update-warning'));
    if (d.warning) box.append(el('div', d.warning, 'update-warning'));
    if (d.canUpdate) {
      const row = el('div', undefined, 'update-commands'), status = el('span', d.safe ? `Busy now: ${d.safe}.` : '', 'dx-muted');
      const now = el('button', 'Update now', 'dx-btn sm primary');
      now.type = 'button';
      now.onclick = () => updateNow(status);
      row.append(now, status);
      box.append(row);
    }
    d.groups.forEach((group) => box.append(commandBlock(group)));
    if (d.notes) {
      const notes = el('details');
      notes.append(el('summary', 'Release notes'), el('div', d.notes, 'update-notes'));
      box.append(notes);
    }
  }

  function mount(box) {
    const refresh = async () => {
      try { render(box, describe(await (await root.fetch('/api/updates')).json())); } catch (e) {}
    };
    root.addEventListener('focus', refresh);
    setInterval(refresh, 60000);
    refresh();
  }

  const api = {describe, commandGroups, render, dismissedFor};
  if (typeof module !== 'undefined') module.exports = api;
  else root.devboxUpdates = api;  // settings-updates.js renders the same box under Settings > Updates
  if (root.document && root.document.getElementById('update')) mount(root.document.getElementById('update'));
})(typeof window !== 'undefined' ? window : globalThis);
