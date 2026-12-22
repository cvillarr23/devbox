// Settings > Environments, the pure part: what each target shows and the body the editor saves.
// The section itself is in settings-sections.js.
(function (root) {
  const FIELDS = {ssh: ['host'], kubernetes: ['context', 'namespace', 'selector', 'container']};
  const HINTS = {host: 'Host name or ~/.ssh/config alias', context: 'kubectl context; empty uses the gateway pod\'s ServiceAccount',
    namespace: 'Namespace of the workspace pod', selector: 'Label selector matching exactly one ready pod, e.g. app=workspace',
    container: 'Container to exec into'};
  const PREFS = [['claude_remote_control', 'Claude Remote Control'], ['claude_in_chrome', 'Claude in Chrome']];

  // [label, value] rows describing one environment; pure, for the tests.
  function rows(env) {
    const c = env.config || {};
    const out = (FIELDS[env.type] || []).filter((key) => c[key]).map((key) => [key, c[key]]);
    if (env.type === 'kubernetes' && !c.context) out.unshift(['context', 'in-cluster ServiceAccount']);
    if ((c.path || []).length) out.push(['path', c.path.join(', ')]);
    if (env.type !== 'local') out.push(['auto_bootstrap', c.auto_bootstrap ? 'on' : 'off']);
    for (const [key, label] of PREFS) if (typeof c[key] === 'boolean') out.push([label, c[key] ? 'on' : 'off']);
    return out;
  }

  // The PUT body from the editor's values: blanks dropped, path one directory per line,
  // a preference left at "gateway default" omitted so the gateway setting applies.
  function configFrom(values) {
    const config = {type: values.type};
    for (const key of FIELDS[values.type]) if ((values[key] || '').trim()) config[key] = values[key].trim();
    const path = (values.path || '').split('\n').map((d) => d.trim()).filter(Boolean);
    if (path.length) config.path = path;
    if (values.auto_bootstrap) config.auto_bootstrap = true;
    for (const [key] of PREFS) if (values[key] === 'on' || values[key] === 'off') config[key] = values[key] === 'on';
    return config;
  }

  // Whether NAME is already one of the listed environments (dashboard-added or from a file).
  function nameTaken(listing, name) {
    return listing.some((env) => env.name === name);
  }

  // Test's steps as text lines.
  function testLines(result) {
    const lines = result.steps.map((s) => `${s.ok ? 'ok  ' : 'FAIL'} ${s.step}: ${s.detail}`);
    if (result.needs_bootstrap) lines.push('', 'Bootstrap installs or updates the helper on this target.');
    return lines.join('\n');
  }

  const helpers = {rows, configFrom, testLines, nameTaken, FIELDS, HINTS, PREFS};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsEnvironments = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
