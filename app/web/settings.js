// The Settings page: sections come from GET /api/settings, so a section added to the
// registry on the server appears here without a page change. Everything is built with
// DOM calls and textContent; no value or error message goes through innerHTML.
(() => {
  const ORDER_BEFORE = ['General', 'Messages', 'Agents'];
  const ORDER_AFTER = ['Environments', 'Peers', 'Privacy', 'Security', 'About'];
  const extensions = {};
  const pendingRestart = new Set();
  let sections = [];

  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    for (const child of children) node.append(child);
    return node;
  };
  const api = async (path, options = {}) => {
    const response = await fetch(path, {
      headers: {'Content-Type': 'application/json'}, ...options,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
  };
  const setStatus = (node, text, kind) => { node.textContent = text || ''; node.className = 'status ' + (kind || ''); };

  function field(setting, status) {
    const id = 'f-' + setting.key.replace(/\./g, '-');
    const wrap = el('div', {className: 'field'});
    wrap.dataset.key = setting.key;
    const label = el('label', {htmlFor: id, textContent: setting.key});
    const badge = el('span', {className: 'badge', textContent: setting.source});
    badge.dataset.source = setting.source;
    const head = el('div', {className: 'row'}, label, badge);
    if (setting.apply === 'restart') head.append(el('span', {className: 'badge', textContent: 'needs restart'}));
    const note = el('div', {className: 'note', textContent: setting.description});
    wrap.append(head, note);
    if (setting.read_only) note.append(' Set by the environment variable ' + setting.env + '; change it where it is set.');
    const read = inputFor(setting, id, wrap);
    wrap.append(read.node);
    const save = async value => {
      try {
        const result = await api('/api/settings', {method: 'PATCH', body: {[setting.key]: value}});
        (result.restart_required || []).forEach(key => pendingRestart.add(key));
        sections = result.sections;
        render();
        showRestart();
      } catch (error) { setStatus(status, setting.key + ': ' + error.message, 'err'); }
    };
    if (!setting.read_only) {
      read.node.addEventListener('change', () => save(read.value()));
      if (setting.source === 'local.toml') {
        wrap.append(el('div', {className: 'row'}, el('button', {type: 'button', textContent: 'Reset to default', onclick: () => save(null)})));
      }
    }
    return wrap;
  }

  function inputFor(setting, id, wrap) {
    const disabled = setting.read_only;
    if (setting.type === 'bool') {
      const box = el('input', {type: 'checkbox', id, checked: !!setting.value, disabled});
      return {node: el('label', {className: 'inline'}, box, 'Enabled'), value: () => box.checked};
    }
    if (setting.type === 'choice') {
      const select = el('select', {id, disabled});
      for (const choice of setting.choices) select.append(el('option', {value: choice, textContent: choice, selected: choice === setting.value}));
      return {node: select, value: () => select.value};
    }
    if (setting.type === 'kinds') {
      const chosen = new Set(setting.value || setting.choices.filter(kind => !['update', 'done'].includes(kind)));
      const boxes = setting.choices.map(kind => el('input', {type: 'checkbox', value: kind, checked: chosen.has(kind), disabled}));
      const list = el('div', {className: 'checks'}, ...boxes.map(box => el('label', {}, box, box.value)));
      return {node: list, value: () => boxes.filter(box => box.checked).map(box => box.value)};
    }
    const input = el('input', {id, type: setting.type === 'int' ? 'number' : 'text', value: setting.value ?? '', disabled});
    if (setting.type === 'int') input.min = '0';
    return {node: input, value: () => (setting.type === 'int' ? Number(input.value) : input.value.trim())};
  }

  function card(name) {
    const box = el('section', {}, el('h2', {textContent: name}));
    box.dataset.section = name;
    box.append(el('div', {className: 'slot'}));
    box.querySelector('.slot').dataset.slot = name;
    return box;
  }

  function registrySection(section, status) {
    const box = card(section.name);
    section.settings.forEach(setting => box.append(field(setting, status)));
    return box;
  }

  async function placeholder(name, text) {
    const box = card(name);
    box.append(el('p', {className: 'muted', textContent: text}));
    return box;
  }

  async function environmentsSection() {
    const box = card('Environments');
    try {
      const list = await api('/api/environments');
      const rows = list.map(env => el('li', {textContent: env.name + ' (' + env.type + ')' + (env.default ? ' - default' : '')}));
      box.append(el('ul', {}, ...rows));
    } catch (error) { box.append(el('p', {className: 'status err', textContent: error.message})); }
    box.append(el('p', {className: 'note', textContent: 'Edit environments.yaml to add or change targets; the editor with test and bootstrap comes next.'}));
    return box;
  }

  async function securitySection(about) {
    const box = card('Security');
    const status = el('div', {className: 'status', role: 'status'});
    box.append(definitions([['Auth mode', about.auth_mode], ['User actions', about.user_actions],
                            ['Token-only listener', about.token_port ? 'on' : 'off']]));
    if (about.token_login) {
      const button = el('button', {type: 'button', className: 'danger', textContent: 'Rotate access token'});
      button.onclick = async () => {
        if (!confirm('Rotate the access token? Every other signed-in browser and device has to sign in again with the new token from the token file.')) return;
        try { await api('/api/settings/rotate-token', {method: 'POST', body: {}}); setStatus(status, 'Token rotated. This browser stays signed in.', 'ok'); }
        catch (error) { setStatus(status, error.message, 'err'); }
      };
      box.append(el('div', {className: 'row'}, button), status);
    }
    return box;
  }

  async function aboutSection(about) {
    const box = card('About');
    box.append(definitions([['Version', about.version], ['Install', about.install], ['Log', about.logs]]));
    const output = el('pre', {hidden: true});
    const button = el('button', {type: 'button', textContent: 'Run doctor'});
    button.onclick = async () => {
      button.disabled = true;
      try { output.textContent = JSON.stringify(await api('/api/doctor'), null, 2); } catch (error) { output.textContent = error.message; }
      output.hidden = false;
      button.disabled = false;
    };
    box.append(el('div', {className: 'row'}, button), output);
    return box;
  }

  function definitions(pairs) {
    const list = el('dl');
    for (const [name, value] of pairs) list.append(el('dt', {className: 'muted', textContent: name}), el('dd', {textContent: String(value)}));
    return list;
  }

  function showRestart() {
    document.getElementById('restart').hidden = pendingRestart.size === 0;
  }

  async function render() {
    const status = document.getElementById('error');
    const about = await api('/api/settings/about').catch(() => ({}));
    const byName = Object.fromEntries(sections.map(section => [section.name, section]));
    const others = sections.filter(section => ![...ORDER_BEFORE, ...ORDER_AFTER].includes(section.name));
    const cards = [];
    for (const name of [...ORDER_BEFORE, ...others.map(section => section.name)]) {
      if (byName[name]) cards.push(registrySection(byName[name], status));
    }
    cards.push(await environmentsSection());
    cards.push(await placeholder('Peers', 'Pairing with other devbox gateways is not available yet.'));
    cards.push(await placeholder('Privacy', 'Telemetry consent is not available yet.'));
    cards.push(await securitySection(about), await aboutSection(about));
    document.getElementById('sections').replaceChildren(...cards);
    for (const [name, fns] of Object.entries(extensions)) {
      const slot = document.querySelector('[data-slot="' + name + '"]');
      if (slot) fns.forEach(fn => fn(slot, {sections}));
    }
  }

  document.getElementById('restart-btn').onclick = async () => {
    const status = document.getElementById('restart-status');
    if (!confirm('Restart the gateway? The dashboard reconnects in a few seconds; running sessions are kept.')) return;
    try { await api('/api/settings/restart', {method: 'POST', body: {}}); } catch (error) { return setStatus(status, error.message, 'err'); }
    setStatus(status, 'Restarting...');
    // Reload once the gateway has gone down and is back; if it never seems to go down, after 20s.
    const started = Date.now();
    let wentDown = false;
    const poll = async () => {
      try {
        if ((await fetch('/healthz', {cache: 'no-store'})).ok && (wentDown || Date.now() - started > 20000)) return location.reload();
      } catch (error) { wentDown = true; }
      if (Date.now() - started < 120000) setTimeout(poll, 1500); else setStatus(status, 'The gateway did not come back; check its log.', 'err');
    };
    setTimeout(poll, 1500);
  };

  // Other pages add to a section by name; fn(slotElement, {sections}) runs after every render.
  window.devboxSettings = {
    extend(section, fn) { (extensions[section] = extensions[section] || []).push(fn); },
  };

  (async () => {
    try { sections = (await api('/api/settings')).sections; await render(); }
    catch (error) { document.getElementById('error').textContent = error.message; }
  })();
})();
