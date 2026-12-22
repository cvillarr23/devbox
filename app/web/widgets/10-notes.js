// Notes: a per-session notepad persisted at
// $DEVBOX_STATE_DIR/sessions/<name>/notes.md. Agents in the session
// write the same file with the `devbox-notes` CLI, so the widget polls for
// outside changes and never silently overwrites them. The default view is the
// rendered Markdown (devboxWorkspaceModel.parseMarkdown, which keeps no raw
// HTML); Edit switches to the text box.
devbox.registerWidget({
  id: 'notes',
  title: 'Notes',
  order: 10,
  async mount(el, ctx) {
    el.innerHTML = `
      <div class="banner" hidden>
        Notes changed outside this page (probably an agent).
        <div class="actions">
          <button class="btn" data-act="theirs">Load theirs</button>
          <button class="btn" data-act="mine">Keep mine</button>
        </div>
      </div>
      <div class="notes-bar">
        <button class="btn" data-act="mode"></button>
      </div>
      <div class="notes-md" hidden></div>
      <textarea rows="16" hidden spellcheck="false"
        placeholder="Notes for this session. Agents can add to them with: devbox-notes append &quot;...&quot;"></textarea>
      <div class="muted status">&nbsp;</div>`;
    const M = window.devboxWorkspaceModel;
    const ta = el.querySelector('textarea');
    const view = el.querySelector('.notes-md');
    const modeBtn = el.querySelector('[data-act=mode]');
    const banner = el.querySelector('.banner');
    const status = el.querySelector('.status');
    let version = null;   // version of the file the textarea is based on
    let dirty = false;    // textarea has edits not yet saved
    let saving = false;
    let remote = null;    // {content, version} waiting in the conflict banner
    let timer = null;
    let pendingTick = null;  // {line, label, checked} while the only unsaved change is a ticked box
    let gone = false;     // unmounted: one last save may still run, but nothing schedules more
    let lastSave = false; // that last save has been started
    let mode = ctx.prefs.get('notesMode', 'view') === 'edit' ? 'edit' : 'view';
    const foldKey = 'notesFolded.' + ctx.session;

    const setStatus = (t) => { status.textContent = t || ' '; };
    const setText = (content, v) => {
      ta.value = content;
      version = v;
      dirty = false;
      pendingTick = null;
      renderView();
    };
    const showConflict = (r) => {
      remote = r;
      banner.hidden = false;
      setStatus('Not saved - resolve the change above.');
    };

    async function save() {
      if (saving || !banner.hidden) return;
      saving = true;
      const content = ta.value;
      try {
        const r = await ctx.api('/notes', {method: 'PUT', body: {content, base_version: version}});
        if (r.ok) {
          version = r.data.version;
          if (ta.value === content) {
            dirty = false;
            pendingTick = null;
            setStatus('Saved ' + new Date().toLocaleTimeString());
          }
        } else if (r.status === 409) {
          if (!mergeTick(r.data)) showConflict(r.data);
        } else {
          setStatus('Save failed: ' + ((r.data && r.data.error) || r.status));
        }
      } finally {
        saving = false;
      }
      if (dirty && banner.hidden) { if (!gone) schedule(); else finalSave(); }
    }

    // On teardown, save what is left once: now, or after the PUT in flight if there is one.
    function finalSave() {
      if (lastSave || saving) return;
      lastSave = true;
      save();
    }

    // A ticked box is a one-line change, so when the file moved under it, tick the same task in
    // the newer content and save on top of that instead of asking. Anything else still conflicts.
    function mergeTick(remoteNow) {
      if (!pendingTick) return false;
      const merged = M.setTask(remoteNow.content, pendingTick.line, pendingTick.label, pendingTick.checked);
      if (merged === null) return false;
      ta.value = merged;
      version = remoteNow.version;
      dirty = true;
      renderView();
      return true;
    }

    async function tick(task, checked) {
      if (saving || !banner.hidden) {
        renderView();
        setStatus('Not saved - wait for the save or resolve the change above.');
        return;
      }
      const next = M.setTask(ta.value, task.line, task.label, checked);
      if (next === null) { renderView(); return; }
      // Only a tick on a saved draft may merge on conflict; with typed edits pending, the banner decides.
      const tickOnly = !dirty;
      ta.value = next;
      dirty = true;
      pendingTick = tickOnly ? {line: task.line, label: task.label, checked} : null;
      renderView();
      clearTimeout(timer);
      await save();
    }

    function schedule() {
      if (gone) return;
      clearTimeout(timer);
      timer = setTimeout(save, 800);
    }

    async function poll() {
      if (document.hidden || saving || !banner.hidden) return;
      const r = await ctx.api('/notes');
      if (!r.ok || r.data.version === version) return;
      if (dirty) showConflict(r.data);
      else setText(r.data.content, r.data.version);
    }

    const node = (tag, text, cls) => {
      const n = document.createElement(tag);
      if (text !== undefined) n.textContent = text;
      if (cls) n.className = cls;
      return n;
    };
    function fill(parent, inlines) {
      for (const i of inlines) {
        if (i.t === 'text') parent.append(document.createTextNode(i.text));
        else if (i.t === 'link') {
          const a = node('a', i.text);
          a.href = i.href; a.target = '_blank'; a.rel = 'noopener noreferrer';
          parent.append(a);
        } else parent.append(node({code: 'code', strong: 'strong', em: 'em'}[i.t], i.text));
      }
    }
    function copyText(text) {
      const fallback = () => {
        const t = document.createElement('textarea');
        t.value = text;
        document.body.append(t);
        t.select();
        try { return document.execCommand('copy'); } finally { t.remove(); }
      };
      if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text).catch(fallback);
      return Promise.resolve(fallback());
    }
    function codeBlock(text) {
      const wrap = node('div', undefined, 'notes-code');
      const btn = node('button', 'Copy', 'btn');
      btn.type = 'button';
      btn.addEventListener('click', async () => {
        await copyText(text);
        btn.textContent = 'Copied';
        setTimeout(() => { btn.textContent = 'Copy'; }, 1500);
      });
      wrap.append(btn, node('pre', text));
      return wrap;
    }
    function listBlock(b) {
      const l = node(b.ordered ? 'ol' : 'ul');
      b.items.forEach((item, i) => {
        const li = node('li');
        const task = b.tasks[i];
        if (task) {
          li.className = 'task';
          const box = node('input');
          box.type = 'checkbox';
          box.checked = task.checked;
          box.setAttribute('aria-label', task.label);
          box.addEventListener('change', () => tick(task, box.checked));
          li.append(box, document.createTextNode(' '));
        }
        fill(li, item);
        l.append(li);
      });
      return l;
    }
    function tableBlock(b) {
      const t = node('table');
      const row = (cells, tag) => {
        const tr = node('tr');
        for (const c of cells) { const cell = node(tag); fill(cell, c); tr.append(cell); }
        return tr;
      };
      const head = node('thead');
      head.append(row(b.head, 'th'));
      const body = node('tbody');
      for (const r of b.rows) body.append(row(r, 'td'));
      t.append(head, body);
      const scroll = node('div', undefined, 'notes-scroll');
      scroll.append(t);
      return scroll;
    }
    function blockNode(b) {
      if (b.t === 'h') { const h = node('h' + Math.min(b.level + 2, 6)); fill(h, b.inline); return h; }
      if (b.t === 'p') { const p = node('p'); fill(p, b.inline); return p; }
      if (b.t === 'pre') return codeBlock(b.text);
      if (b.t === 'hr') return node('hr');
      if (b.t === 'list') return listBlock(b);
      return tableBlock(b);
    }

    const folded = () => { const v = ctx.prefs.get(foldKey, []); return Array.isArray(v) ? v : []; };
    // A level-2 heading folds everything up to the next heading of level 1 or 2.
    function section(h) {
      const d = node('details', undefined, 'notes-fold');
      const sum = node('summary');
      fill(sum, h.inline);
      d.append(sum);
      d.open = !folded().includes(h.text);
      d.addEventListener('toggle', () => {
        const rest = folded().filter((t) => t !== h.text);
        ctx.prefs.set(foldKey, d.open ? rest : rest.concat(h.text));
      });
      return d;
    }

    function renderView() {
      if (mode !== 'view') return;
      const top = view.scrollTop;
      view.replaceChildren();
      let target = view;
      for (const b of M.parseMarkdown(ta.value)) {
        if (b.t === 'h' && b.level <= 2) target = view;
        if (b.t === 'h' && b.level === 2) { const d = section(b); view.append(d); target = d; continue; }
        target.append(blockNode(b));
      }
      if (!view.childNodes.length) view.append(node('p', 'No notes yet. Press Edit to write some.', 'muted'));
      view.scrollTop = top;
    }

    function applyMode() {
      view.hidden = mode !== 'view';
      ta.hidden = mode !== 'edit';
      modeBtn.textContent = mode === 'view' ? 'Edit' : 'Done';
      renderView();
    }
    modeBtn.addEventListener('click', () => {
      mode = mode === 'view' ? 'edit' : 'view';
      ctx.prefs.set('notesMode', mode);
      applyMode();
      if (mode === 'edit') ta.focus();
    });

    ta.addEventListener('input', () => {
      dirty = true;
      pendingTick = null;
      setStatus('Editing...');
      schedule();
    });
    ta.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') ctx.focusTerminal();
    });
    banner.addEventListener('click', (e) => {
      const act = e.target.dataset.act;
      if (!act || !remote) return;
      banner.hidden = true;
      if (act === 'theirs') {
        setText(remote.content, remote.version);
        setStatus('Loaded the newer version.');
      } else {
        // Overwrite on top of the version we now know about.
        version = remote.version;
        dirty = true;
        save();
      }
      remote = null;
    });

    const r = await ctx.api('/notes');
    if (!r.ok) throw new Error('could not load notes (' + r.status + ')');
    setText(r.data.content, r.data.version);
    applyMode();
    ctx.poll(poll, 3000);
    // An edit still waiting for its debounced save is saved now rather than dropped.
    ctx.onDispose(() => { gone = true; clearTimeout(timer); if (dirty) finalSave(); });
  },
});
