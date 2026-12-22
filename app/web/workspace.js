// The PM workspace: a rail of child sessions with live status, and a main-area pane for the
// selected child. Everything an agent wrote is set with textContent; plans go through
// devboxWorkspaceModel.parseMarkdown, which keeps no raw HTML.
(function () {
  const M = window.devboxWorkspaceModel;
  const N = window.devboxNeeds;
  const B = window.devboxBoard;
  let prBadgeHook = null;

  window.devboxWorkspace = {
    // The slot for PR badges. fn(pr, node, where) -> Node | string | null, where is 'rail' or 'header'.
    // Return null to fall back to the plain label.
    registerPrBadge(fn) { prBadgeHook = fn; rerender(); },
    // Open the Messages view on one child's thread (null: the first thread with unread messages).
    openMessages(child) { showMessages(child); },
  };

  const el = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };

  let reviewId = null;  // the plan open full screen survives a re-render
  const isPhone = () => matchMedia('(max-width:700px)').matches;
  let ctx, state = null, selected = null, mode = 'pm', stream = null;
  const expanded = new Set();
  let promptBox, needsBox, boardBox, msgBox, msgThread = null, msgTimer = null, rail, pane, term, header, cards, termBox, frameSlot, frameHost, frameNote, queue, linksBox, shellBox, shellFrame, shellTitle, formBox, lastText = {};
  let seenOpen = 0, shellShown = null, focusPrompt = null;
  let leases, typingHolder;  // this tab's typing leases (ctx.leases, shared with the page's own terminal) and its holder id
  let tabAt = 0;  // when Tab was last pressed on this page: moving focus into a terminal by keyboard is allowed
  let focusedFrame = null;  // the frame the user put focus in, until it loses focus
  let typingChip;
  let maximized = false, maxBar;  // the child terminal fills the window; per page, never saved
  const frames = new Map();  // child -> {iframe, loaded}: its terminal, loaded once (see syncFrames)
  let frameOrder = [], warming = null;
  const viewer = (crypto.randomUUID && crypto.randomUUID()) || String(Math.random());

  // Cards off: the terminal is where a prompt gets answered, so it stays shown even when hidden by pref.
  const cardsOn = () => M.cardsEnabled(ctx.prefs.get('promptCards', 'auto'), ctx.clientMode && ctx.clientMode());

  function start(options) {
    ctx = options;  // {pm, prefs, term, rail, pane, panel, leases, showBrowser, hideBrowser, onMode}
    leases = ctx.leases;
    typingHolder = leases.holder;
    leases.onChange = () => syncChip();
    rail = ctx.rail;
    pane = ctx.pane;
    term = ctx.term;
    const q = new URLSearchParams(location.search);
    selected = q.get('child') || null;
    focusPrompt = q.get('prompt') || null;  // a push link: scroll to and mark this card once
    mode = selected ? 'child' : 'pm';
    buildPane();
    addEventListener('devbox:display', () => { lastText = {}; rerender(); syncFrames(); });
    // The phone's children list is phone-only. Maximize follows the window's own resize listener; no
    // rerender here, which would discard an unsent message in the composer.
    matchMedia('(max-width:700px)').addEventListener('change', () => {
      document.body.classList.remove('ws-open');
      if (state) renderTabs();  // the Children tab's highlight follows ws-open
      if (state && mode === 'board') renderBoard();  // the layout changes, and a read missed while covered starts
    });
    if (window.devboxMembership) devboxMembership.watchRequests(ctx.pm, rail);
    connect();
    // The shared browser is a main-area view: its panel opening or closing re-renders the workspace.
    new MutationObserver(() => {
      if (!ctx.panel.hidden) { document.body.classList.remove('sv-widgets'); term.inert = false; }
      if (!ctx.panel.hidden && state) seenOpen = M.lastRemoteOpen(state);
      syncFrames(); rerender();
    })
      .observe(ctx.panel, {attributes: true, attributeFilter: ['hidden']});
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
        syncFrames();  // a ?child= selection made before the first snapshot starts its terminal here
        rerender();
      });
    }
    // EventSource reconnects by itself; the server answers each connection with a fresh snapshot.
  }

  let queued = false;
  function rerender() {
    if (queued || !state) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; render(); syncFrames(); });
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
    syncFrames();
  }
  function showQueue() {
    if (ctx.panel && !ctx.panel.hidden) ctx.hideBrowser();
    selected = null;
    mode = 'prompts';
    setUrl(null);
    ctx.onMode && ctx.onMode(mode);
    render();
    syncFrames();
  }

  function showBoard() {
    if (ctx.panel && !ctx.panel.hidden) ctx.hideBrowser();
    selected = null;
    mode = 'board';
    setUrl(null);
    ctx.onMode && ctx.onMode(mode);
    render();
    syncFrames();
  }

  function showMessages(child) {
    if (!state) return;
    if (ctx.panel && !ctx.panel.hidden) ctx.hideBrowser();
    selected = null;
    mode = 'messages';
    msgThread = child || null;
    setUrl(null);
    ctx.onMode && ctx.onMode(mode);
    render();
    syncFrames();
  }

  // --- rendering -----------------------------------------------------------
  function render() {
    if (!state) return;
    if (selected && !M.selectable(state, selected)) {
      // The child ended (or never existed): fall back to the PM.
      selected = null;
      if (mode === 'child') { mode = 'pm'; setUrl(null); ctx.onMode && ctx.onMode(mode); syncFrames(); }
    }
    renderRail();
    renderTabs();
    const browserOpen = !!ctx.panel && !ctx.panel.hidden;
    if (browserOpen) B.clearBoard(boardBox);  // nothing in a covered board (a retry countdown) keeps running
    pane.hidden = mode === 'pm' || browserOpen;
    term.hidden = mode !== 'pm' || browserOpen;
    if (browserOpen) return;
    const shell = mode === 'child' && state.nodes[selected] && state.nodes[selected].kind === 'shell';
    sections({head: mode === 'child' && !shell, cards: mode === 'child' && !shell, links: mode === 'child' && !shell,
      term: mode === 'child' && !shell, queue: mode === 'prompts', board: mode === 'board', messages: mode === 'messages', shell, form: mode === 'new'});
    if (shell) renderShell();
    else if (mode === 'child') renderChild();
    else if (mode === 'prompts') renderQueue();
    else if (mode === 'board') renderBoard();
    else if (mode === 'messages') renderMessages();
    else if (mode === 'new') renderForm();
  }

  // The phone's bottom tab bar: Needs me (prompts and items), Children (the rail as a full-width list) and the PM's own terminal.
  function renderTabs() {
    const bar = ctx.tabs;
    if (!bar) return;
    const unread = M.messageThreads(state).reduce((sum, t) => sum + t.unread, 0);
    const count = M.promptCount(state.nodes, state.root) + N.treeCount(state.nodes, state.root);
    const widgets = document.body.classList.contains('sv-widgets');
    term.inert = widgets;
    syncBoardCover();
    const manager = B.hasBoard(state.nodes, state.root);
    let active = widgets ? 'widgets' : M.activeTab(mode, document.body.classList.contains('ws-open'));
    if (manager && active === 'children') active = 'board';  // a work manager's Board tab stands in for Children
    const leaveWidgets = () => { document.body.classList.remove('sv-widgets'); term.inert = false; };
    const leave = (fn) => () => { leaveWidgets(); fn(); };
    const defs = [['prompts', '⚑ Needs me', count, leave(showQueue)],
      manager ? ['board', '▦ Board', unread, () => { leaveWidgets(); document.body.classList.remove('ws-open'); showBoard(); }]
        : ['children', '☰ Children', unread, () => { leaveWidgets(); document.body.classList.toggle('ws-open', !(document.body.classList.contains('ws-open') && !widgets)); }],
      ['terminal', '>_ Terminal', 0, leave(() => select(null))],
      ['widgets', 'Widgets', window.devboxNeedsOpen || 0, () => document.body.classList.add('sv-widgets')]];
    const out = defs.map(([id, label, n, fn]) => {
      const b = el('button', label + (n ? ' ' + n : ''), 'ws-tab');
      b.type = 'button';
      b.dataset.tab = id;
      if (id === active) b.setAttribute('aria-current', 'page');
      b.onclick = () => { fn(); renderTabs(); };
      return b;
    });
    bar.replaceChildren(...out);
    if (mode === 'board' && widgets) B.clearBoard(boardBox);  // the Widgets tab covers the board
  }

  for (const type of ['devbox:needs-count', 'devbox:phone-tab']) addEventListener(type, () => { if (ctx && state) renderTabs(); });

  function sections(show) {
    header.hidden = !show.head;
    cards.hidden = !show.cards || !cardsOn();
    linksBox.hidden = !show.links;
    termBox.hidden = !show.term || (!!ctx.prefs.get(hideKey(), false) && cardsOn());
    queue.hidden = !show.queue;
    msgBox.hidden = !show.messages;
    boardBox.hidden = !show.board;
    if (!show.board) B.clearBoard(boardBox);
    if (!show.messages) stopMessagePoll();
    shellBox.hidden = !show.shell;
    formBox.hidden = !show.form;
  }

  function dot(state_) {
    const d = el('span', M.GLYPH[state_] || '?', 'ws-dot');
    d.dataset.state = state_;
    return d;
  }

  // One badge per PR of the session (the PR block); a node from before `prs` existed has its one `pr`.
  function prSlot(node, where) {
    const slot = el('span', undefined, 'ws-pr');
    slot.dataset.slot = 'pr';
    for (const pr of M.prList(node)) {
      const made = prBadge(pr, node, where);
      if (made) slot.append(typeof made === 'string' ? document.createTextNode(made) : made);
    }
    return slot;
  }

  function prBadge(pr, node, where) {
    let made = null;
    if (prBadgeHook) {
      try { made = prBadgeHook(pr, node, where); } catch (e) { console.error(e); }
    }
    if (made !== null && made !== undefined) return made;
    const label = M.prLabel(pr);
    if (!label) return null;
    if (label.url) { made = el('a', label.text); made.href = label.url; made.target = '_blank'; made.rel = 'noopener'; }
    else made = el('span', label.text);
    made.className = 'ws-pr-label';
    made.title = label.title;
    return made;
  }

  function workItemSlot(node) {
    const label = M.workItemLabel(node.work_item);
    if (!label) return null;
    let made;
    if (label.url) { made = el('a', label.text); made.href = label.url; made.target = '_blank'; made.rel = 'noopener'; }
    else made = el('span', label.text);
    made.className = 'ws-work-item';
    made.title = label.title;
    return made;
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
    if (B.hasBoard(state.nodes, state.root)) out.append(boardRailRow());
    out.append(needsRailRow());
    const unread = M.messageThreads(state).reduce((sum, t) => sum + t.unread, 0);
    const mb = railButton(null, mode === 'messages', () => showMessages(null));
    mb.append(el('span', '✉', 'ws-dot'), el('span', 'Messages', 'ws-name'), el('span', unread ? String(unread) : '', 'ws-count'));
    out.append(mb);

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
      if (n.needs_open) {
        const needs = el('span', 'needs ' + n.needs_open, 'ws-count');
        needs.title = n.needs_open + ' open Needs-me item' + (n.needs_open === 1 ? '' : 's');
        top.append(needs);
      }
      if (n.last_remote_open) {
        const globe = el('span', '🌐');
        globe.title = 'Opened a page in the shared browser';
        top.append(globe);
      }
      main.append(top);
      const sub = el('span', undefined, 'ws-sub');
      sub.append(prSlot(n, 'rail'));
      const wi = workItemSlot(n);
      if (wi) sub.append(wi);
      const uc = window.devboxUsage && window.devboxUsage.chip(n.usage);
      if (uc) sub.append(uc);
      const when = M.ago(n.last_activity_at, now);
      if (when) sub.append(el('span', when));
      if (row.descendants && !row.open) sub.append(el('span', row.descendants + ' below: ' + row.aggregate));
      if (n.connection && n.connection !== 'connected') sub.append(el('span', n.connection));
      main.append(sub);
      b.append(main);
      wrap.append(b, sessionMenu(n, 'rail'));
      out.append(wrap);
    }
    out.append(el('div', 'Shells', 'ws-section'));
    for (const sh of M.shells(state)) {
      const b = railButton(null, mode === 'child' && selected === sh.name, () => select(sh.name));
      b.dataset.child = sh.name;
      b.append(el('span', '>_', 'ws-dot'), el('span', sh.name, 'ws-name'));
      const item = el('div', undefined, 'ws-item');
      item.append(b, sessionMenu({...sh, kind: 'shell'}, 'rail'));
      out.append(item);
    }
    const actions = el('div', undefined, 'ws-rail-actions');
    actions.append(action('+ Shell', openShell), action('Adopt…', () => window.devboxMembership && devboxMembership.adopt(ctx.pm)), action('+ New child…', () => { selected = null; mode = 'new'; setUrl(null); ctx.onMode && ctx.onMode(mode); render(); syncFrames(); }));
    out.append(actions, mergePolicy());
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
    keepFocus(() => rail.replaceChildren(out));
    pruneMenus();
  }

  // A work manager's first rail row: its board of efforts, with the decisions waiting once it has loaded.
  function boardRailRow() {
    const b = railButton(null, mode === 'board', showBoard);
    const n = boardSig === B.signature(state.nodes, state.root) ? B.decisionCount(board) : 0;  // a stale count shows nothing
    b.append(el('span', '▦', 'ws-dot'), el('span', 'Board', 'ws-name'), el('span', n ? String(n) : '', 'ws-count'));
    if (n) b.title = n + ' decision' + (n === 1 ? '' : 's') + ' waiting on you';
    return b;
  }

  // The rail's first row: the subtree's prompts plus its open Needs-me items.
  function needsRailRow() {
    const prompts = M.promptCount(state.nodes, state.root);
    const items = N.treeCount(state.nodes, state.root);
    const b = railButton(null, mode === 'prompts', showQueue);
    const main = el('span', undefined, 'ws-main');
    const top = el('span', undefined, 'ws-top');
    top.append(el('span', 'Needs me', 'ws-name'), el('span', prompts + items ? String(prompts + items) : '', 'ws-count'));
    main.append(top);
    if (prompts + items) main.append(el('span', N.countText(prompts, items), 'ws-sub'));
    b.append(el('span', '⚑', 'ws-dot'), main);
    return b;
  }

  // --- child pane ----------------------------------------------------------
  function buildPane() {
    header = el('div', undefined, 'ws-head');
    cards = el('div', undefined, 'ws-cards');
    queue = el('div', undefined, 'ws-queue');
    promptBox = el('div', undefined, 'ws-prompts');
    needsBox = el('div', undefined, 'dx-section');
    queue.append(promptBox, needsBox);
    msgBox = el('div', undefined, 'ws-messages');
    boardBox = el('div', undefined, 'ws-board');
    termBox = el('div', undefined, 'ws-term');
    frameNote = el('div', '', 'muted ws-note');
    frameSlot = el('div', undefined, 'ws-frame-slot');  // where the selected child's frame is laid over
    termBox.append(frameNote, frameSlot);
    typingChip = el('span', '', 'dx-badge ws-typing-chip');
    frameHost = el('div', undefined, 'ws-frame-host');
    frameHost.style.visibility = 'hidden';
    pane.parentElement.append(frameHost);
    maxBar = el('div', undefined, 'ws-max-bar');
    maxBar.hidden = true;
    pane.parentElement.append(maxBar);
    document.addEventListener('keydown', onMaxKey);
    document.addEventListener('keydown', (e) => { if (e.key === 'Tab') tabAt = Date.now(); }, true);
    const ro = new ResizeObserver(() => { sizeSlot(); placeHost(); });
    ro.observe(frameSlot);
    ro.observe(pane);
    ro.observe(pane.parentElement);
    ro.observe(header);  // a taller header (wrapped title, badges) grows the reserve
    ro.observe(frameNote);
    pane.addEventListener('scroll', () => placeHost(), {passive: true});
    addEventListener('resize', () => { syncMax(); sizeSlot(); placeHost(); });
    linksBox = el('div', undefined, 'ws-links');
    shellBox = el('div', undefined, 'ws-shell');
    shellTitle = el('div', undefined, 'ws-title');
    shellFrame = document.createElement('iframe');
    shellFrame.title = 'Shell';
    shellFrame.className = 'ws-frame';
    shellFrame.allow = 'clipboard-read; clipboard-write';
    shellBox.append(shellTitle, shellFrame);
    formBox = el('div', undefined, 'ws-form');
    pane.append(header, linksBox, cards, queue, boardBox, msgBox, termBox, shellBox, formBox);
  }

  const hideKey = () => 'ws.' + ctx.pm + '.hideTerminal';

  // The ⋯ menu of a child or shell, drawn by the shared session-actions component into a host element that
  // lives as long as the page: the rail and header re-render often, and an open menu must survive that.
  const menuHosts = new Map();

  // Moving a menu host into a rebuilt container drops focus from an open menu's item; put it back.
  function keepFocus(rebuild) {
    const at = document.activeElement;
    const inMenu = at && at.closest && at.closest('.ws-menu-host');
    rebuild();
    if (inMenu && at.isConnected) at.focus();
  }

  // A child that has gone takes its menu, and any open Kill dialog, with it.
  function pruneMenus() {
    const live = new Set([...Object.keys(state.nodes || {}), ...M.shells(state).map((sh) => sh.name)]);
    for (const [key, host] of menuHosts) {
      if (live.has(key.slice(key.indexOf(':') + 1))) continue;
      window.devboxSessionActions.unmount(host);
      menuHosts.delete(key);
    }
  }

  function sessionMenu(n, where) {
    const key = where + ':' + n.name;
    if (!menuHosts.has(key)) menuHosts.set(key, el('span', undefined, 'ws-menu-host'));
    const host = menuHosts.get(key);
    const header = where === 'header';
    const hidden = !!ctx.prefs.get(hideKey(), false);
    const extra = header ? [
      !isPhone() && {id: 'maximize', icon: 'split', label: 'Maximize', run: () => setMaximized(true)},
      {id: 'hide-terminal', icon: 'terminal', label: hidden ? 'Show terminal' : 'Hide terminal', run: () => { ctx.prefs.set(hideKey(), !hidden); lastText = {}; render(); syncFrames(); }},
      {id: 'message', icon: 'message', label: 'Message', run: () => showMessages(n.name)},
      window.devboxMembership && n.kind !== 'shell' && {id: 'detach', icon: 'handoff', label: 'Detach', run: () => devboxMembership.detach(n.name, ctx.pm)}].filter(Boolean) : [];
    window.devboxSessionActions.mount(host, {session: n, extra, urls: {terminal: M.terminalHref(n.name, ctx.pm, isPhone())}, beforeInput: (s) => leases.event(s.name, 'blur'),
      onError: (message) => alert(message)});
    return host;
  }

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
    bar.append(el('span', parts.join(' · ')), prSlot(n, 'header'), typingChip);
    const headerItem = workItemSlot(n);
    if (headerItem) bar.append(headerItem);
    if (n.unread) {
      const mail = el('button', '✉ ' + n.unread, 'btn');
      mail.type = 'button';
      mail.title = 'Open the message thread';
      mail.onclick = () => showMessages(n.name);
      bar.append(mail);
    }
    const actions = el('div', undefined, 'ws-actions');
    actions.append(sessionMenu(n, 'header'));
    title.append(actions);
    h.append(title, bar);
    keepFocus(() => header.replaceChildren(h));
    syncChip();
    termBox.hidden = !!ctx.prefs.get(hideKey(), false) && cardsOn();
    renderLinks(n);
    renderCards(n);
  }

  function renderCards(n) {
    const items = !cardsOn() ? [] : (n.prompts || []).length
      ? n.prompts.map((p) => ({key: n.name + '/' + p.id, sig: JSON.stringify([p, lockedFor(n)]), build: () => renderCard(p, n)}))
      : [{key: '#none', sig: '', build: () => el('div', 'No pending prompt.', 'muted ws-none')}];
    reconcile(cards, items);
    const target = focusPrompt && [...cards.children].find((k) => k.dataset.promptId === focusPrompt);
    if (target) { target.dataset.focus = ''; target.scrollIntoView({block: 'nearest'}); focusPrompt = null; }
  }

  // Needs me: the subtree's pending prompts, oldest first, then its open Needs-me items.
  function renderQueue() {
    const all = [];
    for (const n of M.descendants(state.nodes, state.root)) for (const p of n.prompts || []) all.push([n, p]);
    all.sort((a, b) => (a[1].created_at || 0) - (b[1].created_at || 0));
    renderQueueCards(all);
    renderNeeds(all.length);
    loadNeeds();
  }

  function renderQueueCards(all) {
    const head = 'Prompts · ' + all.length + ' · oldest first';
    reconcile(promptBox, [...(all.length ? [{key: '#head', sig: head, build: () => { const g = el('div', undefined, 'dx-group'); g.append(el('div', head, 'gh')); return g; }}] : []),
      ...all.map(([n, p]) => ({key: n.name + '/' + p.id, sig: JSON.stringify([n.title, p, lockedFor(n)]), build: () => queueItem(n, p)}))]);
  }

  function queueItem(n, p) {
    const wrap = el('div', undefined, 'ws-queue-item');
    const open = el('button', 'Open ' + (n.title || n.name), 'btn');
    open.type = 'button';
    open.onclick = () => select(n.name);
    wrap.append(open, renderCard(p, n));
    return wrap;
  }

  // Puts ITEMS ([{key, sig, build}], in order) in BOX, building only the ones whose sig changed. An
  // unchanged card keeps its DOM node, so a tap on it survives a patch to any other card or node.
  function reconcile(box, items) {
    const old = box.cards || new Map();
    const kept = [...old.keys()];
    box.cards = new Map(items.map(({key, sig, build}) => {
      const was = old.get(key);
      return [key, was && was.sig === sig && was.node.parentNode === box ? was : {sig, node: build()}];
    }));
    const keys = items.map((i) => i.key);
    const inPlace = keys.length === kept.length && keys.every((k, i) => k === kept[i] && box.children[i] === old.get(k).node);
    if (!inPlace) { box.replaceChildren(...[...box.cards.values()].map((c) => c.node)); return; }
    keys.forEach((k, i) => { const node = box.cards.get(k).node; if (box.children[i] !== node) box.children[i].replaceWith(node); });
  }

  // --- Needs-me items: the subtree's, read again whenever a session's needs rev moves ---------
  let needsItems = null, needsRevs = '', needsLoading = false, needsAgain = false, needsRetry = null;
  let needsBusy = false, needsShowDone = false, merging = null, needsNote = '', needsError = '';

  // One read at a time; a rev that moves during it, or a write, asks for one more read after it.
  async function loadNeeds() {
    const revs = N.treeRevs(state.nodes, state.root);
    if (revs === needsRevs && !needsAgain) return;
    if (needsLoading) { needsAgain = true; return; }
    needsLoading = true;
    needsAgain = false;
    clearTimeout(needsRetry);
    try {
      const r = await fetch('/api/sessions/' + encodeURIComponent(ctx.pm) + '/widgets/needs?scope=subtree');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      needsItems = inTree((await r.json()).items);
      needsRevs = revs;
      needsError = '';
    } catch (e) {
      needsError = 'Could not load the Needs-me items (' + (e && e.message || e) + '). Retrying…';
      needsRetry = setTimeout(() => { needsAgain = true; loadNeeds(); }, 5000);
    } finally { needsLoading = false; }
    renderNeeds(M.promptCount(state.nodes, state.root));
    if (needsAgain) loadNeeds();
  }

  // The read goes ten levels down, the tree stream only as deep as this workspace shows: keep the
  // items of the sessions the stream covers, so the list, its counts and its refreshes agree.
  function inTree(items) {
    const shown = new Set(N.treeSessions(state.nodes, state.root));
    return items.filter((i) => shown.has(i.session));
  }

  // The panel's props: the open rows, the done ones when asked for, and what each control does.
  function renderNeeds(prompts) {
    // The row picked with Merge… was closed or removed meanwhile: drop the pick so the normal controls return.
    if (merging && !N.rows(needsItems || []).some((r) => r.id === merging)) merging = null;
    N.renderPanel(needsBox, {
      rows: needsItems && N.rows(needsItems), closed: needsShowDone ? N.closed(needsItems || []) : [], prompts, error: needsError, busy: needsBusy, note: needsNote,
      showDone: needsShowDone, merging, onRetry: () => { if (mode === 'prompts') { needsAgain = true; loadNeeds(); } },
      onShowDone: (on) => { needsShowDone = on; renderNeeds(M.promptCount(state.nodes, state.root)); },
      onTick: tickNeeds, onDismiss: (row) => writeNeeds(N.stateOps(row.items, 'dismissed'), 'Dismissed.'), onMerge: mergeNeeds});
  }

  // Merge… picks a row, then the row to share its key with; null cancels.
  function mergeNeeds(row, here) {
    if (needsBusy) return;  // keeps the picked row: a write is pending
    const first = here && N.rows(needsItems || []).find((r) => r.id === merging);
    merging = row && !here ? row.id : null;
    if (first) writeNeeds(N.mergeOps(first, row).ops, 'Merged.', 'One of them changed meanwhile, so nothing more was merged; the list was reloaded. Try again.');
    else renderNeeds(M.promptCount(state.nodes, state.root));
  }

  function tickNeeds(row, checked) {
    const n = row.items.length;
    writeNeeds(N.stateOps(row.items, checked ? 'done' : 'open'),
      checked ? (n > 1 ? 'Done: all ' + n + ' closed. ' : 'Done. ') + 'The agents that asked were told.' : 'Reopened.');
  }

  // Write OPS (by owning session) as the user, then read the list again whatever happened, so a
  // failed or partly applied write shows its real outcome and the checkbox comes back.
  async function writeNeeds(ops, done, conflict) {
    if (needsBusy) return;
    needsBusy = true;
    renderNeeds(M.promptCount(state.nodes, state.root));
    const failed = await N.apply(ops);
    needsBusy = false;
    needsNote = !failed ? done : failed.status === 409 && conflict ? conflict : 'Not saved: ' + ((failed.data && failed.data.error) || failed.status);
    needsAgain = true;
    await loadNeeds();
    renderNeeds(M.promptCount(state.nodes, state.root));
  }

  // --- the work-manager board: read again whenever the tree stream moves what it shows ---------
  // boardSig: the tree signature the shown board was read at; triedSig: the last one a read was tried at,
  // so a failed read is retried on a real change or Retry, not on every tree patch.
  let board = null, boardSig = '', triedSig = '', boardLoading = false, boardAgain = false, boardTicket = 0;
  let boardBusy = false, boardNote = null, boardError = '', boardView = 'Board';

  function renderBoard() {
    if (boardVisible()) drawBoard();
    loadBoard();
  }

  // The board is on screen: its mode, and neither the shared browser nor the phone's Widgets tab over it.
  const boardVisible = () => mode === 'board' && !(ctx.panel && !ctx.panel.hidden) && !document.body.classList.contains('sv-widgets') && !railCovers();
  // On a phone the children rail (All children) covers the board.
  const railCovers = () => isPhone() && document.body.classList.contains('ws-open');
  // The covered board takes no focus and shows nothing running; once the rail closes it reads again.
  function syncBoardCover() {
    const covered = railCovers();
    if (boardBox.inert === covered) return;
    boardBox.inert = covered;
    if (mode !== 'board') return;
    if (covered) B.clearBoard(boardBox); else renderBoard();
  }
  const boardStale = () => !B.boardIsCurrent(boardSig, B.signature(state.nodes, state.root));

  // One read at a time, through the `board` operation; a stream change or a write during it asks for
  // one more. The ticket drops a response that a later read has superseded.
  async function loadBoard() {
    if (!boardVisible()) return;
    const sig = B.signature(state.nodes, state.root);
    if (sig === triedSig && !boardAgain) return;
    if (boardLoading) { boardAgain = true; return; }
    triedSig = sig;
    boardLoading = true;
    boardAgain = false;
    const ticket = ++boardTicket;
    try {
      const r = await fetch('/api/sessions/' + encodeURIComponent(ctx.pm) + '/board', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
      const data = await r.json().catch(() => null);
      if (!r.ok) throw new Error((data && data.error) || 'HTTP ' + r.status);
      if (!B.isBoard(data)) throw new Error('an unreadable response');
      if (ticket === boardTicket) { board = data; boardSig = sig; boardError = ''; }
    } catch (e) {
      if (ticket === boardTicket) boardError = 'Could not load the board (' + (e && e.message || e) + ').';
    } finally { boardLoading = false; }
    // The tree moved on during the read (even back to an earlier state): read once more for where it is now.
    if (!boardError && B.signature(state.nodes, state.root) !== sig) boardAgain = true;
    if (boardVisible()) drawBoard();
    renderRail();  // the Board row's decision count
    renderTabs();
    if (boardAgain && boardVisible()) loadBoard();
  }

  function drawBoard() {
    const phone = isPhone();
    B.renderBoard(boardBox, {board, error: boardError, note: boardNote, busy: boardBusy || boardStale(), now: Date.now() / 1000, phone, view: boardView,
      onView: (v) => { boardView = v; drawBoard(); }, onMove: moveEffort, onTick: tickDecision, onOpen: openSession,
      onRetry: () => { if (boardVisible()) { boardAgain = true; loadBoard(); } },
      onChildren: phone ? () => { document.body.classList.add('ws-open'); renderTabs(); } : null});
  }

  // A session the workspace streams opens in place; one deeper than the stream (a prompt far down the
  // tree) opens its own page.
  function openSession(name) {
    if (name === state.root) select(null);  // the work manager's own prompt: its terminal, already here
    else if (M.selectable(state, name)) select(name);
    else location.href = '/view/' + encodeURIComponent(name);
  }

  // Swap an effort with its neighbour: the whole order, written against the rev the board was read at.
  // An effort without a uid (ending) can't be named in the write: read the board again instead.
  function moveEffort(at, dir) {
    const names = board && B.moved(board, at, dir);
    if (!names) return;
    const unnamed = B.unnamed(board);
    if (unnamed.length) {
      boardNote = {text: 'Not saved: ' + unnamed.join(', ') + ' is ending, so the order can\'t name it. The board was reloaded: try again.', error: true};
      boardAgain = true;
      loadBoard();
      return;
    }
    writeBoard(async () => {
      const r = await fetch('/api/sessions/' + encodeURIComponent(ctx.pm) + '/widgets/board', {method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({items: B.orderItems(board, names), base_rev: board.rev})});
      if (r.status === 409) return {text: 'The board changed meanwhile, so the order was not saved. It was reloaded: try again.', error: true};
      if (!r.ok) return {text: 'Not saved: ' + ((await r.json().catch(() => ({}))).error || 'HTTP ' + r.status), error: true};
      return {text: 'Order saved.'};
    });
  }

  // A row may hold items of several sessions, written one session at a time: a failure part way names
  // the sessions already written and the one that failed.
  function tickDecision(row, checked) {
    writeBoard(async () => {
      const written = [];
      for (const [session, ops] of Object.entries(N.stateOps(row.items, checked ? 'done' : 'open'))) {
        const failed = await N.apply(Object.fromEntries([[session, ops]]));
        if (failed) return {text: B.partialNote(written, session, (failed.data && failed.data.error) || failed.status, failed.status), error: true};
        written.push(session);
      }
      return {text: checked ? 'Done. The agents that asked were told.' : 'Reopened.'};
    });
  }

  // Run WRITE (which resolves to the note to show, {text, error}), then read the board again whatever happened, so a
  // refused or failed write shows the real state and the controls come back.
  async function writeBoard(write) {
    if (boardBusy) return;
    boardBusy = true;
    drawBoard();
    try {
      boardNote = await write();
    } catch (e) {
      boardNote = {text: 'Not saved: could not reach devbox (' + (e && e.message || e) + ').', error: true};
    }
    boardBusy = false;
    boardAgain = true;
    await loadBoard();
    if (boardVisible()) drawBoard();
  }

  // --- messages: the PM's threads with its children, sent as the user ---------
  function stopMessagePoll() { if (msgTimer) { clearInterval(msgTimer); msgTimer = null; } }

  function renderMessages() {
    const threads = M.messageThreads(state);
    if (!msgThread || !threads.some(t => t.name === msgThread)) msgThread = (threads.find(t => t.unread) || threads[0] || {}).name || null;
    const out = document.createDocumentFragment();
    const tabs = el('div', undefined, 'ws-actions');
    for (const t of threads) {
      const b = el('button', (t.name === state.root ? 'PM' : t.title) + (t.unread ? ' ✉ ' + t.unread : ''), 'btn');
      b.type = 'button';
      b.classList.toggle('active', t.name === msgThread);
      b.onclick = () => { msgThread = t.name; renderMessages(); };
      tabs.append(b);
    }
    out.append(tabs);
    const list = el('div', undefined, 'ws-thread');
    const form = el('form', undefined, 'ws-compose');
    out.append(list, form);
    msgBox.replaceChildren(out);
    if (!msgThread) { list.append(el('div', 'No children yet.', 'muted')); return; }
    const thread = msgThread;
    const load = async () => {
      const res = await fetch('/api/sessions/' + encodeURIComponent(ctx.pm) + '/messages?with=' + encodeURIComponent(thread === state.root ? 'user' : thread));
      const data = await res.json().catch(() => ({}));
      if (thread !== msgThread || mode !== 'messages') return;
      list.replaceChildren(...M.threadRows(data.messages || [], ctx.pm).map(r => {
        const row = el('div', undefined, 'ws-msg');
        row.dataset.from = r.from;
        row.append(el('strong', r.label), el('span', ' ' + r.kind + ' · ' + M.clock(r.at) + ' · ' + r.read, 'muted'), el('div', r.body));
        return row;
      }));
      if (!list.children.length) list.append(el('div', 'No messages yet.', 'muted'));
    };
    load();
    stopMessagePoll();
    msgTimer = setInterval(load, 5000);

    form.append(el('div', 'Sending as you', 'muted'));
    const to = document.createElement('select');
    to.title = 'Recipient';
    const choices = thread === state.root ? [[state.root, 'PM (this session)']] : [[thread, thread]];
    if (thread !== state.root) choices.push(['children', 'Send to all children']);
    for (const [v, l] of choices) { const o = document.createElement('option'); o.value = v; o.textContent = l; to.append(o); }
    const kind = document.createElement('select');
    kind.title = 'Kind';
    for (const k of M.MESSAGE_KINDS) { const o = document.createElement('option'); o.value = k; o.textContent = k; kind.append(o); }
    kind.value = 'update';
    const urgency = document.createElement('select');
    urgency.title = 'Urgency';
    for (const [v, l] of [['', 'default urgency'], ['urgent', 'urgent'], ['quiet', 'quiet']]) { const o = document.createElement('option'); o.value = v; o.textContent = l; urgency.append(o); }
    const text = document.createElement('textarea');
    text.rows = 3;
    text.placeholder = 'Message';
    const send = el('button', 'Send', 'btn');
    send.type = 'submit';
    const note = el('span', '', 'muted');
    form.append(to, kind, urgency, text, send, note);
    form.onsubmit = async e => {
      e.preventDefault();
      if (!text.value.trim()) return;
      send.disabled = true;
      const r = await post('/api/sessions/' + encodeURIComponent(ctx.pm) + '/messages',
        M.messageBody(to.value, state.root, kind.value, text.value, urgency.value));
      send.disabled = false;
      note.textContent = r.ok ? 'Sent' : ((r.data && r.data.error) || 'Failed');
      if (r.ok) { text.value = ''; load(); }
    };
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
    return {ok: res.ok, status: res.status, data};
  }

  // The PM's merge policy: what devbox may do with its children's PRs. Built once, since the rail re-renders.
  const POLICIES = {'off': 'Merge: off', 'auto-merge': 'Merge: GitHub auto-merge', 'merge-when-ready': 'Merge: when ready'};
  let policyBox = null;
  function mergePolicy() {
    if (policyBox) return policyBox;
    policyBox = el('label', undefined, 'ws-rail-actions');
    const pick = document.createElement('select');
    pick.title = "What devbox does with this PM's children's PRs once they are ready. Branch protection still applies.";
    for (const [value, label] of Object.entries(POLICIES)) pick.append(new Option(label, value));
    let current = 'off';
    pick.value = current;
    fetch('/api/sessions/' + encodeURIComponent(ctx.pm) + '/meta').then((r) => r.json())
      .then((m) => { current = m.merge_policy || 'off'; pick.value = current; }).catch(() => {});
    pick.onchange = async () => {
      const want = pick.value;
      const effect = {'auto-merge': 'turn on GitHub auto-merge for', 'merge-when-ready': 'merge, with the repository\'s default method,'}[want];
      if (effect && !confirm('Let devbox ' + effect + ' every ready PR of ' + ctx.pm + "'s children, as you?")) { pick.value = current; return; }
      const r = await post('/api/sessions/' + encodeURIComponent(ctx.pm) + '/merge-policy', {policy: want});
      if (!r.ok) { alert('Could not change the merge policy: ' + ((r.data && r.data.error) || 'failed')); pick.value = current; return; }
      current = r.data.merge_policy;
      pick.value = current;
    };
    policyBox.append(pick);
    return policyBox;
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
    full.href = M.terminalHref(name, ctx.pm, isPhone());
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

  // --- typing: the selected terminal is live, and typing into it holds the child's lease -------
  // A key or a tap in the terminal takes this tab's user-typing lease, and it is dropped after a short
  // idle or when the terminal loses focus (M.typingLease has the timing). While anyone holds it, the
  // child's message nudges wait and other tabs pause its prompt buttons. Several tabs may hold it at
  // once. Taking it is audited once per burst of typing.
  const leaseEvent = (child, event) => leases.event(child, event);
  const holding = (child) => leases.holding(child);

  // Keys and taps in a terminal frame never reach this document. The frame is same-origin, so this
  // listens inside it, again on each load (a reconnect is a new document). The soft keyboard on a
  // phone may send only input events.
  function watchTyping(child, f) {
    try {
      const win = f.iframe.contentWindow, doc = win.document;
      let touchedAt = 0;
      const active = () => leaseEvent(child, 'key');
      for (const type of ['keydown', 'input']) doc.addEventListener(type, active, true);
      doc.addEventListener('pointerdown', () => { touchedAt = Date.now(); active(); }, true);
      doc.addEventListener('focusin', () => {
        if (f.iframe.inert || (!holding(child) && focusUnasked(touchedAt))) { refuseFocus(f, doc); return; }
        focusedFrame = f;
        frameHost.dataset.focus = '';
      }, true);
      win.addEventListener('blur', () => setTimeout(() => {  // after a refused steal has handed focus back
        if (document.activeElement === f.iframe && document.hasFocus()) return;
        if (focusedFrame === f) { focusedFrame = null; delete frameHost.dataset.focus; }
        leaseEvent(child, 'blur');
      }));
      if (document.activeElement === f.iframe && (f.iframe.inert || focusUnasked(0))) refuseFocus(f, doc);  // focused while it loaded
    } catch {}  // not reachable: it takes no lease
  }

  // ttyd focuses its terminal when its socket opens, on the first load and on every reconnect, even in
  // a hidden (inert) frame that is loading ahead. Only a click or tap in the shown frame, or Tab from
  // the page, may focus it; otherwise a terminal that just (re)connected would take a stray key meant
  // for the page, or the keys of the terminal the user is typing into.
  const focusUnasked = (touchedAt) => Date.now() - Math.max(touchedAt, tabAt) > 1500;

  function refuseFocus(f, doc) {
    if (doc.activeElement && doc.activeElement.blur) doc.activeElement.blur();
    f.iframe.blur();
    if (focusedFrame && focusedFrame !== f) focusedFrame.iframe.focus();  // back to where the user was
  }

  // The one typing signal: a chip in the header. Its slot is always there (hidden, not removed),
  // so it never moves the layout.
  function syncChip() {
    if (!typingChip || !state || !selected) return;
    const t = M.typing(state.nodes[selected], typingHolder, holding(selected));
    typingChip.textContent = t.chip || '⌨ typing';
    typingChip.classList.toggle('accent', t.mine);
    typingChip.style.visibility = t.chip ? 'visible' : 'hidden';
    typingChip.title = t.note || (t.mine ? 'Your keys go to this child; its message nudges wait until you stop.' : '');
  }

  addEventListener('pagehide', () => leases.releaseAll());

  // --- child terminals ---------------------------------------------------
  // Each child has one writable terminal frame (/s/N/), loaded once and kept connected: the PM's
  // children are loaded ahead (up to M.FRAME_CAP), any other viewed child joins the cache, and
  // the least recently viewed is dropped past the cap. A switch or a click-in never reloads.
  // Only the selected, shown frame is live: a click goes straight into it. Every other frame is
  // `inert` (no focus, keys or pointer). A switch never focuses the terminal by itself, so a stray
  // key meant for the page can't answer a prompt.
  //
  // Frames sit in frameHost, laid over frameSlot and never hidden with display:none: moving an
  // iframe reloads it, and a terminal that loads or resizes with no layout box would send zellij
  // a small size and shrink the child for its other viewers. While the slot is not shown the
  // host keeps its last size, invisible.
  function slotShown() {
    return mode === 'child' && (maxShown() || !!frameSlot.getClientRects().length) && !(ctx.panel && !ctx.panel.hidden);
  }

  // --- maximize: the host is laid over the whole area below the top bar instead of over the slot.
  // The pane, the rail and the PM's terminal keep their layout boxes (the pane is only made
  // invisible), so nothing resizes but the frame and a restore returns the exact layout.
  const maxWanted = () => M.maxActive(maximized, mode, state && state.nodes[selected], isPhone());
  const maxShown = () => maxWanted() && !(ctx.panel && !ctx.panel.hidden);

  function setMaximized(on) {
    maximized = on;
    lastText = {};
    render();
    syncFrames();
  }

  function syncMax() {
    if (mode !== 'child') maximized = false;
    const on = maxShown();
    document.body.classList.toggle('ws-max', on);
    maxBar.hidden = !on;
    if (on) renderMaxBar();
  }

  function renderMaxBar() {
    const restore = action('Restore ⤡', () => setMaximized(false));
    const parts = [restore];
    maxBar.replaceChildren(...parts);
  }

  // Esc restores unless it is on its way to the agent: key events in the terminal frame never reach
  // this document, and a dialog or a text field that is open gets its own Esc.
  function onMaxKey(e) {
    if (e.key !== 'Escape' || e.defaultPrevented || !maxShown()) return;
    const a = document.activeElement;
    if (a && (a.tagName === 'IFRAME' || a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName))) return;
    if (document.querySelector('.ws-modal')) return;
    setMaximized(false);
  }

  let slotSized = null;  // {height, reserve} of the pane the slot was last sized for

  function sizeSlot() {
    const h = pane.clientHeight;
    if (!h) return;
    if (frameSlot.getClientRects().length) {
      const above = frameSlot.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop;
      const scrolling = [linksBox, cards, queue, msgBox].reduce((sum, box) => sum + (box && box.getClientRects().length ? box.getBoundingClientRect().height : 0), 0);
      slotSized = M.slotReserve(h, above, scrolling, parseFloat(getComputedStyle(pane).paddingBottom) || 0, slotSized);
    }
    frameSlot.style.setProperty('--ws-slot-h', M.frameSlotHeight(h, slotSized ? slotSized.reserve : undefined) + 'px');
  }

  const px = (b) => Object.fromEntries(Object.entries(b).map(([k, v]) => [k, v + 'px']));

  function placeHost() {
    if (!frameHost) return;
    if (!slotShown()) {
      frameHost.style.visibility = 'hidden';
      return;
    }
    const box = frameHost.parentElement.getBoundingClientRect();
    if (maxShown()) {
      Object.assign(frameHost.style, {...px(M.maxHostBox(box)), visibility: 'visible', clipPath: 'none'});
      return;
    }
    const r = frameSlot.getBoundingClientRect(), p = pane.getBoundingClientRect();
    Object.assign(frameHost.style, {left: (r.left - box.left) + 'px', top: (r.top - box.top) + 'px', width: r.width + 'px', height: r.height + 'px',
      visibility: 'visible', clipPath: `inset(${Math.max(0, p.top - r.top)}px ${Math.max(0, r.right - p.right)}px ${Math.max(0, r.bottom - p.bottom)}px ${Math.max(0, p.left - r.left)}px)`});
  }

  async function ensureFrame(child) {
    if (frames.has(child)) return frames.get(child);
    const f = {iframe: document.createElement('iframe'), loaded: false};
    frames.set(child, f);
    f.iframe.title = 'Terminal: ' + child;
    f.iframe.className = 'ws-frame';
    f.iframe.allow = 'clipboard-read; clipboard-write';
    f.iframe.inert = true;
    f.iframe.style.visibility = 'hidden';
    f.iframe.addEventListener('load', () => { f.loaded = true; watchTyping(child, f); });
    frameHost.append(f.iframe);
    const res = await fetch('/api/sessions/' + encodeURIComponent(child)).catch(() => null);
    const info = res && res.ok ? await res.json().catch(() => ({})) : {};
    if (frames.get(child) !== f) return null;  // dropped while the lookup was in flight
    if (!info.port) {
      f.failed = 'Terminal unavailable: ' + (info.error || (res ? res.status : 'offline'));  // retried once it reconnects
      syncFrames();
      return null;
    }
    f.iframe.src = '/s/' + (info.port - 7690) + '/';
    return f;
  }

  function dropFrame(child) {
    const f = frames.get(child);
    if (!f) return;
    frames.delete(child);
    f.iframe.remove();  // closes its connection
    leaseEvent(child, 'blur');
    frameOrder = frameOrder.filter((n) => n !== child);
    if (warming === child) warming = null;
  }

  function syncFrames() {
    if (!ctx || !state || !frameHost) return;
    syncMax();
    const pruned = M.framePrune(frameOrder, state);
    frameOrder = pruned.order;
    for (const n of pruned.evicted) dropFrame(n);
    for (const n of [...frames.keys()]) if (!frameOrder.includes(n)) dropFrame(n);  // dropped before its lookup returned
    const shown = slotShown();
    if (mode === 'child' && M.frameKeep(state, selected)) {
      const touched = M.frameTouch(frameOrder, selected);
      frameOrder = touched.order;
      for (const n of touched.evicted) dropFrame(n);
      if (!frames.has(selected)) ensureFrame(selected);
    }
    const node = mode === 'child' && state.nodes[selected];
    frameNote.textContent = !node || node.kind === 'shell' ? ''
      : frames.has(selected) ? frames.get(selected).failed || ''
      : 'Terminal unavailable: the session is ' + (node.connection || 'not connected') + '.';
    for (const [name, f] of frames) {
      const view = M.frameView(name, {selected, shown});
      f.iframe.style.visibility = view === 'hidden' ? 'hidden' : 'visible';
      f.iframe.inert = view === 'hidden';
      if (view === 'hidden') leaseEvent(name, 'blur');  // switched away or covered: typing there stopped
    }
    placeHost();
    if (shown || frameHost.style.width) warm();
  }

  // Loads the PM's children ahead, one at a time, once the host has a size to load them at.
  function warm() {
    if (warming && frames.has(warming) && !frames.get(warming).loaded) return;
    warming = null;
    const next = M.framePrewarm(state, frameOrder)[0];
    if (!next) return;
    warming = next;
    frameOrder = [next, ...frameOrder];  // loaded ahead, so the least recently viewed
    ensureFrame(next).then((f) => {
      if (!f) { warming = null; return; }
      f.iframe.addEventListener('load', () => { if (warming === next) { warming = null; syncFrames(); } }, {once: true});
    });
  }

  // --- prompt cards: answered through POST .../prompts/{id}/answer, with the doc's confirmation tiers ---
  function tableNode(b, fill) {
    const row = (cells, tag) => { const tr = el('tr'); for (const c of cells) { const cell = el(tag); fill(cell, c); tr.append(cell); } return tr; };
    const head = el('thead'), body = el('tbody'), table = el('table');
    head.append(row(b.head, 'th'));
    for (const r of b.rows) body.append(row(r, 'td'));
    table.append(head, body);
    return table;
  }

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
        b.items.forEach((item, i) => {
          const li = el('li');
          if (b.tasks[i]) { const box = el('input'); box.type = 'checkbox'; box.checked = b.tasks[i].checked; box.disabled = true; box.setAttribute('aria-label', b.tasks[i].label); li.append(box, ' '); }
          fill(li, item);
          l.append(li);
        });
        root.append(l);
      } else if (b.t === 'hr') root.append(el('hr'));
      else if (b.t === 'table') root.append(tableNode(b, fill));
    }
    return root;
  }

  // Drafts survive the card re-render every tree patch causes: picks, typed text, scroll-to-end.
  const drafts = {}, scrolledEnd = new Set(), sending = new Set();
  const draftOf = (id) => drafts[id] || (drafts[id] = {picks: {}, text: {}, active: 0, review: false, free: {}});

  // A confirm modal; resolves true on Confirm. Text is set with textContent.
  function confirmDialog(texts) {
    return new Promise((resolve) => {
      const ov = el('div', undefined, 'ws-modal');
      ov.setAttribute('role', 'dialog');
      const box = el('div', undefined, 'ws-confirm');
      const done = (v) => { ov.remove(); resolve(v); };
      const ok = action('Confirm', () => done(true));
      const no = action('Cancel', () => done(false));
      box.append(...texts.map((t) => el('p', t)), el('div', undefined, 'ws-actions'));
      box.lastChild.append(no, ok);
      ov.append(box);
      ov.addEventListener('click', (e) => { if (e.target === ov) done(false); });
      ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') done(false); });
      document.body.append(ov);
      no.focus();
    });
  }

  const lockedFor = (node) => !!node && M.typing(node, typingHolder, holding(node.name)).locked;

  // POST the answer; map the outcome onto the card. A stale answer typed nothing.
  async function submitAnswer(prompt, node, body, card) {
    if (sending.has(prompt.id) || !node) return;
    sending.add(prompt.id);
    card.dataset.sending = '';
    card.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    let outcome;
    try {
      await leaseEvent(node.name, 'blur');  // this tab's own typing must not make its answer busy
      const r = await post('/api/sessions/' + encodeURIComponent(node.name) + '/prompts/' + encodeURIComponent(prompt.id) + '/answer', {...body, via_pm: ctx.pm});
      outcome = M.answerOutcome(r.status, r.data);
    } catch (err) {
      outcome = {kind: 'error', message: 'Could not send the answer (' + ((err && err.message) || 'network error') + ').'};
    }
    sending.delete(prompt.id);
    delete card.dataset.sending;
    if (outcome.kind === 'done') {  // the next tree patch drops the card, in every tab
      delete drafts[prompt.id];
      card.dataset.sent = '';
      card.prepend(el('div', 'Sent. Waiting for the agent to move on…', 'ws-sent'));
      return;
    }
    if (outcome.kind === 'stale') {
      delete drafts[prompt.id];
      const fresh = outcome.prompt ? renderCard(outcome.prompt, node) : null;
      if (fresh) { fresh.prepend(el('div', outcome.message, 'ws-err')); card.replaceWith(fresh); } else card.remove();
      return;
    }
    card.querySelectorAll('button').forEach((b) => { b.disabled = b.dataset.off === '1' || lockedFor(node); });
    let note = card.querySelector('.ws-err');
    if (!note) { note = el('div', undefined, 'ws-err'); card.prepend(note); }
    note.textContent = outcome.message;
  }

  async function chooseAnswer(prompt, node, card, choice, text) {
    const tier = M.confirmTier(prompt, choice.id);
    if (tier.needsText && !String(text || '').trim()) return;
    const texts = [tier.confirm, tier.second].filter(Boolean);
    for (const t of texts) if (!(await confirmDialog([t]))) return;
    await submitAnswer(prompt, node, M.answerBody(prompt, choice.id, text), card);
  }

  function choiceButtons(prompt, node, m, card, planBox) {
    const wrap = el('div', undefined, 'ws-choices');
    const d = draftOf(prompt.id);
    const locked = lockedFor(node);
    const gate = (b, tier) => {
      const wait = tier.needsScrollEnd && !scrolledEnd.has(prompt.id);
      b.disabled = locked || wait;
      b.dataset.off = wait ? '1' : '';
      b.title = locked ? M.typing(node, typingHolder, false).note : wait ? 'Scroll the plan to its end first' : '';
    };
    const gates = [];
    for (const c of m.choices) {
      const tier = M.confirmTier(prompt, c.id);
      const row = el('div', undefined, 'ws-choice-row');
      const b = el('button', c.digit + '  ' + c.label, 'btn ws-choice');
      b.type = 'button';
      let box = null;
      if (c.text || tier.needsText) {
        box = el('textarea'); box.rows = 2; box.placeholder = c.text ? 'Your note' : 'Text to send';
        box.value = d.text[c.id] || '';
        box.oninput = () => { d.text[c.id] = box.value; };
        box.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); b.click(); } };
        b.textContent = c.digit + '  ' + c.label + ' — Send';
      }
      b.onclick = () => chooseAnswer(prompt, node, card, c, box ? box.value : undefined);
      gate(b, tier);
      gates.push([b, tier]);
      row.append(...(box ? [b, box] : [b]));
      wrap.append(row);
    }
    if (planBox) {
      const check = () => {
        if (M.atScrollEnd({connected: planBox.isConnected, clientHeight: planBox.clientHeight, scrollTop: planBox.scrollTop, scrollHeight: planBox.scrollHeight})) {
          scrolledEnd.add(prompt.id);
          gates.forEach(([b, t]) => gate(b, t));
        }
      };
      planBox.addEventListener('scroll', check);
      setTimeout(check, 0);  // a short plan has nothing to scroll
      if (window.ResizeObserver) new ResizeObserver(check).observe(planBox);  // laid out later (hidden pane)
    }
    return wrap;
  }

  function renderCard(prompt, node) {
    const m = M.cardModel(prompt);
    const card = el('section', undefined, 'ws-card');
    card.dataset.type = m.type;
    card.dataset.promptId = m.id;
    const locked = lockedFor(node);
    if (locked) card.dataset.locked = '';
    const head = el('div', undefined, 'ws-card-head');
    const paused = locked && 'paused: typing in another view';  // on the meta line, not a row of its own
    head.append(el('strong', m.title), el('span', [node && (node.title || node.name), m.agent, M.ago(prompt.created_at, Date.now() / 1000), paused].filter(Boolean).join(' · '), 'muted'));
    card.append(head);
    if (m.context) {
      const d = el('details', undefined, 'ws-why');
      d.append(el('summary', 'Why it’s asking'), el('div', m.context));
      card.append(d);
    }
    let planBox = null;
    if (m.plan !== undefined) {
      planBox = el('div', undefined, 'ws-plan');
      planBox.append(renderMarkdown(m.plan));
      card.append(planBox);
      // On a phone the plan opens full screen (same nodes, so the scroll gate keeps working).
      const review = el('button', 'Review plan ›', 'btn ws-review');
      review.type = 'button';
      review.onclick = () => { reviewId = m.id; card.dataset.full = '1'; planBox.scrollTop = 0; };
      const close = el('button', '✕ Close plan', 'btn ws-review-close');
      close.type = 'button';
      close.onclick = () => { reviewId = null; delete card.dataset.full; };
      head.append(close);
      if (reviewId === m.id) card.dataset.full = '1';
      card.insertBefore(review, planBox);
    }
    if (m.command !== undefined) {
      if (m.summary) card.append(el('div', m.summary));
      card.append(el('pre', m.command, 'ws-command'));
    }
    if (m.questions) card.append(questionSteps(prompt, node, m.questions, card));
    if (m.choices) card.append(choiceButtons(prompt, node, m, card, planBox));
    return card;
  }

  // One card per prompt id: a step per question, then a Review step that submits all answers at once.
  // A lone single-select question answers on tap, like the digit in the terminal.
  function questionSteps(prompt, node, questions, card) {
    const box = el('div');
    const d = draftOf(prompt.id);
    const locked = lockedFor(node);
    const lone = questions.length === 1 && !questions[0].multi;
    const picksFor = () => questions.map((q, i) => d.picks[i]);
    const complete = () => questions.every((q, i) => {
      const p = d.picks[i];
      return q.multi ? Array.isArray(p) && p.length : p && (typeof p === 'string' || String(p.text || '').trim());
    });
    const label = (q, i) => { const p = d.picks[i]; return p === undefined ? '—' : Array.isArray(p) ? p.join(', ') : typeof p === 'string' ? p : p.text; };
    const submit = () => submitAnswer(prompt, node, M.questionBody(questions, picksFor()), card);
    const body = el('div');
    const steps = el('div', undefined, 'ws-steps');
    const show = () => {
      [...steps.children].forEach((b, i) => b.classList.toggle('active', !d.review && i === d.active));
      const out = document.createDocumentFragment();
      if (d.review) {
        out.append(el('div', 'Review your answers', 'ws-q'));
        questions.forEach((q, i) => out.append(el('div', (q.header || q.question) + ': ' + label(q, i))));
        const go = action('Submit answers', submit);
        go.disabled = locked || !complete();
        out.append(go);
        body.replaceChildren(out);
        return;
      }
      const q = questions[d.active], i = d.active;
      const advance = () => {
        if (d.active < questions.length - 1) d.active++; else d.review = true;
        show();
      };
      out.append(el('div', q.question, 'ws-q'));
      for (const o of q.options) {
        const row = el('button', undefined, 'ws-option');
        row.type = 'button';
        row.disabled = locked;
        const on = q.multi ? (d.picks[i] || []).includes(o.label) : d.picks[i] === o.label;
        row.setAttribute('aria-pressed', on ? 'true' : 'false');
        row.append(el('span', (q.multi ? (on ? '☑ ' : '☐ ') : '') + o.digit, 'ws-digit'), el('span', o.label, 'ws-label'));
        if (o.description) row.append(el('span', o.description, 'muted ws-desc'));
        row.onclick = () => {
          if (q.multi) {
            const cur = new Set(d.picks[i] || []);
            if (cur.has(o.label)) cur.delete(o.label); else cur.add(o.label);
            d.picks[i] = [...cur];
            show();
          } else {
            d.picks[i] = o.label;
            if (lone) submit(); else advance();
          }
        };
        out.append(row);
      }
      if (!q.multi) {
        const free = el('div', undefined, 'ws-free');
        const ta = el('textarea'); ta.rows = 2; ta.placeholder = 'Type something'; ta.disabled = locked;
        ta.value = (d.picks[i] && d.picks[i].text) || '';
        const send = () => {
          if (!ta.value.trim()) return;
          d.picks[i] = {text: ta.value};
          if (lone) submit(); else advance();
        };
        ta.oninput = () => { if (d.picks[i] && typeof d.picks[i] === 'object') d.picks[i] = {text: ta.value}; };
        ta.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
        free.append(el('span', String(q.options.length + 1), 'ws-digit'), ta, action('Send', send));
        free.lastChild.disabled = locked;
        out.append(free);
      } else {
        const next = action(d.active < questions.length - 1 ? 'Next' : (lone ? 'Submit' : 'Review'), () => (lone ? submit() : advance()));
        next.disabled = locked || !(d.picks[i] || []).length;
        out.append(next);
      }
      body.replaceChildren(out);
    };
    if (questions.length > 1) {
      questions.forEach((q, i) => {
        const b = el('button', q.header || 'Question ' + (i + 1), 'btn');
        b.type = 'button';
        b.onclick = () => { d.active = i; d.review = false; show(); };
        steps.append(b);
      });
      const rv = action('Review', () => { d.review = true; show(); });
      steps.append(rv);
      box.append(steps);
    }
    box.append(body);
    if (questions.length) show();
    return box;
  }

  window.devboxWorkspace.start = start;
  window.devboxWorkspace.select = select;
})();
