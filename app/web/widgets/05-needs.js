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
      <div class="needs-bar"><span class="muted needs-count"></span><button class="btn needs-mini" data-act="edit" type="button">Edit</button></div>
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
    const count = el.querySelector('.needs-count');
    const editBtn = el.querySelector('[data-act=edit]');
    const status = el.querySelector('.status');
    const form = el.querySelector('.needs-add');
    let items = [], editing = false, formOpen = null;  // formOpen: the item id whose edit form is shown
    doneBox.open = ctx.prefs.get('needsDoneOpen', false);
    doneBox.addEventListener('toggle', () => ctx.prefs.set('needsDoneOpen', doneBox.open));

    const setStatus = (t) => { status.textContent = t || ' '; };

    async function load() {
      const r = await ctx.api('/widgets/needs');
      if (!r.ok) return setStatus('Could not load: ' + ((r.data && r.data.error) || r.status));
      items = r.data.items || [];
      if (!formOpen) render();
    }

    async function patch(ops, done) {
      const r = await ctx.api('/widgets/needs', {method: 'PATCH', body: {ops}});
      if (r.ok) {
        items = r.data.items;
        setStatus(done || '');
      } else if (r.status === 409) {
        setStatus('It changed meanwhile (probably the agent), so it was reloaded. Try again.');
        await load();
      } else {
        setStatus('Not saved: ' + ((r.data && r.data.error) || r.status));
      }
      formOpen = null;
      render();
      return r.ok;
    }

    function render() {
      const rows = N.rows(items, ctx.session);
      count.textContent = rows.length ? rows.length + ' open' : 'Nothing needs you.';
      editBtn.textContent = editing ? 'Done editing' : 'Edit';
      editBtn.hidden = !rows.length && !editing;
      list.replaceChildren(...rows.map((row) => (formOpen === row.items[0].id ? editForm(row.items[0]) : rowNode(row))));
      const closed = N.closed(items, ctx.session);
      doneBox.hidden = !closed.length;
      doneBox.querySelector('summary').textContent = closed.length + ' done';
      doneBox.querySelector('div').replaceChildren(...closed.map((i) => rowNode(N.closedRow(i))));
    }

    function rowNode(row) {
      return N.renderRow(row, {ago: M && M.ago, onTick, actions: editing && N.isOpen(row.items[0]) ? editActions : null});
    }

    function onTick(row, checked, box) {
      box.disabled = true;
      const ops = N.stateOps(row.items, checked ? 'done' : 'open')[ctx.session] || [];
      patch(ops, checked ? 'Done. The agent that asked was told.' : 'Reopened.');
    }

    function editActions(row) {
      const id = row.items[0].id;
      const move = (dir) => { const op = N.moveOp(items, id, dir); if (op) patch([op]); };
      return [N.button('↑', 'Move up', () => move(-1)), N.button('↓', 'Move down', () => move(1)),
        N.button('✎', 'Edit', () => { formOpen = id; render(); }),
        N.button('Dismiss', 'No longer needed', () => patch(N.stateOps(row.items, 'dismissed')[ctx.session] || [], 'Dismissed.'))];
    }

    // The inline editor for ITEM: text, kind, link and command, saved with its version.
    function editForm(item) {
      const f = document.createElement('form');
      f.className = 'needs-edit';
      const field = (name, label, value) => {
        const input = document.createElement('input');
        input.name = name;
        input.value = value || '';
        input.placeholder = label;
        input.setAttribute('aria-label', label);
        return input;
      };
      const kind = document.createElement('select');
      kind.name = 'kind';
      for (const k of N.KINDS) kind.append(new Option(k, k, false, k === item.kind));
      const save = N.button('Save', '', null);
      save.type = 'submit';
      f.append(field('text', 'Text', item.text), kind, field('link', 'Link (https://…)', item.link),
        field('command', 'Command', item.command), save, N.button('Cancel', '', () => { formOpen = null; render(); }));
      f.onsubmit = (e) => {
        e.preventDefault();
        const fields = {text: f.elements.text.value.trim(), kind: kind.value, link: f.elements.link.value.trim(), command: f.elements.command.value.trim()};
        if (!fields.text) return setStatus('The text is required.');
        patch([{op: 'update', id: item.id, base_v: item.v, fields}], 'Saved.');
      };
      return f;
    }

    editBtn.onclick = () => { editing = !editing; formOpen = null; render(); };
    form.onsubmit = async (e) => {
      e.preventDefault();
      const text = form.elements.text.value.trim();
      if (!text) return;
      if (await patch([{op: 'add', fields: {text, kind: form.elements.kind.value}}], 'Added.')) form.elements.text.value = '';
    };

    ctx.watchWidget('needs', load);
  },
});
