// Settings > Environments: list the ssh and kubernetes targets, add or edit the ones saved by the
// dashboard, and test, bootstrap or run doctor on each. Built with DOM calls and textContent only.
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

  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(root.document.createElement(tag), props);
    for (const child of children) node.append(child);
    return node;
  };

  async function api(path, method = 'GET', body) {
    const response = await root.fetch(path, {method, headers: {'Content-Type': 'application/json'},
      body: body === undefined ? undefined : JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
  }

  function badge(text, source) {
    const node = el('span', {className: 'badge', textContent: text});
    if (source) node.dataset.source = source;
    return node;
  }

  function definitions(pairs) {
    const list = el('dl');
    for (const [name, value] of pairs) list.append(el('dt', {className: 'muted', textContent: name}), el('dd', {textContent: value}));
    return list;
  }

  // One environment: what it is, where it comes from, and its actions with one output area.
  function item(env, ctx) {
    const status = el('div', {className: 'status', role: 'status'});
    const output = el('pre', {hidden: true});
    const show = (text) => { output.textContent = text; output.hidden = !text; };
    const head = el('div', {className: 'row'}, el('strong', {textContent: env.name}), badge(env.type),
      badge(env.source, env.source));
    if (env.default) head.append(badge('default'));
    if (env.shadows) head.append(badge('replaces the file\'s entry'));
    const actions = el('div', {className: 'row'});
    const run = (label, fn) => el('button', {type: 'button', textContent: label, onclick: async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      ctx.setStatus(status, label + '...');
      try { await fn(); ctx.setStatus(status, ''); } catch (error) { ctx.setStatus(status, label + ': ' + error.message, 'err'); }
      button.disabled = false;
    }});
    const path = `/api/environments/${encodeURIComponent(env.name)}`;
    if (env.type !== 'local') {
      actions.append(run('Test', async () => show(testLines(await api(path + '/test', 'POST', {})))));
      actions.append(run('Bootstrap', async () => {
        if (!root.confirm(`Bootstrap ${env.name}? It installs the devbox helper, agent hooks and MCP server in your home directory on the target.`)) return;
        show((await api(path + '/bootstrap', 'POST', {})).message || 'Bootstrapped.');
      }));
    }
    actions.append(run('Doctor', async () => show(JSON.stringify(await api(path + '/doctor'), null, 2))));
    if (env.source === 'dashboard') {
      actions.append(el('button', {type: 'button', textContent: 'Edit', onclick: () => ctx.edit(env)}));
      actions.append(run('Remove', async () => {
        const back = env.shadows ? ' The entry in the environments file takes its place again.' : '';
        if (root.confirm(`Remove ${env.name}?${back}`)) ctx.update(await api(path, 'DELETE'));
      }));
    } else if (env.type !== 'local') {
      actions.append(el('button', {type: 'button', textContent: 'Copy to edit', onclick: () => ctx.edit(env)}));
    }
    const box = el('div', {className: 'field'}, head);
    const details = rows(env);
    if (details.length) box.append(definitions(details));
    if (env.type !== 'local' && env.source !== 'dashboard') {
      box.append(el('div', {className: 'note', textContent: `From ${ctx.files.base || 'the environments file'}; edit it there, or Copy to edit to save a replacement in the dashboard's file.`}));
    }
    box.append(actions, status, output);
    return box;
  }

  // The add/edit form. NAME is fixed when editing; Copy to edit keeps the name so the copy replaces the file's entry.
  function editor(env, ctx) {
    const c = env ? env.config : {type: 'ssh'};
    const inputs = {};
    const status = el('div', {className: 'status', role: 'status'});
    const labelled = (key, label, input, hint) => {
      input.id = 'env-' + key;
      inputs[key] = input;
      const wrap = el('div', {className: 'field'}, el('label', {htmlFor: input.id, textContent: label}));
      if (hint) wrap.append(el('div', {className: 'note', textContent: hint}));
      wrap.append(input);
      wrap.dataset.key = key;
      return wrap;
    };
    const name = el('input', {type: 'text', value: env ? env.name : '', disabled: !!env, autocapitalize: 'off', spellcheck: false});
    const type = el('select', {disabled: !!env}, ...['ssh', 'kubernetes'].map((t) => el('option', {value: t, textContent: t, selected: t === c.type})));
    const form = el('form', {className: 'env-editor'}, el('h3', {textContent: env ? `Edit ${env.name}` : 'Add an environment'}),
      labelled('name', 'Name', name, 'Letters, digits, - and _'), labelled('type', 'Type', type));
    const typed = {};
    for (const [kind, keys] of Object.entries(FIELDS)) {
      typed[kind] = keys.map((key) => labelled(key, key, el('input', {type: 'text', value: c[key] || '', autocapitalize: 'off', spellcheck: false}), HINTS[key]));
      form.append(...typed[kind]);
    }
    const sync = () => { for (const [kind, nodes] of Object.entries(typed)) nodes.forEach((n) => { n.hidden = kind !== type.value; }); };
    type.onchange = sync;
    sync();
    form.append(labelled('path', 'path', el('textarea', {rows: 2, value: (c.path || []).join('\n')}), 'Directories put ahead of PATH on the target, one per line (e.g. /opt/homebrew/bin on a Mac)'));
    const auto = el('input', {type: 'checkbox', checked: !!c.auto_bootstrap});
    inputs.auto_bootstrap = auto;
    form.append(el('div', {className: 'field'}, el('label', {className: 'inline'}, auto, 'auto_bootstrap'),
      el('div', {className: 'note', textContent: 'Reinstall the helper when it is another release. It writes agent hooks into your home on the target.'})));
    for (const [key, label] of PREFS) {
      const current = typeof c[key] === 'boolean' ? (c[key] ? 'on' : 'off') : '';
      const select = el('select', {}, ...[['', 'Gateway default'], ['on', 'On'], ['off', 'Off']].map(([v, t]) => el('option', {value: v, textContent: t, selected: v === current})));
      form.append(labelled(key, label, select, 'Set when this target is bootstrapped'));
    }
    const cancel = el('button', {type: 'button', textContent: 'Cancel', onclick: () => ctx.edit(null)});
    form.append(el('div', {className: 'row'}, el('button', {type: 'submit', textContent: 'Save'}), cancel), status);
    form.onsubmit = async (event) => {
      event.preventDefault();
      const values = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.type === 'checkbox' ? i.checked : i.value]));
      const target = name.value.trim();
      if (!env && nameTaken(ctx.listing, target)) {  // Add must not replace; Edit and Copy to edit do that on purpose
        ctx.setStatus(status, `${target} already exists; edit it instead, or choose another name.`, 'err');
        return;
      }
      try {
        ctx.update(await api(`/api/environments/${encodeURIComponent(target)}${env ? '' : '?create=1'}`, 'PUT', configFrom(values)), target);
      } catch (error) { ctx.setStatus(status, error.message, 'err'); }
    };
    return form;
  }

  async function fill(slot) {
    const setStatus = (node, text, kind) => { node.textContent = text || ''; node.className = 'status ' + (kind || ''); };
    const about = await api('/api/settings/about').catch(() => ({}));
    const ctx = {setStatus, files: {base: about.environments_file, local: about.environments_local_file}};
    const list = el('div');
    const form = el('div');
    const add = el('button', {type: 'button', textContent: 'Add environment', onclick: () => ctx.edit(null, true)});
    ctx.edit = (env, adding) => {
      form.replaceChildren(...(env || adding ? [editor(env, ctx)] : []));
      add.hidden = !!(env || adding);
      if (env || adding) form.scrollIntoView({block: 'nearest'});
    };
    // After a save, list again and run Test on what was saved.
    ctx.update = (listing, saved) => {
      ctx.listing = listing;
      ctx.edit(null);
      list.replaceChildren(...listing.map((env) => { const node = item(env, ctx); node.dataset.env = env.name; return node; }));
      if (saved) list.querySelector(`[data-env="${CSS.escape(saved)}"] button`)?.click();
    };
    ctx.update(await api('/api/environments'));
    const where = ctx.files.local ? `Added and edited environments are saved in ${ctx.files.local}.` : '';
    slot.replaceChildren(el('p', {className: 'note', textContent: `Targets new sessions can run on. ${where} Changes apply to new sessions at once; running sessions keep their connection.`}),
      list, el('div', {className: 'row'}, add), form);
  }

  if (typeof module !== 'undefined') module.exports = {rows, configFrom, testLines, nameTaken};
  if (root.devboxSettings) {
    root.devboxSettings.extend('Environments', (slot) => fill(slot).catch((error) => {
      slot.replaceChildren(el('p', {className: 'status err', textContent: error.message}));
    }));
  }
})(typeof window !== 'undefined' ? window : globalThis);
