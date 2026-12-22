// Needs me: what only the user can do, check or decide, from the session's `needs` widget state.
// Agents add items with `devbox needs add`; the user ticks, adds, edits and reorders them here.
// A tick sends only the new state, so it never conflicts with an agent's add or edit; an edit
// names the item's version and reloads on a conflict instead of overwriting the agent's change.
devbox.registerWidget({
  id: 'needs',
  title: 'Needs me',
  order: 5,
  async mount(el, ctx) {
    const N = window.devboxNeeds;
    const M = window.devboxWorkspaceModel;
    el.innerHTML = `
      <div class="needs-bar"><span class="muted needs-empty"></span><button class="btn needs-mini" data-act="edit" type="button">Edit</button></div>
      <div class="needs-list"></div>
      <details class="needs-done" hidden><summary></summary><div></div></details>
      <form class="needs-add">
        <input name="text" placeholder="Add something you need to do…" aria-label="New item" autocomplete="off">
        <select name="kind" aria-label="Kind">${N.KINDS.map((k) => `<option>${k}</option>`).join('')}</select>
        <button class="btn" type="submit">Add</button>
      </form>
      <div class="muted status">&nbsp;</div>`;
    const list = el.querySelector('.needs-list');
    const doneBox = el.querySelector('.needs-done');
    const empty = el.querySelector('.needs-empty');
    const editBtn = el.querySelector('[data-act=edit]');
    const status = el.querySelector('.status');
    const form = el.querySelector('.needs-add');
    let items = [], rev = -1, editing = false, retry = null, gone = false;
    let draft = null;  // {id, v, fields}: the edit form's values, kept across re-renders until Save, Cancel or a conflict
    let draftForm = null;
    doneBox.open = ctx.prefs.get('needsDoneOpen', false);
    doneBox.addEventListener('toggle', () => ctx.prefs.set('needsDoneOpen', doneBox.open));

    const setStatus = (t) => { status.textContent = t || ' '; };
    const failure = (r) => (r.data && r.data.error) || r.status;

    // Reads and writes can overlap, so a response older than one already shown is dropped.
    function accept(doc) {
      if (typeof doc.rev === 'number' && doc.rev < rev) return;
      rev = typeof doc.rev === 'number' ? doc.rev : rev;
      items = doc.items || [];
    }

    // A request with a transport failure as a result ({ok: false, status: 0}), never a rejection.
    async function call(opts) {
      try { return await ctx.api('/widgets/needs', opts); } catch (e) { return {ok: false, status: 0, data: {error: 'could not reach devbox'}}; }
    }

    // A failed read retries on its own: the shared poll calls load again only when the rev moves.
    async function load() {
      clearTimeout(retry);
      if (gone) return;
      const r = await call();
      if (gone) return;
      if (!r.ok) {
        setStatus('Could not load: ' + failure(r) + '. Retrying…');
        retry = setTimeout(load, 5000);
        return;
      }
      accept(r.data);
      render();
    }

    // Returns the response; the caller decides what happens to an open edit.
    async function patch(ops, done) {
      const r = await call({method: 'PATCH', body: {ops}});
      if (r.ok) {
        accept(r.data);
        setStatus(done || '');
      } else if (r.status === 409) {
        setStatus('It changed meanwhile (probably the agent), so it was reloaded. Try again.');
        await load();
      } else {
        setStatus('Not saved: ' + failure(r));
      }
      render();
      return r;
    }

    function render() {
      const rows = N.rows(items, ctx.session);
      if (draft && !rows.some((row) => row.items[0].id === draft.id)) { draft = null; draftForm = null; }
      empty.textContent = rows.length ? '' : 'Nothing needs you.';
      ctx.setBadge(rows.length ? rows.length + ' open' : null, {tone: 'waiting'});
      editBtn.textContent = editing ? 'Done editing' : 'Edit';
      editBtn.hidden = !rows.length && !editing;
      const focused = draftForm && draftForm.contains(document.activeElement) ? document.activeElement : null;
      const caret = focused && focused.selectionStart;
      list.replaceChildren(...rows.map((row, i) => (draft && draft.id === row.items[0].id ? editForm(row.items[0]) : rowNode(row, rows, i))));
      if (focused) { focused.focus(); if (typeof caret === 'number') focused.setSelectionRange(caret, caret); }
      const closed = N.closed(items, ctx.session);
      doneBox.hidden = !closed.length;
      doneBox.querySelector('summary').textContent = closed.length + ' done';
      doneBox.querySelector('div').replaceChildren(...closed.map((i) => rowNode(N.closedRow(i))));
    }

    function rowNode(row, rows, at) {
      const actions = editing && N.isOpen(row.items[0]) ? () => editActions(row, rows, at) : null;
      return N.renderRow(row, {ago: M && M.ago, onTick, actions});
    }

    function onTick(row, checked, box) {
      box.disabled = true;
      const ops = N.stateOps(row.items, checked ? 'done' : 'open')[ctx.session] || [];
      patch(ops, checked ? 'Done. The agent that asked was told.' : 'Reopened.');
    }

    // Moves go by displayed rows, so a keyed row moves with all its members.
    function editActions(row, rows, at) {
      const move = (dir) => { const ops = N.moveOps(items, rows, at, dir); if (ops.length) patch(ops); };
      const first = row.items[0];
      return [N.button('↑', 'Move up', () => move(-1)), N.button('↓', 'Move down', () => move(1)),
        N.button('✎', 'Edit', () => { draft = {id: first.id, v: first.v, fields: {text: first.text, kind: first.kind, link: first.link, command: first.command}}; draftForm = null; render(); }),
        N.button('Dismiss', 'No longer needed', () => patch(N.stateOps(row.items, 'dismissed')[ctx.session] || [], 'Dismissed.'))];
    }

    // The inline editor: the draft's values (the command in a textarea, so a multi-line one keeps its lines), saved with the version it was opened at. Built once
    // per draft and reused, so a re-render from another write keeps what was typed.
    function editForm() {
      if (draftForm) return draftForm;
      const f = document.createElement('form');
      f.className = 'needs-edit';
      const field = (name, label, tag = 'input') => {
        const input = document.createElement(tag);
        input.name = name;
        input.value = draft.fields[name] || '';
        input.placeholder = label;
        input.setAttribute('aria-label', label);
        input.oninput = () => { draft.fields[name] = input.value; };
        return input;
      };
      const kind = document.createElement('select');
      kind.name = 'kind';
      for (const k of N.KINDS) kind.append(new Option(k, k, false, k === draft.fields.kind));
      kind.onchange = () => { draft.fields.kind = kind.value; };
      const save = N.button('Save', '', null);
      save.type = 'submit';
      f.append(field('text', 'Text'), kind, field('link', 'Link (https://…)'), field('command', 'Command', 'textarea'), save,
        N.button('Cancel', '', () => { draft = null; draftForm = null; render(); }));
      f.onsubmit = async (e) => {
        e.preventDefault();
        const fields = Object.fromEntries(Object.entries(draft.fields).map(([k, v]) => [k, (v || '').trim()]));
        if (!fields.text) return setStatus('The text is required.');
        const saving = draft;
        const r = await patch([{op: 'update', id: saving.id, base_v: saving.v, fields}], 'Saved.');
        if ((r.ok || r.status === 409) && draft === saving) { draft = null; draftForm = null; render(); }
      };
      draftForm = f;
      return f;
    }

    editBtn.onclick = () => { editing = !editing; draft = null; draftForm = null; render(); };
    form.onsubmit = async (e) => {
      e.preventDefault();
      const text = form.elements.text.value.trim();
      if (!text) return;
      if ((await patch([{op: 'add', fields: {text, kind: form.elements.kind.value}}], 'Added.')).ok) form.elements.text.value = '';
    };

    ctx.onDispose(() => { gone = true; clearTimeout(retry); });
    ctx.watchWidget('needs', load);
  },
});
