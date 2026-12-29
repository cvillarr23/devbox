// Settings > Environments, the pure part: what each target shows and the body the editor saves.
// The section itself is in settings-sections.js.
(function (root) {
  const FIELDS = {local: [], ssh: ['host'], kubernetes: ['context', 'namespace', 'selector', 'container']};
  const HINTS = {
    host: 'Host name or ~/.ssh/config alias',
    context: "kubectl context; empty uses the gateway pod's ServiceAccount",
    namespace: 'Namespace of the workspace pod',
    selector: 'Label selector matching exactly one ready pod, e.g. app=workspace',
    container: 'Container to exec into',
  };
  const PREFS = [
    ['claude_remote_control', 'Claude Remote Control'],
    ['claude_in_chrome', 'Claude in Chrome'],
  ];

  // A links mapping as the editor's `Label = URL` lines, and back. A label has no '=', a URL may.
  const linkLines = (links) =>
    Object.entries(links || {})
      .map(([label, url]) => `${label} = ${url}`)
      .join('\n');

  function parseLinks(text) {
    const links = new Map();
    for (const line of (text || '')
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean)) {
      const cut = line.includes('=') ? line.indexOf('=') : line.length;
      const label = line.slice(0, cut).trim();
      if (links.has(label)) throw new Error(`there are two links labelled ${label}`);
      links.set(label, line.slice(cut + 1).trim());
    }
    return Object.fromEntries(links);
  }

  // [label, value] rows describing one environment; pure, for the tests.
  function rows(env) {
    const c = env.config || {};
    const out = (FIELDS[env.type] || []).filter((key) => c[key]).map((key) => [key, c[key]]);
    if (env.type === 'kubernetes' && !c.context) out.unshift(['context', 'in-cluster ServiceAccount']);
    if ((c.path || []).length) out.push(['path', c.path.join(', ')]);
    if (c.links) out.push(['links', Object.keys(c.links).join(', ')]);
    if (env.type !== 'local') out.push(['auto_bootstrap', c.auto_bootstrap ? 'on' : 'off']);
    for (const [key, label] of PREFS) if (typeof c[key] === 'boolean') out.push([label, c[key] ? 'on' : 'off']);
    if (c.default_provider) out.push(['default provider', c.default_provider]);
    return out;
  }

  // The PUT body from the editor's values: blanks dropped, path one directory per line,
  // a preference left at "gateway default" omitted so the gateway setting applies.
  // The built-in local environment takes only a default provider.
  function configFrom(values) {
    const config = {type: values.type};
    if (values.default_provider) config.default_provider = values.default_provider;
    if (values.type === 'local') return config;
    for (const key of FIELDS[values.type]) if ((values[key] || '').trim()) config[key] = values[key].trim();
    const path = (values.path || '')
      .split('\n')
      .map((d) => d.trim())
      .filter(Boolean);
    if (path.length) config.path = path;
    const links = values.type === 'kubernetes' ? parseLinks(values.links) : {};
    if (Object.keys(links).length) config.links = links;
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

  // The Default provider choices: the Claude plan or Codex login, then each provider by label.
  // A name the listing lacks (say, set in the file before the provider was) stays selectable.
  function providerOptions(providers, current) {
    const options = [
      {value: '', label: 'Claude plan · Codex login'},
      ...providers.map((p) => ({value: p.id, label: (p.config && p.config.label) || p.id})),
    ];
    if (current && !options.some((o) => o.value === current)) options.push({value: current, label: current});
    return options;
  }

  const helpers = {rows, configFrom, testLines, nameTaken, providerOptions, linkLines, FIELDS, HINTS, PREFS};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsEnvironments = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
