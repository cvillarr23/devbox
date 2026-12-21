// The user's Needs-me list: the model shared by the sidebar widget (one session's items) and the PM
// workspace's rolled-up panel (a subtree's items, each tagged with its session). Open items that
// share a key are one row, and ticking that row closes every item in it. Agent text is only ever
// set with textContent; links go through safeUrl.
(function (root) {
  const KINDS = ['do', 'check', 'decide'];
  const isOpen = (i) => (i.state || 'open') === 'open';
  const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\//i.test(u) ? u : '');

  // Open items as rows, in list order: one row per item, except that items sharing a key join the
  // row of the first of them. SESSION tags items that carry none (a single session's read).
  function rows(items, session) {
    const out = [], byKey = new Map();
    for (const raw of items || []) {
      if (!isOpen(raw)) continue;
      const item = raw.session ? raw : {...raw, session: session || null};
      const row = item.key && byKey.get(item.key);
      if (row) { row.items.push(item); continue; }
      const made = {id: item.session + '/' + item.id, key: item.key || '', kind: KINDS.includes(item.kind) ? item.kind : 'do', items: [item]};
      if (item.key) byKey.set(item.key, made);
      out.push(made);
    }
    return out.map((r) => ({...r, sessions: [...new Set(r.items.map((i) => i.session))]}));
  }

  // The PM panel's sections: decide first, then do and check.
  function sections(list) {
    return {decide: list.filter((r) => r.kind === 'decide'), work: list.filter((r) => r.kind !== 'decide')};
  }

  // Closed items, newest first: all of them, or at most LIMIT.
  function closed(items, session, limit = 0) {
    const out = (items || []).filter((i) => !isOpen(i)).map((i) => (i.session ? i : {...i, session: session || null}))
      .sort((a, b) => (b.done_at || b.updated_at || 0) - (a.done_at || a.updated_at || 0));
    return limit ? out.slice(0, limit) : out;
  }

  // {session: ops} that set STATE on every item of ROWITEMS. No base_v: a tick changes only the
  // state, so it never loses to an agent's edit of the text, and a repeated tick changes nothing.
  function stateOps(rowItems, state) {
    return bySession(rowItems, (i) => ({op: 'update', id: i.id, fields: {state}}));
  }

  // The key two rows share once merged (one either already has, else a new one), and the
  // {session: ops} that give it to every member. Each op names the version the panel saw, so a
  // member re-keyed or edited meanwhile fails the merge (409) instead of being overwritten; a
  // member that already has the key changes nothing but is still checked.
  function mergeOps(a, b) {
    const all = [...a.items, ...b.items];
    const first = a.items[0];
    const key = a.key || b.key || 'merge:' + first.session + '/' + first.id;
    return {key, ops: bySession(all, (i) => ({op: 'update', id: i.id, base_v: i.v, fields: {key}}))};
  }

  // A Map, so a session named like an Object property (constructor, __proto__) groups safely.
  function bySession(items, op) {
    const out = new Map();
    for (const i of items) {
      if (!out.has(i.session)) out.set(i.session, []);
      out.get(i.session).push(op(i));
    }
    return Object.fromEntries(out);
  }

  // The move ops that shift the displayed row at index AT one place up (DIR -1) or down (+1),
  // or [] at either end. ROWS are rows(ITEMS); every member of the row moves, in order, in front
  // of the first item of the row that follows it in the new order (or to the end).
  function moveOps(items, list, at, dir) {
    const to = at + dir;
    if (at < 0 || at >= list.length || to < 0 || to >= list.length) return [];
    const order = list.filter((_, i) => i !== at);
    order.splice(to, 0, list[at]);
    const next = order[to + 1];
    return list[at].items.map((i) => (next ? {op: 'move', id: i.id, before: next.items[0].id} : {op: 'move', id: i.id}));
  }

  // The sessions under ROOT, ROOT included, as the subtree read sees them: scratch shells left out.
  function treeSessions(nodes, rootName) {
    const out = [], seen = new Set();
    const walk = (name) => {
      const n = nodes[name];
      if (seen.has(name) || !n || (name !== rootName && n.kind === 'shell')) return;
      seen.add(name);
      out.push(name);
      for (const c of n.children || []) walk(c);
    };
    walk(rootName);
    return out;
  }

  // Open items in the tree under ROOT, from the nodes' needs_open counters.
  function treeCount(nodes, rootName) {
    return treeSessions(nodes, rootName).reduce((n, name) => n + (nodes[name].needs_open || 0), 0);
  }

  // A signature of the tree's needs revisions: when it moves, the rolled-up list is read again.
  function treeRevs(nodes, rootName) {
    return treeSessions(nodes, rootName).map((name) => name + ':' + ((nodes[name].widget_revs || {}).needs || 0)).join(',');
  }

  const plural = (n, one) => n + ' ' + one + (n === 1 ? '' : 's');
  function countText(prompts, items) {
    return [prompts ? plural(prompts, 'prompt') : '', items ? plural(items, 'item') : ''].filter(Boolean).join(' · ');
  }

  // --- DOM ----------------------------------------------------------------
  const el = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };
  const button = (text, title, onclick) => {
    const b = el('button', text, 'btn needs-mini');
    b.type = 'button';
    if (title) b.title = title;
    b.onclick = onclick;
    return b;
  };

  async function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try { await navigator.clipboard.writeText(text); return true; } catch {}
    }
    const t = el('textarea');
    t.value = text;
    document.body.append(t);
    t.select();
    try { return document.execCommand('copy'); } finally { t.remove(); }
  }

  function linkNode(href) {
    const a = el('a', 'open link ↗');
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.title = href;
    return a;
  }

  function commandChip(command) {
    const chip = el('span', undefined, 'needs-cmd');
    const code = el('code', command);
    const copy = button('copy', 'Copy the command', async () => { copy.textContent = (await copyText(command)) ? 'copied' : 'copy failed'; });
    chip.append(code, copy);
    return chip;
  }

  // Who added ITEM: "agent", "you", or with SOURCE the session (and "from X (ended)" when handed up).
  function origin(item, source) {
    const by = item.added_by || {};
    return item.handed_from ? 'from ' + item.handed_from.session + ' (ended)' : by.session === 'user' ? 'you' : source ? '' : 'agent';
  }

  // One row: a checkbox, the kind, the text, and below it the link, command, sources and actions.
  // opts: {source (show the owning session), now, ago, onTick(row, checked), actions(row) -> [Node]}
  function renderRow(row, opts = {}) {
    const first = row.items[0];
    const done = !isOpen(first);
    const wrap = el('div', undefined, 'needs-row' + (done ? ' done' : ''));
    wrap.dataset.row = row.id;
    const box = el('input');
    box.type = 'checkbox';
    box.checked = done;
    box.setAttribute('aria-label', (done ? 'Reopen: ' : 'Done: ') + (first.text || ''));
    box.onchange = () => opts.onTick && opts.onTick(row, box.checked, box);
    const main = el('div', undefined, 'needs-main');
    const line = el('div', undefined, 'needs-text');
    line.append(el('span', row.kind, 'needs-kind'), document.createTextNode(' ' + (first.text || '')));
    if (row.items.length > 1) {
      const n = el('span', '×' + row.items.length, 'needs-badge');
      n.title = row.items.length + ' items share the key ' + row.key + '; one tick closes them all';
      line.append(' ', n);
    }
    main.append(line);
    const sub = el('div', undefined, 'needs-sub');
    // A keyed row closes every member, so every member's distinct link and command is shown.
    for (const href of new Set(row.items.map((i) => safeUrl(i.link)).filter(Boolean))) sub.append(linkNode(href));
    for (const command of new Set(row.items.map((i) => i.command).filter(Boolean))) sub.append(commandChip(command));
    if (opts.source) for (const s of row.sessions) sub.append(el('span', s, 'needs-src'));
    for (const who of new Set(row.items.map((i) => origin(i, opts.source)).filter(Boolean))) sub.append(el('span', who));
    const when = opts.ago && opts.ago(done ? first.done_at || first.updated_at : first.created_at, opts.now || Date.now() / 1000);
    if (when) sub.append(el('span', when));
    if (first.note) sub.append(el('span', '“' + first.note + '”', 'needs-note'));
    if (row.key && opts.source) sub.append(el('span', 'key ' + row.key, 'needs-key'));
    for (const a of (opts.actions && opts.actions(row)) || []) sub.append(a);
    main.append(sub);
    wrap.append(box, main);
    return wrap;
  }

  // A closed item as a one-item row.
  const closedRow = (item) => ({id: item.session + '/' + item.id, key: item.key || '', kind: item.kind || 'do', items: [item], sessions: [item.session]});

  // PATCH each session's ops as the user. Returns the first failure ({status, data}, status 0 when
  // devbox could not be reached) or null. Sessions before a failure stay written.
  async function apply(opsBySession, fetchImpl = fetch) {
    for (const [session, ops] of Object.entries(opsBySession)) {
      let r;
      try {
        r = await fetchImpl('/api/sessions/' + encodeURIComponent(session) + '/widgets/needs', {
          method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ops})});
      } catch (e) {
        return {status: 0, data: {error: 'could not reach devbox (' + (e && e.message || e) + ')'}};
      }
      if (!r.ok) {
        let data = null;
        try { data = await r.json(); } catch {}
        return {status: r.status, data};
      }
    }
    return null;
  }

  root.devboxNeeds = {KINDS, isOpen, rows, sections, closed, closedRow, stateOps, mergeOps, moveOps, treeSessions, treeCount, treeRevs,
    countText, renderRow, button, commandChip, apply, safeUrl};
  if (typeof module !== 'undefined') module.exports = root.devboxNeeds;
})(typeof window === 'undefined' ? globalThis : window);
