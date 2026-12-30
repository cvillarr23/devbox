// Notes: a per-session notepad persisted at $DEVBOX_STATE_DIR/sessions/<name>/notes.md. Agents in
// the session write the same file with the `devbox-notes` CLI, so the widget polls for outside
// changes and never silently overwrites them. The default view is the rendered Markdown
// (parseMarkdown in ui/base/markdown-model.js, which keeps no raw HTML); Edit switches to the text box.
import {html, useState, useEffect, useRef, NotesPad, Loading, Empty} from 'devbox/ui';
import {foldedTitles, setFold, mergeTick} from '../ui/widgets/notes/notes-model.js';
import {setTask} from '../ui/base/markdown-model.js';

const POLL_MS = 3000;
const SAVE_MS = 800;

// Text that isn't saved yet, kept for a host that unmounts the widget whenever the user looks at another
// session. Only a host that gives `ctx.scope`, an id that no other session ever has, gets this.
function draftsOf(ctx) {
  const key = ctx.scope && 'notesDraft.' + ctx.scope;
  const read = () => (key ? ctx.prefs.get(key, null) : null);
  const write = (draft) => key && ctx.prefs.set(key, draft);
  return {
    read,
    keep: (text, version) => write({text, version}),
    drop: () => read() && write(null),
    // Drops the draft that a save of TEXT made safe. A newer one stays.
    saved: (text) => read()?.text === text && write(null),
  };
}

// The file's text and version with the save, poll and conflict rules. `dirty` and `pendingTick`
// live in a ref because the debounce timer and the unmount save must see the latest values.
function useNotes(ctx) {
  const [text, setTextState] = useState(null);
  const [status, setStatus] = useState('');
  const [conflict, setConflict] = useState(null); // {content, version} waiting in the banner
  const [rev, setRev] = useState(0); // bumped to remount the view after a refused tick
  const s = useRef({
    text: '',
    version: null,
    dirty: false,
    saving: false,
    pendingTick: null,
    timer: null,
    gone: false,
    lastSave: false,
    conflict: null,
  });
  const st = s.current;
  const drafts = draftsOf(ctx);
  const keep = () => drafts.keep(st.text, st.version);
  const show = (t) => {
    st.text = t;
    setTextState(t);
  };
  const showConflict = (r) => {
    st.conflict = r;
    setConflict(r);
    setStatus('Not saved - resolve the change above.');
  };
  const load = (content, version) => {
    show(content);
    st.version = version;
    st.dirty = false;
    st.pendingTick = null;
  };

  function savedAs(content, version) {
    st.version = version;
    drafts.saved(content);
    if (st.text !== content) return keep();
    st.dirty = false;
    st.pendingTick = null;
    setStatus('Saved ' + new Date().toLocaleTimeString());
  }
  function refused(content, held) {
    // A save sent before an earlier one of the same text was answered: it is saved.
    if (held.content === content) return savedAs(content, held.version);
    const merged = mergeTick(setTask, held.content, st.pendingTick);
    if (merged === null) return showConflict(held);
    show(merged);
    st.version = held.version;
    st.dirty = true;
    keep();
  }
  // Brings back text that was never saved. If the file moved since it was typed, the user chooses.
  function restore(content, version) {
    const draft = drafts.read();
    if (!draft) return;
    if (draft.text === content) return drafts.drop();
    show(draft.text);
    st.dirty = true;
    st.version = draft.version;
    if (draft.version !== version) return showConflict({content, version});
    setStatus('Editing...');
    schedule();
  }

  async function save() {
    if (st.saving || st.conflict) return;
    st.saving = true;
    const content = st.text;
    try {
      const r = await ctx.api('/notes', {method: 'PUT', body: {content, base_version: st.version}});
      if (r.ok) savedAs(content, r.data.version);
      else if (r.status === 409) refused(content, r.data);
      else setStatus('Save failed: ' + ((r.data && r.data.error) || r.status));
    } finally {
      st.saving = false;
    }
    if (st.dirty && !st.conflict) {
      if (!st.gone) schedule();
      else finalSave();
    }
  }
  // On teardown, save what is left once: now, or after the PUT in flight if there is one.
  function finalSave() {
    if (st.lastSave || st.saving) return;
    st.lastSave = true;
    save();
  }
  function schedule() {
    if (st.gone) return;
    clearTimeout(st.timer);
    st.timer = setTimeout(save, SAVE_MS);
  }
  async function poll() {
    // Before the first load there is no version to compare: the load itself is the first read.
    if (document.hidden || st.saving || st.conflict || st.version === null) return;
    const r = await ctx.api('/notes');
    if (!r.ok || r.data.version === st.version) return;
    if (st.dirty) showConflict(r.data);
    else load(r.data.content, r.data.version);
  }
  return {
    text,
    status,
    conflict,
    rev,
    async start() {
      const r = await ctx.api('/notes');
      if (!r.ok) throw new Error('could not load notes (' + r.status + ')');
      load(r.data.content, r.data.version);
      restore(r.data.content, r.data.version);
      return () => {
        st.gone = true;
        clearTimeout(st.timer);
        if (st.dirty) finalSave();
      };
    },
    poll,
    edit(t) {
      show(t);
      st.dirty = true;
      st.pendingTick = null;
      keep();
      setStatus('Editing...');
      schedule();
    },
    async tick(task, checked) {
      if (st.saving || st.conflict) {
        setStatus('Not saved - wait for the save or resolve the change above.');
        setRev((n) => n + 1);
        return;
      }
      const next = setTask(st.text, task.line, task.label, checked);
      if (next === null) return;
      // Only a tick on a saved draft may merge on conflict; with typed edits pending, the banner decides.
      st.pendingTick = st.dirty ? null : {line: task.line, label: task.label, checked};
      show(next);
      st.dirty = true;
      keep();
      clearTimeout(st.timer);
      await save();
    },
    theirs() {
      const r = st.conflict;
      st.conflict = null;
      setConflict(null);
      drafts.drop();
      load(r.content, r.version);
      setStatus('Loaded the newer version.');
    },
    mine() {
      const r = st.conflict;
      st.conflict = null;
      setConflict(null);
      st.version = r.version;
      st.dirty = true;
      keep();
      save();
    },
  };
}

function Notes({ctx}) {
  const notes = useNotes(ctx);
  const [error, setError] = useState(null);
  const [edit, setEdit] = useState(() => ctx.prefs.get('notesMode', 'view') === 'edit');
  const foldKey = 'notesFolded.' + ctx.session;
  const [folds, setFolds] = useState(() => foldedTitles(ctx.prefs.get(foldKey, [])));
  const dispose = useRef(null);
  useEffect(() => {
    let live = true;
    notes.start().then(
      (d) => {
        if (live) dispose.current = d;
        else d();
      },
      (e) => live && setError(e.message),
    );
    return () => {
      live = false;
      if (dispose.current) dispose.current();
    };
  }, []);
  useEffect(() => ctx.poll(notes.poll, POLL_MS), []);
  if (error)
    return html`
      <${Empty} err title=${error} />
    `;
  if (notes.text === null)
    return html`
      <${Loading} />
    `;
  const toggleMode = () => {
    ctx.prefs.set('notesMode', edit ? 'view' : 'edit');
    setEdit(!edit);
  };
  const fold = (title, open) => {
    const next = setFold(folds, title, open);
    ctx.prefs.set(foldKey, next);
    setFolds(next);
  };
  return html`
    <${NotesPad}
      content=${notes.text}
      edit=${edit}
      onEdit=${toggleMode}
      onInput=${notes.edit}
      onToggleTask=${notes.conflict ? undefined : notes.tick}
      rev=${notes.rev}
      folds=${folds}
      onFold=${fold}
      conflict=${notes.conflict}
      theirs=${ctx.scope ? notes.conflict?.content : undefined}
      onTheirs=${notes.theirs}
      onMine=${notes.mine}
      status=${notes.status}
      onEscape=${ctx.focusTerminal}
    />
  `;
}

devbox.registerWidget({id: 'notes', title: 'Notes', order: 10, component: Notes});
