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
  let rail, pane, term, header, cards, termBox, frame, frameNote, queue, lastText = {};

  function start(options) {
    ctx = options;  // {pm, prefs, term, rail, pane, onMode}
    rail = ctx.rail;
    pane = ctx.pane;
    term = ctx.term;
    const q = new URLSearchParams(location.search);
    selected = q.get('child') || null;
    mode = selected ? 'child' : 'pm';
    buildPane();
    connect();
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
    selected = child;
    mode = child ? 'child' : 'pm';
    if (remember) setUrl(child);
    ctx.onMode && ctx.onMode(mode);
    render();
    syncPeek();
  }
  function showQueue() {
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
    pane.hidden = mode === 'pm';
    term.hidden = mode !== 'pm';
    if (mode === 'child') renderChild();
    if (mode === 'prompts') renderQueue();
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
    termBox.append(frameNote, frame);
    pane.append(header, cards, queue, termBox);
  }

  const hideKey = () => 'ws.' + ctx.pm + '.hideTerminal';

  function renderChild() {
    queue.hidden = true;
    header.hidden = cards.hidden = false;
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
    actions.append(full, hide);
    h.append(title, bar, actions);
    header.replaceChildren(h);

    const c = document.createDocumentFragment();
    for (const p of n.prompts || []) c.append(renderCard(p));
    if (!(n.prompts || []).length) c.append(el('div', 'No pending prompt.', 'muted ws-none'));
    cards.replaceChildren(c);
    termBox.hidden = !!ctx.prefs.get(hideKey(), false);
  }

  function renderQueue() {
    header.hidden = cards.hidden = termBox.hidden = true;
    queue.hidden = false;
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

  // --- read-only terminal --------------------------------------------------
  // One listener at a time: the selected child's. A different child, a hidden terminal, a
  // hidden tab or another view all stop renewing, and the server stops the idle listener.
  function wantPeek() {
    return mode === 'child' && selected && !ctx.prefs.get(hideKey(), false) && document.visibilityState === 'visible';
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
    const head = el('div', undefined, 'ws-card-head');
    head.append(el('strong', m.title), el('span', [node && (node.title || node.name), m.agent, M.ago(prompt.created_at, Date.now() / 1000)].filter(Boolean).join(' · '), 'muted'));
    card.append(head);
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
