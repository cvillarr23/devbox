// Settings > Updates: this release, the latest one, each remote helper's release, and the same
// Update now box as the dashboard banner, in the slot settings.js gives the section.
(function (root) {
  const when = (t) => (t ? new Date(t * 1000).toLocaleString() : 'not yet');

  // [label, value] rows; pure, for the tests.
  function rows(s) {
    const out = [['This devbox', `v${s.current} (${s.kind})`],
      ['Latest release', s.latest ? `v${s.latest.version}` : 'unknown'],
      ['Last check', when(s.checked_at) + (s.error ? ` (${s.error})` : '')]];
    for (const [environment, version] of Object.entries(s.helpers || {})) out.push([`Helper on ${environment}`, `v${version}`]);
    if (s.last_result && s.last_result.to) out.push(['Last update', `${s.last_result.to}: ${s.last_result.state.replace('_', ' ')}`]);
    return out;
  }

  async function fill(slot, refresh) {
    const s = await (await root.fetch('/api/updates' + (refresh ? '?refresh=1' : ''))).json();
    const dl = root.document.createElement('dl');
    for (const [label, value] of rows(s)) {
      const dt = root.document.createElement('dt'), dd = root.document.createElement('dd');
      dt.textContent = label;
      dd.textContent = value;
      dl.append(dt, dd);
    }
    const check = root.document.createElement('button');
    check.type = 'button';
    check.textContent = 'Check now';
    check.onclick = () => fill(slot, true);
    const box = root.document.createElement('div');
    if (root.devboxUpdates) root.devboxUpdates.render(box, root.devboxUpdates.describe(s));
    slot.replaceChildren(dl, check, box);
  }

  if (typeof module !== 'undefined') module.exports = {rows};
  if (root.devboxSettings) root.devboxSettings.extend('Updates', (slot) => fill(slot, false).catch(() => {}));
})(typeof window !== 'undefined' ? window : globalThis);
