// Settings > GitHub, the pure part: the status rows and what to say about the login in progress.
// The section itself is in settings-sections.js.
(function (root) {
  // [label, value] rows for GET /api/github; pure, for the tests.
  function rows(s) {
    const out = [['Account', s.logged_in ? s.user : 'Not logged in'], ['Host', s.host || 'github.com']];
    if (s.logged_in && s.scopes) out.push(['Scopes', s.scopes]);
    if (s.env_token) out.push(['Token from', `${s.env_token} in the gateway's environment`]);
    else if (s.token_source) out.push(['Token stored in', s.token_source]);
    return out;
  }

  // {text, err} about the login in progress or the last one, or null when there is nothing to say.
  function loginNote(login) {
    const state = (login && login.state) || 'idle';
    if (state === 'pending') return {text: `Waiting for approval on github.com. The code is valid for ${Math.max(1, Math.round((login.expires_in || 0) / 60))} more min.`};
    if (state === 'done') return {text: 'Logged in. The PR watcher and wait-ci use it right away.', ok: true};
    if (state === 'expired') return {text: 'The code expired before it was approved. Log in again.', err: true};
    if (state === 'denied') return {text: 'The login was denied on github.com.', err: true};
    if (state === 'failed') return {text: 'Login failed: ' + (login.error || 'gh gave no reason'), err: true};
    if (state === 'cancelled') return {text: 'The login was stopped before it finished. Log in again.', err: true};
    return null;
  }

  function envNote(s) {
    return s.env_token ? `${s.env_token} is set in the gateway's environment, and it wins over this login. Change it where it is set.` : '';
  }

  const helpers = {rows, loginNote, envNote};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsGithub = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
