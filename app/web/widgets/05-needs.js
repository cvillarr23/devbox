// Needs me: what only the user can do, check or decide, from the session's `needs` widget state.
// Agents add items with `devbox needs add`; the user ticks, adds, edits and reorders them here.
// A tick sends only the new state, so it never conflicts with an agent's add or edit; an edit
// names the item's version and reloads on a conflict instead of overwriting the agent's change.
// It keeps watching while folded, since its badge feeds the header and the phone tab count.
import {html, useState, useEffect, useRef, NeedsList} from 'devbox/ui';
// Relative, so it resolves under the same release-tagged URL as devbox/ui's own import of it.
import * as N from '../ui/widgets/needs/needs-model.js';

const failure = (r) => (r.data && r.data.error) || r.status;

// A request with a transport failure as a result ({ok: false, status: 0}), never a rejection.
async function call(ctx, opts) {
  try {
    return await ctx.api('/widgets/needs', opts);
  } catch (e) {
    return {ok: false, status: 0, data: {error: 'could not reach devbox'}};
  }
}

// The session's items. Reads and writes can overlap, so a response older than one already shown
// is dropped. patch returns the response; the caller decides what happens to an open edit.
function useNeeds(ctx) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [status, setStatus] = useState('');
  const [saving, setSaving] = useState(false);
  const rev = useRef(-1);
  const accept = (doc) => {
    if (typeof doc.rev === 'number' && doc.rev < rev.current) return;
    rev.current = typeof doc.rev === 'number' ? doc.rev : rev.current;
    setItems(doc.items || []);
    setError(null);
  };
  const load = async () => {
    const r = await call(ctx);
    if (r.ok) accept(r.data);
    else setError('Could not load: ' + failure(r));
  };
  const patch = async (ops, done) => {
    setSaving(true);
    const r = await call(ctx, {method: 'PATCH', body: {ops}});
    if (r.ok) {
      accept(r.data);
      setStatus(done || '');
    } else if (r.status === 409) {
      setStatus('It changed meanwhile (probably the agent), so it was reloaded. Try again.');
      await load();
    } else {
      setStatus('Not saved: ' + failure(r));
    }
    setSaving(false);
    return r;
  };
  // Watched while folded too: the header badge, and the phone Widgets tab's count, come from this read.
  useEffect(() => ctx.watchWidget('needs', load), []);
  return {items, error, status, setStatus, saving, patch, load};
}

// The inline edit's values, kept across reloads until Save, Cancel, a conflict, or its item closing.
function useDraft(rows) {
  const [draft, setDraft] = useState(null);
  const [saveError, setSaveError] = useState('');
  useEffect(() => {
    if (draft && rows && !rows.some((row) => row.items[0].id === draft.id)) setDraft(null);
  }, [rows]);
  const latest = useRef(null);
  latest.current = draft;
  return {
    draft,
    saveError,
    setSaveError,
    setDraft: (d) => {
      setSaveError('');
      setDraft(d);
    },
    isCurrent: (d) => latest.current === d,
    rebase: (id, v) => setDraft((d) => (d && d.id === id ? {...d, v} : d)),
  };
}

function Needs({ctx, open, setBadge}) {
  const needs = useNeeds(ctx);
  const [editing, setEditing] = useState(false);
  const [doneOpen, setDoneOpen] = useState(() => ctx.prefs.get('needsDoneOpen', false));
  const rows = needs.items && N.rows(needs.items, ctx.session);
  const closed = needs.items ? N.closed(needs.items, ctx.session) : [];
  const edit = useDraft(rows);
  useEffect(
    () => setBadge(rows && rows.length ? rows.length + ' open' : null, {tone: 'waiting'}),
    [rows && rows.length],
  );

  const tick = (row, checked) =>
    needs.patch(
      N.stateOps(row.items, checked ? 'done' : 'open')[ctx.session] || [],
      checked ? 'Done. The agent that asked was told.' : 'Reopened.',
    );
  // Moves go by displayed rows, so a keyed row moves with all its members.
  const move = (row, at, dir) => {
    const ops = N.moveOps(needs.items, rows, at, dir);
    if (ops.length) needs.patch(ops);
  };
  const dismiss = (row) => needs.patch(N.stateOps(row.items, 'dismissed')[ctx.session] || [], 'Dismissed.');
  const add = async (fields) => (await needs.patch([{op: 'add', fields}], 'Added.')).ok;
  const save = async (draft) => {
    if (needs.saving) return;
    const fields = Object.fromEntries(Object.entries(draft.fields).map(([k, v]) => [k, (v || '').trim()]));
    if (!fields.text) return edit.setSaveError('The text is required.');
    const r = await needs.patch([{op: 'update', id: draft.id, base_v: draft.v, fields}], 'Saved.');
    // Only the draft that was submitted closes; text typed while Save was pending stays.
    if ((r.ok || r.status === 409) && edit.isCurrent(draft)) edit.setDraft(null);
    else if (r.ok) {
      // Text typed while Save was pending stays; it now builds on the version just saved, so its own Save is not a 409.
      const saved = ((r.data && r.data.items) || []).find((i) => i.id === draft.id);
      if (saved) edit.rebase(draft.id, saved.v);
    }
  };
  const setDone = (v) => {
    ctx.prefs.set('needsDoneOpen', v);
    setDoneOpen(v);
  };
  // Also while folded: the badge and the phone tab count need the read, and the watch only calls load when the rev moves.
  const retry = () => {
    if (!document.hidden) needs.load();
  };

  return html`
    <${NeedsList}
      rows=${rows}
      closed=${closed}
      status=${needs.status}
      error=${needs.error}
      onRetry=${retry}
      saving=${needs.saving}
      editing=${editing}
      onEditing=${(v) => {
        setEditing(v);
        edit.setDraft(null);
      }}
      draft=${edit.draft}
      onDraft=${edit.setDraft}
      saveError=${edit.saveError}
      onTick=${tick}
      onMove=${move}
      onDismiss=${dismiss}
      onSave=${save}
      onAdd=${add}
      doneOpen=${doneOpen}
      onDoneOpen=${setDone}
    />
  `;
}

devbox.registerWidget({id: 'needs', title: 'Needs me', order: 5, component: Needs});
