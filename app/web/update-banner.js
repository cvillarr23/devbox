// The dashboard's "devbox vX.Y.Z is available" banner, from GET /api/updates.
// describe() is pure; in a page the banner fills #update and refreshes on focus and every minute.
(function (root) {
  const safeUrl = (u) => (typeof u === 'string' && /^https:\/\//i.test(u) ? u : '');
  const DISMISSED = 'devbox.update.dismissed';

  // The command groups a Docker install chooses from; native and Kubernetes have one or none.
  function commandGroups(how) {
    if (!how) return [];
    const groups = [['', how.commands], ['Work profile (Docker Desktop), from ~/devbox-work', how.work_profile],
      ['From a checkout', how.checkout]];
    return groups.filter(([, commands]) => commands && commands.length).map(([label, commands]) => ({label, commands}));
  }

  function describe(s) {
    if (!s || typeof s !== 'object' || !s.available || !s.latest) return null;
    const how = s.instructions || {};
    return {
      version: s.latest.version,
      title: `devbox v${s.latest.version} is available`,
      detail: `This is v${s.current}. ${how.text || ''}`.trim(),
      notes: typeof s.latest.notes === 'string' ? s.latest.notes : '',
      url: safeUrl(s.latest.url),
      groups: commandGroups(how),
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
    if (group.label) box.append(el('div', group.label, 'muted'));
    const code = el('pre', group.commands.join('\n'));
    const copy = el('button', 'Copy');
    copy.type = 'button';
    copy.onclick = async () => {
      try { await root.navigator.clipboard.writeText(code.textContent); copy.textContent = 'Copied'; }
      catch (e) { copy.textContent = 'Select and copy'; }
    };
    box.append(code, copy);
    return box;
  }

  function render(box, d) {
    box.replaceChildren();
    let dismissed = '';
    try { dismissed = root.localStorage.getItem(DISMISSED) || ''; } catch (e) {}
    box.hidden = !d || dismissed === d.version;
    if (box.hidden) return;
    const head = el('div', undefined, 'update-head');
    head.append(el('strong', d.title));
    if (d.url) { const a = el('a', 'Release'); a.href = d.url; a.target = '_blank'; a.rel = 'noopener'; head.append(a); }
    const later = el('button', 'Later');
    later.type = 'button';
    later.onclick = () => { try { root.localStorage.setItem(DISMISSED, d.version); } catch (e) {} box.hidden = true; };
    head.append(later);
    box.append(head, el('div', d.detail, 'muted'));
    if (d.warning) box.append(el('div', d.warning, 'update-warning'));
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

  const api = {describe, commandGroups, render};
  if (typeof module !== 'undefined') module.exports = api;
  if (root.document && root.document.getElementById('update')) mount(root.document.getElementById('update'));
})(typeof window !== 'undefined' ? window : globalThis);
