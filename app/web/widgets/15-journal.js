// Journal: the session's timestamped, typed entries (devbox journal add, the journal_add MCP
// tool, and PR entries devbox keeps live), newest first, under the hand-off status block.
// Filter chips by type, an author filter (the "agent" view is #40's agent log) and search narrow
// the list; a click expands an entry. A session with children can switch to its subtree's curated
// outcomes or every entry below it. Old `## Agent log` notes lines show as read-only progress.
devbox.registerWidget({
  id: 'journal',
  title: 'Journal',
  order: 15,
  async mount(el, ctx) {
    const J = window.devboxJournal;
    const N = window.devboxNeeds;
    const M = window.devboxWorkspaceModel;
    el.innerHTML = `
      <div class="journal-status-box"></div>
      <div class="journal-bar">
        <div class="journal-seg" role="group" aria-label="Scope" hidden></div>
        <div class="journal-seg" role="group" aria-label="Author"></div>
        <input class="journal-search" type="search" placeholder="Search…" aria-label="Search the journal">
      </div>
      <div class="journal-chips" role="group" aria-label="Filter by type"></div>
      <div class="journal-list"></div>
      <form class="journal-add">
        <select name="type" aria-label="Type">${J.USER_TYPES.map((t) => `<option>${t}</option>`).join('')}</select>
        <input name="text" placeholder="Add a note, decision, link…" aria-label="New entry" autocomplete="off">
        <button class="btn" type="submit">Add</button>
      </form>
      <div class="muted status">&nbsp;</div>`;
    const statusBox = el.querySelector('.journal-status-box');
    const [scopeSeg, authorSeg] = el.querySelectorAll('.journal-seg');
    const search = el.querySelector('.journal-search');
    const chips = el.querySelector('.journal-chips');
    const list = el.querySelector('.journal-list');
    const form = el.querySelector('.journal-add');
    const status = el.querySelector('.status');
    const prefList = (key) => { const v = ctx.prefs.get(key, []); return Array.isArray(v) ? v.filter((t) => J.TYPES.includes(t)) : []; };
    let types = prefList('journalTypes');
    let author = J.AUTHORS.includes(ctx.prefs.get('journalAuthor')) ? ctx.prefs.get('journalAuthor') : 'all';
    let scope = J.SCOPES.includes(ctx.prefs.get('journalScope')) ? ctx.prefs.get('journalScope') : 'curated';
    let entries = [], legacy = [], current = null, rev = -1, hasChildren = false, treeSig = '', retry = null, loading = 0;
    const expanded = new Set();

    const setStatus = (t) => { status.textContent = t || ' '; };
    const failure = (r) => (r.data && r.data.error) || r.status;
    const effectiveScope = () => (hasChildren ? scope : 'mine');
    async function call(path, opts) {
      try { return await ctx.api(path, opts); } catch (e) { return {ok: false, status: 0, data: {error: 'could not reach devbox'}}; }
    }

    // One read per scope; a response older than one already shown is dropped. A failed read retries.
    async function load() {
      clearTimeout(retry);
      const ticket = ++loading;
      const s = effectiveScope();
      const own = await call(J.scopePath('mine'));
      const tree = s === 'mine' ? null : await call(J.scopePath(s));
      if (ticket !== loading) return;
      const failed = [own, tree].find((r) => r && !r.ok);
      if (failed) {
        setStatus('Could not load: ' + failure(failed) + '. Retrying…');
        retry = setTimeout(load, 5000);
        return;
      }
      if (s === 'mine' && typeof own.data.rev === 'number' && own.data.rev < rev) return;
      rev = typeof own.data.rev === 'number' ? own.data.rev : rev;
      entries = s === 'mine' ? (own.data.items || []).map((e) => ({...e, session: null})) : J.merge(own.data.items, tree.data.items);
      setStatus('');
      render();
    }

    async function loadStatus() {
      const r = await call('/widgets/status');
      if (!r.ok) return;
      current = (r.data.items || []).find((i) => i.id === 'status') || null;
      renderStatus();
    }

    // Old `## Agent log` lines from the notes, for sessions started before the journal.
    async function loadLegacy() {
      const r = await call('/notes');
      legacy = r.ok ? J.legacyAgentLog(r.data.content) : [];
      render();
    }

    // Whether this session has children (so the scope switch shows), and a subtree view's reload
    // trigger: the tree's journal revs, polled while a subtree scope is shown.
    async function watchTree() {
      const r = await call('/tree?depth=10');
      if (r.ok && r.data && r.data.nodes) {
        const had = hasChildren;
        hasChildren = !!((r.data.nodes[ctx.session] || {}).children || []).length;
        const sig = J.treeRevs(r.data.nodes, ctx.session);
        if (had !== hasChildren || (effectiveScope() !== 'mine' && sig !== treeSig)) { treeSig = sig; renderSegs(); load(); }
        treeSig = sig;
      }
      setTimeout(watchTree, document.hidden ? 30000 : hasChildren && effectiveScope() !== 'mine' ? 4000 : 20000);
    }

    function segButton(text, pressed, onclick, title) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'journal-chip';
      b.textContent = text;
      if (title) b.title = title;
      b.setAttribute('aria-pressed', String(pressed));
      b.onclick = onclick;
      return b;
    }

    function renderSegs() {
      scopeSeg.hidden = !hasChildren;
      const scopeTitle = {mine: 'This session only', curated: "Yours plus your subtree's decisions, PRs, releases, fixes, blockers and hand-offs", subtree: 'Every entry in your subtree'};
      const scopeText = {mine: 'mine', curated: 'curated', subtree: 'whole subtree'};
      scopeSeg.replaceChildren(...J.SCOPES.map((s) => segButton(scopeText[s], s === scope, () => {
        scope = s; ctx.prefs.set('journalScope', s); renderSegs(); load();
      }, scopeTitle[s])));
      const authorTitle = {all: 'Everyone', agent: "Agents' entries: the agent log", user: 'Your entries', auto: 'Entries devbox added (PRs)'};
      authorSeg.replaceChildren(...J.AUTHORS.map((a) => segButton(a, a === author, () => {
        author = a; ctx.prefs.set('journalAuthor', a); renderSegs(); render();
      }, authorTitle[a])));
    }

    function renderStatus() {
      statusBox.replaceChildren(...(current ? [J.renderStatus(current, {ago: M && M.ago})] : []));
    }

    function shown() {
      return effectiveScope() === 'mine' ? entries.concat(legacy) : entries;
    }

    function render() {
      const all = shown();
      const visible = J.filter(all, {types, author, query: search.value});
      chips.replaceChildren(segButton('all', !types.length, () => setTypes([])),
        ...J.chipTypes(all, types).map((t) => segButton(t, types.includes(t), () => setTypes(types.includes(t) ? types.filter((x) => x !== t) : types.concat(t)))));
      const source = effectiveScope() !== 'mine';
      const nodes = visible.map((e) => J.renderEntry(e, {expanded: expanded.has(key(e)), source, commandChip: N && N.commandChip,
        onToggle: (x) => { expanded.has(key(x)) ? expanded.delete(key(x)) : expanded.add(key(x)); render(); }}));
      if (!nodes.length) nodes.push(Object.assign(document.createElement('div'), {className: 'muted journal-empty',
        textContent: all.length ? 'No entries match.' : 'No entries yet. Agents add them with devbox journal add.'}));
      list.replaceChildren(...nodes);
    }

    const key = (e) => (e.session || '') + '/' + e.id;
    function setTypes(next) { types = next; ctx.prefs.set('journalTypes', types); render(); }

    search.addEventListener('input', render);
    search.addEventListener('keydown', (e) => { if (e.key === 'Escape') { search.value = ''; render(); ctx.focusTerminal(); } });
    form.onsubmit = async (e) => {
      e.preventDefault();
      const fields = J.addFields(form.elements.type.value, form.elements.text.value);
      if (!fields.text && !fields.link && !fields.command) return;
      const r = await call('/widgets/journal', {method: 'PATCH', body: {ops: [{op: 'add', fields}]}});
      if (!r.ok) return setStatus('Not saved: ' + failure(r));
      form.elements.text.value = '';
      setStatus('Added.');
      load();
    };

    renderSegs();
    renderStatus();
    ctx.watchWidget('journal', load);
    ctx.watchWidget('status', loadStatus);
    ctx.watchWidget('notes', loadLegacy);
    watchTree();
  },
});
