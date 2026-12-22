// Adopt, detach and adoption requests, for the dashboard and the PM workspace. Every action is a user
// action: the server refuses these routes to agents. Names come from the server and go in with textContent.
(function () {
  const post = async (path, body) => {
    const res = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || 'Request failed');
    return data;
  };
  const path = (name) => '/api/sessions/' + encodeURIComponent(name);
  const el = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };
  const parentOf = (s) => String(s.parent || '').split(':')[0];

  // Picks a session to link under `parent` (a PM) from the sessions that are free to move.
  async function adopt(parent, done) {
    const list = await (await fetch('/api/sessions')).json();
    const options = list.filter((s) => s.name !== parent && s.kind !== 'shell' && (parentOf(s) !== parent || s.parent_gone));
    pick('Adopt a session under ' + parent, options, (s) => s.name + (s.parent && !s.parent_gone ? ' (now under ' + parentOf(s) + ')' : s.parent_gone ? ' (parent ended)' : ''),
      (s) => 'Make ' + s.name + ' a child of ' + parent + '? ' + parent + ' will be able to end it and wait on it.',
      async (s) => { await post(path(s.name) + '/adopt', {parent}); done && done(); });
  }

  // Picks a PM for `child`: the dashboard's "Adopt…" on a card.
  async function joinPm(child, done) {
    const list = await (await fetch('/api/sessions')).json();
    pick('Put ' + child + ' under a session', list.filter((s) => s.name !== child && s.kind !== 'shell'), (s) => s.name,
      (s) => 'Make ' + child + ' a child of ' + s.name + '? ' + s.name + ' will be able to end it and wait on it.',
      async (s) => { await post(path(child) + '/adopt', {parent: s.name}); done && done(); });
  }

  async function detach(child, parent, done) {
    if (!confirm('Detach ' + child + ' from ' + parent + '? It keeps running and moves to the top level.')) return;
    try { await post(path(child) + '/detach'); done && done(); } catch (e) { alert(e.message); }
  }

  function pick(title, options, label, confirmText, run) {
    const dialog = el('dialog', undefined, 'ws-adopt');
    const select = el('select');
    for (const s of options) {
      const o = el('option', label(s));
      o.value = s.name;
      select.append(o);
    }
    const error = el('div', '', 'muted');
    const go = el('button', 'Adopt', 'btn');
    const cancel = el('button', 'Cancel', 'btn');
    cancel.onclick = () => dialog.close();
    go.onclick = async () => {
      const s = options.find((o) => o.name === select.value);
      if (!s || !confirm(confirmText(s))) return;
      try { await run(s); dialog.close(); } catch (e) { error.textContent = e.message; }
    };
    dialog.onclose = () => dialog.remove();
    dialog.append(el('strong', title), select, error, go, cancel);
    if (!options.length) { go.disabled = true; error.textContent = 'No sessions to choose from'; }
    document.body.append(dialog);
    dialog.showModal();
  }

  // Cards for the requests a PM's page shows ("billing-hotfix asks to join pm-billing"): polled, because
  // requests live on the gateway and do not ride the tree stream.
  function watchRequests(pm, anchor) {
    const box = el('div', undefined, 'ws-requests');
    anchor.parentNode.insertBefore(box, anchor);
    const tick = async () => {
      try {
        const {requests} = await (await fetch(path(pm) + '/membership')).json();
        box.replaceChildren(...requests.map((r) => card(pm, r, tick)));
      } catch (e) { /* the next tick retries */ }
    };
    tick();
    setInterval(tick, 5000);
  }

  function card(pm, r, refresh) {
    const c = el('div', undefined, 'ws-request');
    c.append(el('span', r.direction === 'child' ? r.child + ' asks to join ' + pm : pm + ' wants to adopt ' + r.child));
    const answer = (verb, text) => {
      const b = el('button', text, 'btn');
      b.onclick = async () => {
        if (verb === 'accept' && !confirm('Make ' + r.child + ' a child of ' + pm + '? ' + pm + ' will be able to end it and wait on it.')) return;
        try { await post(path(pm) + '/membership/' + verb, {id: r.id}); } catch (e) { alert(e.message); }
        refresh();
      };
      return b;
    };
    c.append(answer('accept', 'Accept'), answer('decline', 'Decline'));
    return c;
  }

  window.devboxMembership = {adopt, joinPm, detach, watchRequests};
})();
