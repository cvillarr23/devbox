// Settings > GitHub, the pure part: the status rows and what to say about the login in progress.
// The section itself is in settings-sections.js.
(function (root) {
  // [label, value] rows for GET /api/github; pure, for the tests.
  function rows(s) {
    const out = [
      ['Account', s.logged_in ? s.user : 'Not logged in'],
      ['Host', s.host || 'github.com'],
    ];
    if (s.logged_in && s.scopes) out.push(['Scopes', s.scopes]);
    if (s.env_token) out.push(['Token from', `${s.env_token} in the gateway's environment`]);
    else if (s.token_source) out.push(['Token stored in', s.token_source]);
    if (s.target) out.push([`On ${s.target.environment}, where sessions run`, targetText(s.target)]);
    if (s.watcher) out.push(['PR watcher', watcherText(s.watcher)]);
    return out;
  }

  // How the gateway's last GitHub read went (`watcher`, absent before the first one).
  function watcherText(w) {
    return w.ok ? 'Reading GitHub' : `Can't read GitHub: ${w.reason || w.kind}`;
  }

  function targetText(t) {
    if (t.error) return t.error;
    if (t.env_token) return `${t.env_token} in its environment`;
    return t.logged_in ? t.user : 'Not logged in';
  }

  // True when the gateway is logged in and the target sessions run on is not: the push can be retried.
  function canPush(s) {
    return Boolean(s.logged_in && s.target && !s.target.logged_in && !s.target.env_token);
  }

  // "name: why; name: why" for the environments a finished login did not reach, or ''.
  function missedEnvironments(login) {
    const errors = {...(login.target_error ? {[login.target]: login.target_error} : {}), ...login.other_errors};
    return Object.entries(errors)
      .map(([name, error]) => `${name}: ${error}`)
      .join('; ');
  }

  // A row for each remote environment besides the default one.
  function otherRows(s) {
    return (s.others || []).map(({environment, sent}) => ({
      environment,
      meta: sent ? 'Receives the login' : 'Not sent',
      action: sent ? 'Send again' : 'Send login',
    }));
  }

  // What to say about a target that holds the login but that its environment no longer names.
  function staleNote({environment, target}) {
    return `${environment} may still be logged in on ${target}, its old target. Run gh auth logout there.`;
  }

  // " and on a, b": where Log out reaches besides the gateway, or ''.
  function loggedOutOn(s) {
    const names = [
      ...(s.target ? [s.target.environment] : []),
      ...(s.others || []).filter((o) => o.sent).map((o) => o.environment),
    ];
    return names.length ? ` and on ${names.join(', ')}` : '';
  }

  // {text, err} about the login in progress or the last one, or null when there is nothing to say.
  function loginNote(login) {
    const state = (login && login.state) || 'idle';
    if (state === 'pending')
      return {
        pending: true,
        text: `Waiting for approval on github.com. The code is valid for ${Math.max(1, Math.round((login.expires_in || 0) / 60))} more min.`,
      };
    const missed = state === 'done' ? missedEnvironments(login) : '';
    if (missed) return {text: `Logged in on the gateway, but not on ${missed}`, err: true};
    if (state === 'done' && login.target)
      return {
        text: `Logged in on the gateway and on ${login.target}. The PR watcher and wait-ci use it right away.`,
        ok: true,
      };
    if (state === 'done') return {text: 'Logged in. The PR watcher and wait-ci use it right away.', ok: true};
    if (state === 'expired') return {text: 'The code expired before it was approved. Log in again.', err: true};
    if (state === 'denied') return {text: 'The login was denied on github.com.', err: true};
    if (state === 'failed') return {text: 'Login failed: ' + (login.error || 'gh gave no reason'), err: true};
    if (state === 'cancelled') return {text: 'The login was stopped before it finished. Log in again.', err: true};
    return null;
  }

  function envNote(s) {
    return s.env_token
      ? `${s.env_token} is set in the gateway's environment, and it wins over this login. Change it where it is set.`
      : '';
  }

  const helpers = {rows, loginNote, envNote, canPush, otherRows, loggedOutOn, staleNote};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsGithub = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
