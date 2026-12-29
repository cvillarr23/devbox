// Settings > Telemetry > Collector, the pure part: the installs list, the name check and the pause choices for
// GET /api/stats/collector. The block itself is in settings-sections.js.
(function (root) {
  const NAME = /^[a-z0-9][a-z0-9-]{0,31}$/;
  const RESERVED = ['this', 'all'];
  const HOUR = 3600 * 1000;
  const PAUSES = [
    {value: '', label: 'Not paused'},
    {value: '24h', label: 'Pause for 24 hours', ms: 24 * HOUR},
    {value: '7d', label: 'Pause for 7 days', ms: 7 * 24 * HOUR},
  ];

  // One row per install: {name, title, meta, token}. META says what the install last reported and when.
  function rows(installs, now) {
    return installs.map((i) => {
      const seen = i.last_install || {};
      const what = [seen.devbox_version && 'v' + seen.devbox_version, seen.deploy, seen.platform]
        .filter(Boolean)
        .join(' · ');
      const when = i.last_push ? 'last push ' + ago(i.last_push * 1000, now) : 'never pushed';
      return {
        name: i.name,
        meta: [what, when, i.token ? '' : 'token revoked'].filter(Boolean).join(' · '),
        token: !!i.token,
      };
    });
  }

  function ago(ms, now) {
    const minutes = Math.max(0, Math.round((now - ms) / 60000));
    if (minutes < 1) return 'just now';
    if (minutes < 60) return minutes + ' min ago';
    if (minutes < 48 * 60) return Math.round(minutes / 60) + ' h ago';
    return Math.round(minutes / 1440) + ' days ago';
  }

  // Why NAME can't be added, or '' when it can.
  function nameError(name, installs) {
    if (!name) return '';
    if (!NAME.test(name)) return 'Use 1-32 lowercase letters, digits and dashes, starting with a letter or digit.';
    if (RESERVED.includes(name)) return `${name} is reserved.`;
    if (installs.some((i) => i.name === name)) return `${name} already exists.`;
    return '';
  }

  // The pause_until a pause choice sets: an ISO time, or null to resume.
  function pauseUntil(choice, now) {
    const found = PAUSES.find((p) => p.value === choice);
    return found && found.ms ? new Date(now + found.ms).toISOString().replace(/\.\d{3}Z$/, 'Z') : null;
  }

  // What the pause control says for the current pause_until.
  function pauseNote(pause) {
    return pause
      ? `Senders pause until ${pause.replace('T', ' ').replace(/:\d\dZ$/, ' UTC')}.`
      : 'Senders push hourly.';
  }

  // What the export block says: EXPORT is {created} for the live export token, or null.
  function exportNote(token, now) {
    return token
      ? `An export token exists, created ${ago(token.created * 1000, now)}.`
      : 'No export token. Create one to let Grafana read these numbers.';
  }

  const helpers = {rows, nameError, pauseUntil, pauseNote, exportNote, PAUSES};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsCollector = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
