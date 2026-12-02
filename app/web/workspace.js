// The PM workspace: a rail of child sessions with live status, and a main-area pane for the
// selected child. Everything an agent wrote is set with textContent; plans go through
// devboxWorkspaceModel.parseMarkdown, which keeps no raw HTML.
(function () {
  const M = window.devboxWorkspaceModel;
  const PEEK_RENEW = 10000;
  let prBadgeHook = null;

  window.devboxWorkspace = {
    // The slot for PR badges. fn(pr, node, where) -> Node | string | null, where is 'rail' or 'header'.
    // Return null to fall back to the plain label.
    registerPrBadge(fn) { prBadgeHook = fn; rerender(); },
  };

  const el = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };

  let ctx, state = null, selected = null, mode = 'pm', stream = null, peekTimer = null, peekChild = null;
  const expanded = new Set();
  let rail, pane, term, header, cards, termBox, frame, frameNote, queue, linksBox, shellBox, shellFrame, shellTitle, formBox, lastText = {};
  let seenOpen = 0, shellShown = null;
  let typingChild = null, typingHolder = null, typingTimer = null, modal = null;
  const viewer = (crypto.randomUUID && crypto.randomUUID()) || String(Math.random());

  function start(options) {
    ctx = options;  // {pm, prefs, term, rail, pane, panel, showBrowser, hideBrowser, onMode}
    rail = ctx.rail;
    pane = ctx.pane;
    term = ctx.term;
    const q = new URLSearchParams(location.search);
    selected = q.get('child') || null;
    mode = selected ? 'child' : 'pm';
    buildPane();
    connect();
    // The shared browser is a main-area view: its panel opening or closing re-renders the workspace.
    new MutationObserver(() => { if (!ctx.panel.hidden && state) seenOpen = M.lastRemoteOpen(state); syncPeek(); rerender(); })
      .observe(ctx.panel, {attributes: true, attributeFilter: ['hidden']});
    document.addEventListener('visibilitychange', () => syncPeek());
    addEventListener('popstate', () => {
      const c = new URLSearchParams(location.search).get('child');
      select(c, false);
    });
  }

  // --- stream --------------------------------------------------------------
  function connect() {
    if (stream) stream.close();
    stream = new EventSource('/api/sessions/' + encodeURIComponent(ctx.pm) + '/tree/events?depth=' + (ctx.depth || 3));
    for (const kind of ['snapshot', 'patch']) {
      stream.addEventListener(kind, (e) => {
        try { state = M.reduce(state, kind, JSON.parse(e.data)); } catch (err) { console.error(err); return; }
        if (kind === 'snapshot' && !seenOpen) seenOpen = M.lastRemoteOpen(state);  // pages opened before this one don't count
        rerender();
      });
    }
    // EventSource reconnects by itself; the server answers each connection with a fresh snapshot.
  }

  let queued = false;
  function rerender() {
    if (queued || !state) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; render(); });
  }

  // --- selection -----------------------------------------------------------
  function setUrl(child) {
    const url = new URL(location.href);
    if (child) url.searchParams.set('child', child); else url.searchParams.delete('child');
    url.searchParams.delete('from');
    history.replaceState(null, '', url);
  }

  function select(child, remember = true) {
    if (ctx.panel && !ctx.panel.hidden) ctx.hideBrowser();
    selected = child;
    mode = child ? 'child' : 'pm';
    if (remember) setUrl(child);
    ctx.onMode && ctx.onMode(mode);
    render();
    syncPeek();
  }
  function showQueue() {
    if (ctx.panel && !ctx.panel.hidden) ctx.hideBrowser();
    selected = null;
    mode = 'prompts';
    setUrl(null);
    ctx.onMode && ctx.onMode(mode);
    render();
    syncPeek();
  }

  // --- rendering -----------------------------------------------------------
  function render() {
    if (!state) return;
    if (selected && !M.selectable(state, selected)) {
      // The child ended (or never existed): fall back to the PM.
      selected = null;
      if (mode === 'child') { mode = 'pm'; setUrl(null); ctx.onMode && ctx.onMode(mode); syncPeek(); }
    }
    renderRail();
    const browserOpen = !!ctx.panel && !ctx.panel.hidden;
    pane.hidden = mode === 'pm' || browserOpen;
    term.hidden = mode !== 'pm' || browserOpen;
    if (browserOpen) return;
    const shell = mode === 'child' && state.nodes[selected] && state.nodes[selected].kind === 'shell';
    sections({head: mode === 'child' && !shell, cards: mode === 'child' && !shell, links: mode === 'child' && !shell,
      term: mode === 'child' && !shell, queue: mode === 'prompts', shell, form: mode === 'new'});
    if (shell) renderShell();
    else if (mode === 'child') renderChild();
    else if (mode === 'prompts') renderQueue();
    else if (mode === 'new') renderForm();
  }

  function sections(show) {
    header.hidden = !show.head;
    cards.hidden = !show.cards;
    linksBox.hidden = !show.links;
    termBox.hidden = !show.term || !!ctx.prefs.get(hideKey(), false);
    queue.hidden = !show.queue;
    shellBox.hidden = !show.shell;
    formBox.hidden = !show.form;
  }

  function dot(state_) {
    const d = el('span', M.GLYPH[state_] || '?', 'ws-dot');
    d.dataset.state = state_;
    return d;
  }

  function prSlot(node, where) {
    const slot = el('span', undefined, 'ws-pr');
    slot.dataset.slot = 'pr';
    let made = null;
    if (prBadgeHook && node.pr) {
      try { made = prBadgeHook(node.pr, node, where); } catch (e) { console.error(e); }
    }
    if (made === null || made === undefined) {
      const label = M.prLabel(node.pr);
      if (label) {
        if (label.url) { made = el('a', label.text); made.href = label.url; made.target = '_blank'; made.rel = 'noopener'; }
        else made = el('span', label.text);
        made.className = 'ws-pr-label';
        made.title = label.title;
      }
    }
    if (made) slot.append(typeof made === 'string' ? document.createTextNode(made) : made);
    return slot;
  }

  function railButton(label, active, onclick) {
    const b = el('button', undefined, 'ws-row');
    b.type = 'button';
    b.classList.toggle('active', active);
    b.onclick = onclick;
    if (label) b.append(label);
    return b;
  }

  function renderRail() {
    const now = Date.now() / 1000;
    const out = document.createDocumentFragment();
    const count = M.promptCount(state.nodes, state.root);
    const pq = railButton(null, mode === 'prompts', showQueue);
    pq.append(el('span', '⚑', 'ws-dot'), el('span', 'Prompts', 'ws-name'), el('span', count ? String(count) : '', 'ws-count'));
    out.append(pq);

    const rootNode = state.nodes[state.root];
    const pm = railButton(null, mode === 'pm', () => select(null));
    pm.append(dot(rootNode.state), el('span', (rootNode.title || state.root) + ' (this session)', 'ws-name'));
    out.append(pm);

    for (const row of M.railRows(state, expanded)) {
      const n = row.node;
      const wrap = el('div', undefined, 'ws-item');
      wrap.style.paddingLeft = row.depth * 14 + 'px';
      if (row.descendants) {
        const t = el('button', row.open ? '▾' : '▸', 'ws-twist');
        t.type = 'button';
        t.title = row.open ? 'Collapse' : 'Expand ' + row.descendants + ' below';
        t.onclick = () => { if (expanded.has(row.name)) expanded.delete(row.name); else expanded.add(row.name); render(); };
        wrap.append(t);
      }
      const b = railButton(null, mode === 'child' && selected === row.name, () => select(row.name));
      b.dataset.child = row.name;
      b.append(dot(row.open || !row.descendants ? n.state : row.aggregateState));
      const main = el('span', undefined, 'ws-main');
      const top = el('span', undefined, 'ws-top');
      top.append(el('span', n.title || row.name, 'ws-name'));
      if ((n.prompts || []).length) top.append(el('span', '⚑ ' + n.prompts.length, 'ws-count'));
      if (n.unread) top.append(el('span', '✉ ' + n.unread, 'ws-count'));
      if (n.last_remote_open) {
        const globe = el('span', '🌐');
        globe.title = 'Opened a page in the shared browser';
        top.append(globe);
      }
      main.append(top);
      const sub = el('span', undefined, 'ws-sub');
      sub.append(prSlot(n, 'rail'));
      const when = M.ago(n.last_activity_at, now);
      if (when) sub.append(el('span', when));
      if (row.descendants && !row.open) sub.append(el('span', row.descendants + ' below: ' + row.aggregate));
      if (n.connection && n.connection !== 'connected') sub.append(el('span', n.connection));
      main.append(sub);
      b.append(main);
      wrap.append(b);
      out.append(wrap);
    }
    out.append(el('div', 'Shells', 'ws-section'));
    for (const sh of M.shells(state)) {
      const b = railButton(null, mode === 'child' && selected === sh.name, () => select(sh.name));
      b.dataset.child = sh.name;
      b.append(el('span', '>_', 'ws-dot'), el('span', sh.name, 'ws-name'));
      out.append(b);
    }
    const actions = el('div', undefined, 'ws-rail-actions');
    actions.append(action('+ Shell', openShell), action('+ New child…', () => { selected = null; mode = 'new'; setUrl(null); ctx.onMode && ctx.onMode(mode); render(); syncPeek(); }));
    out.append(actions);
    const open = M.lastRemoteOpen(state);
    const br = railButton(null, !!ctx.panel && !ctx.panel.hidden, () => (ctx.panel.hidden ? ctx.showBrowser() : ctx.hideBrowser()));
    br.dataset.tab = 'browser';
    br.append(el('span', '🌐', 'ws-dot'), el('span', 'Browser', 'ws-name'));
    if (open > seenOpen && ctx.panel.hidden) {
      const dot_ = el('span', '●', 'ws-count');
      dot_.title = 'A child opened a page here';
      br.append(dot_);
    }
    out.append(br);
    if (state.ended.length) {
      const d = el('details', undefined, 'ws-ended');
      d.append(el('summary', 'Ended (' + state.ended.length + ')'));
      for (const n of state.ended) d.append(el('div', n.title || n.name, 'ws-sub'));
      out.append(d);
    }
    rail.replaceChildren(out);
  }

  // --- child pane ----------------------------------------------------------
  function buildPane() {
    header = el('div', undefined, 'ws-head');
    cards = el('div', undefined, 'ws-cards');
    queue = el('div', undefined, 'ws-queue');
    termBox = el('div', undefined, 'ws-term');
    frame = document.createElement('iframe');
    frame.title = 'Read-only terminal';
    frame.className = 'ws-frame';
    frameNote = el('div', '', 'muted ws-note');
    frame.addEventListener('load', () => watchClicks());
    termBox.append(frameNote, frame);
    linksBox = el('div', undefined, 'ws-links');
    shellBox = el('div', undefined, 'ws-shell');
    shellTitle = el('div', undefined, 'ws-title');
    shellFrame = document.createElement('iframe');
    shellFrame.title = 'Shell';
    shellFrame.className = 'ws-frame';
    shellFrame.allow = 'clipboard-read; clipboard-write';
    shellBox.append(shellTitle, shellFrame);
    formBox = el('div', undefined, 'ws-form');
    pane.append(header, linksBox, cards, queue, termBox, shellBox, formBox);
  }

  const hideKey = () => 'ws.' + ctx.pm + '.hideTerminal';

  function renderChild() {
    const n = state.nodes[selected];
    const text = JSON.stringify(n);
    if (lastText.child === selected && lastText.node === text) return;
    lastText = {child: selected, node: text};

    const h = document.createDocumentFragment();
    const title = el('div', undefined, 'ws-title');
    title.append(dot(n.state), el('strong', n.title || n.name), el('span', n.title ? n.name : '', 'muted'));
    const bar = el('div', undefined, 'ws-bar');
    const parts = [n.state + (n.agents && n.agents[0] ? ' · ' + n.agents[0].agent : '')];
    if (n.branch) parts.push(n.branch);
    bar.append(el('span', parts.join(' · ')), prSlot(n, 'header'));
    if (n.unread) bar.append(el('span', '✉ ' + n.unread));
    const actions = el('div', undefined, 'ws-actions');
    const full = el('a', 'Open full terminal ↗', 'btn');
    full.href = '/view/' + encodeURIComponent(n.name) + '?from=' + encodeURIComponent(ctx.pm);
    const hide = el('button', ctx.prefs.get(hideKey(), false) ? 'Show terminal ▾' : 'Hide terminal ▴', 'btn');
    hide.type = 'button';
    hide.onclick = () => { ctx.prefs.set(hideKey(), !ctx.prefs.get(hideKey(), false)); lastText = {}; render(); syncPeek(); };
    const t = M.typing(n, typingChild === n.name);
    const type = el('button', 'Type here', 'btn');
    type.type = 'button';
    type.disabled = !t.canType;
    type.title = t.canType ? 'Open a writable terminal for this child' : (t.note || 'This child is not connected');
    type.onclick = () => openTyping(n.name);
    actions.append(type, full, hide);
    h.append(title, bar, actions);
    if (t.note) h.append(el('div', t.note, 'ws-note-typing'));
    header.replaceChildren(h);

    const c = document.createDocumentFragment();
    for (const p of n.prompts || []) c.append(renderCard(p));
    if (!(n.prompts || []).length) c.append(el('div', 'No pending prompt.', 'muted ws-none'));
    cards.replaceChildren(c);
    termBox.hidden = !!ctx.prefs.get(hideKey(), false);
    renderLinks(n);
  }

  function renderQueue() {
    const all = [];
    for (const n of M.descendants(state.nodes, state.root)) for (const p of n.prompts || []) all.push([n, p]);
    all.sort((a, b) => (a[1].created_at || 0) - (b[1].created_at || 0));
    const out = document.createDocumentFragment();
    out.append(el('div', all.length ? all.length + ' pending · oldest first' : 'Nothing is waiting for you.', 'muted'));
    for (const [n, p] of all) {
      const wrap = el('div', undefined, 'ws-queue-item');
      const open = el('button', 'Open ' + (n.title || n.name), 'btn');
      open.type = 'button';
      open.onclick = () => select(n.name);
      wrap.append(open, renderCard(p, n));
      out.append(wrap);
    }
    queue.replaceChildren(out);
  }

  // --- actions: shells, New child, links --------------------------------------
  function action(label, onclick) {
    const b = el('button', label, 'btn');
    b.type = 'button';
    b.onclick = onclick;
    return b;
  }

  async function post(path, body) {
    const res = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
    const data = await res.json().catch(() => ({}));
    return {ok: res.ok, data};
  }

  async function openShell() {
    const r = await post('/api/sessions/' + encodeURIComponent(ctx.pm) + '/shell');
    if (!r.ok) { alert('Could not open a shell: ' + ((r.data && r.data.error) || 'failed')); return; }
    select(r.data.name);
  }

  async function renderShell() {
    const name = selected;
    const sh = state.nodes[name];
    const t = document.createDocumentFragment();
    t.append(el('strong', name), el('span', sh.environment ? ' · ' + sh.environment : '', 'muted'));
    const end = action('End shell', async () => {
      if (!confirm('End shell "' + name + '"? Its terminal and anything running in it are closed.')) return;
      await fetch('/api/sessions/' + encodeURIComponent(name), {method: 'DELETE'});
      shellShown = null;
      shellFrame.removeAttribute('src');
      select(null);
    });
    const full = el('a', 'Open full page ↗', 'btn');
    full.href = '/view/' + encodeURIComponent(name) + '?from=' + encodeURIComponent(ctx.pm);
    const keep = action('Close view', () => select(null));
    keep.title = 'The shell keeps running; open it again from Shells';
    t.append(full, keep, end);
    shellTitle.replaceChildren(t);
    if (shellShown === name) return;
    shellShown = name;
    shellFrame.removeAttribute('src');
    const res = await fetch('/api/sessions/' + encodeURIComponent(name));
    const info = await res.json().catch(() => ({}));
    if (shellShown === name && res.ok) shellFrame.src = '/s/' + (info.port - 7690) + '/';
  }

  function renderForm() {
    if (formBox.firstChild) return;  // keep what the user typed while the stream updates
    const f = el('form', undefined, 'ws-newform');
    f.append(el('strong', 'New child of ' + ctx.pm));
    const field = (label, node) => { const l = el('label', label); l.append(node); f.append(l); return node; };
    const input = (name, placeholder) => { const i = el('input'); i.name = name; i.placeholder = placeholder || ''; return i; };
    const select_ = (name, values) => { const s_ = el('select'); s_.name = name; for (const [v, t] of values) { const o = el('option', t); o.value = v; s_.append(o); } return s_; };
    field('Name (optional)', input('name', 'generated from the parent when empty'));
    const agent = field('Agent', select_('agent', [['claude', 'Claude'], ['codex', 'Codex']]));
    field('Model (optional)', input('model', 'opus, sonnet, haiku or a codex model'));
    const mode_ = field('Permission mode', select_('permission_mode', [['', 'default'], ['plan', 'plan'], ['auto', 'auto']]));
    field('Worktree branch (optional)', input('worktree', 'feat/x: a new worktree beside the parent’s repository'));
    field('Working directory (optional)', input('cwd', 'instead of a worktree'));
    const prompt = el('textarea'); prompt.name = 'prompt'; prompt.rows = 6;
    field('Prompt', prompt);
    agent.onchange = () => { mode_.disabled = agent.value !== 'claude'; if (mode_.disabled) mode_.value = ''; };
    const msg = el('div', '', 'ws-error');
    const row = el('div', undefined, 'ws-actions');
    const go = el('button', 'Start child', 'btn');
    go.type = 'submit';
    row.append(go, action('Cancel', () => { formBox.replaceChildren(); select(null); }));
    f.append(row, msg);
    f.onsubmit = async (e) => {
      e.preventDefault();
      msg.textContent = '';
      let body;
      try { body = M.spawnBody(ctx.pm, Object.fromEntries(new FormData(f))); } catch (err) { msg.textContent = err.message; return; }
      go.disabled = true;
      try {
        const r = await post('/api/spawn', body);
        if (!r.ok) { msg.textContent = (r.data && r.data.error) || 'Could not start the child'; return; }
        formBox.replaceChildren();
        select(r.data.name);
      } finally { go.disabled = false; }
    };
    formBox.append(f);
  }

  // Links an agent asked this viewer to open; claim-once, as in the sidebar's list for this session.
  let linksFor = null;
  async function renderLinks(n) {
    if (!n.links) { linksFor = null; linksBox.replaceChildren(); return; }
    const child = n.name;
    linksFor = child;
    const res = await fetch('/api/sessions/' + encodeURIComponent(child) + '/links?viewer=' + viewer + '&active=1');
    const data = await res.json().catch(() => ({links: []}));
    if (linksFor !== child) return;
    const out = document.createDocumentFragment();
    if ((data.links || []).length) out.append(el('div', 'Links from agents', 'muted'));
    for (const item of data.links || []) {
      const row = el('div', undefined, 'ws-link');
      row.append(el('span', item.url));
      const b = action('Open link', async () => {
        const tab = window.open('about:blank', '_blank');  // inside the click, so it isn't blocked
        const claim = await post('/api/sessions/' + encodeURIComponent(child) + '/links/claim', {id: item.id, viewer});
        if (!claim.ok || !claim.data.claimed) { if (tab) tab.close(); return; }
        if (tab) { tab.opener = null; tab.location = claim.data.url; }
        await post('/api/sessions/' + encodeURIComponent(child) + '/links/ack', {id: item.id, viewer, status: tab ? 'opened' : 'blocked'});
        renderLinks(state.nodes[child] || n);
      });
      row.append(b);
      out.append(row);
    }
    linksBox.replaceChildren(out);
  }

  // --- Type here: a writable terminal in a modal ------------------------------
  // The page holds the child's user-typing lease while it is open (renewed every 10 s, released on
  // close). Opening it is audited. The read-only view pauses; prompt buttons stay off in every tab.
  async function lease(child, path = 'typing') {
    const r = await post('/api/sessions/' + encodeURIComponent(child) + '/' + path, {holder: typingHolder, via: ctx.pm});
    return r;
  }

  function watchClicks() {  // a click in the read-only view opens the modal, like Type here
    try {
      const doc = frame.contentDocument;
      if (!doc || doc.__wsClick) return;
      doc.__wsClick = true;
      doc.addEventListener('click', () => { if (selected && M.typing(state.nodes[selected], false).canType) openTyping(selected); });
    } catch {}
  }
  
  async function openTyping(child) {
    if (typingChild) return;
    typingHolder = 'tab-' + ((crypto.randomUUID && crypto.randomUUID()) || Math.random());
    const r = await lease(child);
    if (!r.ok) {
      typingHolder = null;
      alert(r.data && r.data.reason === 'user typing' ? 'Someone else is typing into ' + child + ' in another view.' : 'Could not start typing: ' + ((r.data && r.data.error) || 'failed'));
      return;
    }
    typingChild = child;
    const info = await (await fetch('/api/sessions/' + encodeURIComponent(child))).json().catch(() => ({}));
    const node = state.nodes[child] || {};
    modal = el('div', undefined, 'ws-modal');
    modal.setAttribute('role', 'dialog');
    const box = el('div', undefined, 'ws-modal-box');
    const bar = el('div', undefined, 'ws-modal-bar');
    const close = action('✕', () => closeTyping());
    close.title = 'Close (Esc)';
    bar.append(el('strong', 'Typing into ' + (node.title || child) + ' · pane ' + ((node.agents && node.agents[0] && node.agents[0].pane) || '0')),
      el('span', 'Esc closes this and returns to the read-only view', 'muted'), close);
    const term_ = document.createElement('iframe');
    term_.className = 'ws-frame';
    term_.title = 'Terminal';
    term_.allow = 'clipboard-read; clipboard-write';
    term_.src = '/s/' + (info.port - 7690) + '/';
    term_.addEventListener('load', () => {
      try { term_.contentWindow.focus(); term_.contentDocument.addEventListener('keydown', onEsc, true); } catch {}
    });
    box.append(bar, term_);
    modal.append(box);
    document.body.append(modal);
    document.addEventListener('keydown', onEsc, true);
    typingTimer = setInterval(async () => {
      const again = await lease(child).catch(() => ({ok: false}));
      if (!again.ok) closeTyping(true);  // the lease lapsed or another view took it
    }, 10000);
    syncPeek();
    lastText = {};
    render();
  }

  function onEsc(e) {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    closeTyping();
  }

  async function closeTyping(lost) {
    if (!typingChild) return;
    const child = typingChild;
    clearInterval(typingTimer);
    typingTimer = null;
    document.removeEventListener('keydown', onEsc, true);
    modal.remove();
    modal = null;
    typingChild = null;
    if (!lost) await lease(child, 'typing/release').catch(() => {});
    typingHolder = null;
    lastText = {};
    render();
    syncPeek();
  }
  // A page that goes away releases its lease; otherwise it lapses after 30 s.
  addEventListener('pagehide', () => {
    if (typingChild) fetch('/api/sessions/' + encodeURIComponent(typingChild) + '/typing/release', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({holder: typingHolder}), keepalive: true});
  });

  // --- read-only terminal --------------------------------------------------
  // One listener at a time: the selected child's. A different child, a hidden terminal, a
  // hidden tab or another view all stop renewing, and the server stops the idle listener.
  function wantPeek() {
    const node = state && state.nodes[selected];
    return mode === 'child' && node && node.kind !== 'shell' && !typingChild && !(ctx.panel && !ctx.panel.hidden) &&
      !ctx.prefs.get(hideKey(), false) && document.visibilityState === 'visible';
  }

  async function renew(child) {
    try {
      const res = await fetch('/api/sessions/' + encodeURIComponent(child) + '/peek', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
      const data = await res.json().catch(() => ({}));
      if (peekChild !== child) return;  // the selection moved on while this was in flight
      if (!res.ok) { frameNote.textContent = 'Terminal unavailable: ' + (data.error || res.status); frame.removeAttribute('src'); return; }
      frameNote.textContent = '';
      if (frame.getAttribute('src') !== data.path) frame.src = data.path;
      watchClicks();
    } catch (e) {
      if (peekChild === child) frameNote.textContent = 'Terminal unavailable: ' + e.message;
    }
  }

  function syncPeek() {
    if (!ctx) return;
    const child = wantPeek() ? selected : null;
    if (child === peekChild) return;
    clearInterval(peekTimer);
    peekTimer = null;
    peekChild = child;
    frame.removeAttribute('src');  // switching replaces the connection
    frameNote.textContent = '';
    if (!child) return;
    renew(child);
    peekTimer = setInterval(() => renew(child), PEEK_RENEW);
  }

  // --- prompt cards (read-only: answering happens in the terminal) ----------
  function renderMarkdown(src) {
    const root = el('div', undefined, 'ws-md');
    const fill = (parent, inlines) => {
      for (const i of inlines) {
        let node;
        if (i.t === 'text') node = document.createTextNode(i.text);
        else if (i.t === 'link') { node = el('a', i.text); node.href = i.href; node.target = '_blank'; node.rel = 'noopener noreferrer'; }
        else node = el({code: 'code', strong: 'strong', em: 'em'}[i.t], i.text);
        parent.append(node);
      }
    };
    for (const b of M.parseMarkdown(src)) {
      if (b.t === 'h') { const h = el('h' + Math.min(b.level + 2, 6)); fill(h, b.inline); root.append(h); }
      else if (b.t === 'p') { const p = el('p'); fill(p, b.inline); root.append(p); }
      else if (b.t === 'pre') root.append(el('pre', b.text));
      else if (b.t === 'list') {
        const l = el(b.ordered ? 'ol' : 'ul');
        for (const item of b.items) { const li = el('li'); fill(li, item); l.append(li); }
        root.append(l);
      }
    }
    return root;
  }

  function choiceButtons(choices) {
    const wrap = el('div', undefined, 'ws-choices');
    for (const c of choices) {
      const b = el('button', c.digit + '  ' + c.label, 'btn ws-choice');
      b.type = 'button';
      b.disabled = true;
      b.title = 'Answer in the terminal';
      wrap.append(b);
    }
    return wrap;
  }

  function renderCard(prompt, node) {
    const m = M.cardModel(prompt);
    const card = el('section', undefined, 'ws-card');
    card.dataset.type = m.type;
    const lock = node ? M.typing(node, typingChild === node.name) : null;
    if (lock && lock.locked) card.dataset.locked = '';
    const head = el('div', undefined, 'ws-card-head');
    head.append(el('strong', m.title), el('span', [node && (node.title || node.name), m.agent, M.ago(prompt.created_at, Date.now() / 1000)].filter(Boolean).join(' · '), 'muted'));
    card.append(head);
    if (lock && lock.locked) card.append(el('div', lock.note, 'muted ws-note-typing'));
    if (m.context) {
      const d = el('details', undefined, 'ws-why');
      d.append(el('summary', 'Why it’s asking'), el('div', m.context));
      card.append(d);
    }
    if (m.plan !== undefined) {
      const plan = el('div', undefined, 'ws-plan');
      plan.append(renderMarkdown(m.plan));
      card.append(plan);
    }
    if (m.command !== undefined) {
      if (m.summary) card.append(el('div', m.summary));
      card.append(el('pre', m.command, 'ws-command'));
    }
    if (m.questions) card.append(questionSteps(m.questions));
    if (m.choices) card.append(choiceButtons(m.choices));
    return card;
  }

  function questionSteps(questions) {
    const box = el('div');
    const steps = el('div', undefined, 'ws-steps');
    const body = el('div');
    let active = 0;
    const show = () => {
      [...steps.children].forEach((b, i) => b.classList.toggle('active', i === active));
      const q = questions[active];
      const out = document.createDocumentFragment();
      out.append(el('div', q.question, 'ws-q'));
      for (const o of q.options) {
        const row = el('button', undefined, 'ws-option');
        row.type = 'button';
        row.disabled = true;
        row.title = 'Answer in the terminal';
        row.append(el('span', (q.multi ? '☐ ' : '') + o.digit, 'ws-digit'), el('span', o.label, 'ws-label'));
        if (o.description) row.append(el('span', o.description, 'muted ws-desc'));
        out.append(row);
      }
      const other = el('button', undefined, 'ws-option');
      other.type = 'button';
      other.disabled = true;
      other.append(el('span', String(q.options.length + 1), 'ws-digit'), el('span', 'Type something', 'ws-label'));
      out.append(other);
      body.replaceChildren(out);
    };
    if (questions.length > 1) {
      questions.forEach((q, i) => {
        const b = el('button', q.header || 'Question ' + (i + 1), 'btn');
        b.type = 'button';
        b.onclick = () => { active = i; show(); };
        steps.append(b);
      });
      box.append(steps);
    }
    box.append(body);
    if (questions.length) show();
    return box;
  }

  window.devboxWorkspace.start = start;
  window.devboxWorkspace.select = select;
})();
