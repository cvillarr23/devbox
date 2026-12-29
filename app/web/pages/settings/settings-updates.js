// Settings > Updates, the pure part: the rows for this release, the latest one and each helper.
// The section itself is in settings-sections.js.
(function (root) {
  const when = (t) => (t ? new Date(t * 1000).toLocaleString() : 'not yet');

  // [label, value] rows; pure, for the tests.
  function rows(s) {
    const out = [
      ['This devbox', `v${s.current} (${s.kind})`],
      ['Latest release', s.latest ? `v${s.latest.version}` : 'unknown'],
      ['Last check', when(s.checked_at) + (s.error ? ` (${s.error})` : '')],
    ];
    for (const [environment, version] of Object.entries(s.helpers || {}))
      out.push([`Helper on ${environment}`, `v${version}`]);
    if (s.last_result && s.last_result.to)
      out.push(['Last update', `${s.last_result.to}: ${s.last_result.state.replace('_', ' ')}`]);
    return out;
  }

  const helpers = {rows, when};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsUpdates = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
