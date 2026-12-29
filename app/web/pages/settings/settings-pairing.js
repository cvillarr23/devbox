// Settings > Telemetry > Pairing, the pure part: what the pairing card shows for GET /api/telemetry/pairing and the
// URL check before Pair. The block itself is in settings-pairing-section.js.
(function (root) {
  const NEVER_SENT = [
    'Prompt text, answers or code',
    'File paths, repo or branch names',
    'Session names, hostnames, usernames or emails',
    'Tokens or URLs',
    'Anything from inside a session: only the gateway sends',
  ];

  // {paired, rows, notes}: ROWS are [name, value] pairs; NOTES are {text, err} lines under them.
  function view(state, now) {
    const notes = [];
    if (state.unpaired_by_collector)
      notes.push({
        text: 'Unpaired by the collector: it refused the push token. Pair again with a new token to keep sending.',
        err: true,
      });
    if (state.outdated)
      notes.push({text: 'The collector needs a newer catalog schema. Update devbox to keep sending.', err: true});
    if (state.paused_until) notes.push({text: 'Paused by the collector until ' + utc(state.paused_until) + '.'});
    if (state.dev) notes.push({text: 'DEVBOX_TELEMETRY_DEV=1: plain http:// to 127.0.0.1 is allowed, for testing.'});
    if (!state.paired) return {paired: false, rows: [], notes};
    const rows = [
      ['Collector', state.collector_host],
      ['Paired', when(state.paired_at, now)],
      ['Last push', state.last_push ? when(state.last_push, now) + result(state.last_result) : 'never'],
      ['Next push', nextPush(state)],
    ];
    if (state.access_set) rows.push(['Access service token', 'set']);
    return {paired: true, rows, notes};
  }

  // Just after pairing the pusher is woken but hasn't stored its next slot yet.
  function nextPush(state) {
    if (!state.consent || !state.consent.enabled) return 'not scheduled';
    return state.next_push ? utc(state.next_push) : 'within a minute';
  }

  function result(last) {
    return last && last !== 'ok' ? ' (' + last.replace(/_/g, ' ') + ')' : '';
  }

  function when(seconds, now) {
    if (!seconds) return 'never';
    const minutes = Math.max(0, Math.round((now - seconds * 1000) / 60000));
    if (minutes < 1) return 'just now';
    if (minutes < 60) return minutes + ' min ago';
    if (minutes < 48 * 60) return Math.round(minutes / 60) + ' h ago';
    return Math.round(minutes / 1440) + ' days ago';
  }

  function utc(seconds) {
    return new Date(seconds * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  }

  // Why the collector URL can't be paired with, or '' when it can. The gateway checks again.
  function urlError(url, dev) {
    const text = (url || '').trim();
    if (!text) return '';
    let parts;
    try {
      parts = new URL(text);
    } catch (e) {
      return "Use the collector gateway's address, like https://devbox.example.com";
    }
    if (parts.username || parts.password || parts.search || parts.hash || !['', '/'].includes(parts.pathname)) {
      return "Use the gateway's address only, with no path, query or login.";
    }
    if (parts.protocol === 'https:') return '';
    const loopback = ['127.0.0.1', 'localhost', '[::1]'].includes(parts.hostname);
    if (parts.protocol === 'http:' && loopback && dev) return '';
    return 'The collector URL must be https://' + (dev ? ' (or http:// to 127.0.0.1)' : '') + '.';
  }

  // Why the form can't be sent yet, or ''.
  function formError(values, dev) {
    if (urlError(values.url, dev)) return urlError(values.url, dev);
    if (!values.url.trim() || !values.token.trim()) return 'Enter the collector URL and the push token.';
    if (!values.token.trim().startsWith('dbxp_'))
      return 'The push token starts with dbxp_: copy it from Add an install on the collector.';
    if (!values.access_id.trim() !== !values.access_secret.trim())
      return 'The Access service token needs both its client ID and its secret.';
    return '';
  }

  // The POST /api/telemetry/pair body: trimmed, with the Access pair only when set.
  function pairBody(values) {
    const body = {url: values.url.trim(), token: values.token.trim()};
    if (values.access_id.trim())
      Object.assign(body, {access_id: values.access_id.trim(), access_secret: values.access_secret.trim()});
    return body;
  }

  const helpers = {view, urlError, formError, pairBody, NEVER_SENT};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsPairing = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
