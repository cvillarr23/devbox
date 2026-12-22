// The sidebar's widget layout: the built-in defaults for a session's level plus the session's own
// override (meta `layout`: {order, hidden, closed}). Pure, so the host and its menu share one rule.

// Needs me comes first at every level; Activity stays open, Agent todo and Notes start folded.
const DEFAULTS = {
  worker: {order: ['needs', 'activity', 'todo', 'notes', 'work', 'agents', 'settings', 'usage'], closed: ['todo', 'notes']},
  pm: {order: ['needs', 'activity', 'todo', 'notes', 'work', 'agents', 'settings', 'usage'], closed: ['todo', 'notes']},
};

export const levelOf = (hasChildren) => (hasChildren ? 'pm' : 'worker');

// WIDGETS in display order with their fold state: [{widget, hidden, closed}].
// A widget the override doesn't name goes after the named ones, by its registered order, so a
// widget added later still shows. Ids the override names that no longer exist are ignored.
export function resolveLayout(widgets, level, override) {
  const base = DEFAULTS[level] || DEFAULTS.worker;
  const own = override || {};
  const ranking = own.order && own.order.length ? own.order : base.order;
  const rank = (w) => { const i = ranking.indexOf(w.id); return i < 0 ? ranking.length + (typeof w.order === 'number' ? w.order : 100) : i; };
  const hidden = new Set(own.hidden || []);
  // A widget that registers defaultOpen: false starts folded wherever the level's defaults are silent.
  const folded = [...base.closed, ...widgets.filter((w) => w.defaultOpen === false).map((w) => w.id)];
  const closed = {...Object.fromEntries(folded.map((id) => [id, true])), ...(own.closed || {})};
  return [...widgets].sort((a, b) => rank(a) - rank(b)).map((widget) => ({widget, hidden: hidden.has(widget.id), closed: !!closed[widget.id]}));
}

// The override that records ROWS (as resolveLayout returned them, possibly edited): the full order,
// the hidden ids and every fold state, so later default changes don't move what the user chose.
export function overrideOf(rows) {
  return {
    order: rows.map((r) => r.widget.id),
    hidden: rows.filter((r) => r.hidden).map((r) => r.widget.id),
    closed: Object.fromEntries(rows.map((r) => [r.widget.id, r.closed])),
  };
}

export const withFold = (rows, id, closed) => rows.map((r) => (r.widget.id === id ? {...r, closed} : r));
export const withHidden = (rows, id, hidden) => rows.map((r) => (r.widget.id === id ? {...r, hidden} : r));

// Moves widget ID one place up (-1) or down (1) among all rows, hidden ones included.
export function moved(rows, id, step) {
  const at = rows.findIndex((r) => r.widget.id === id);
  const to = at + step;
  if (at < 0 || to < 0 || to >= rows.length) return rows;
  const next = [...rows];
  [next[at], next[to]] = [next[to], next[at]];
  return next;
}

const settled = (layout, widgets, level) => JSON.stringify(overrideOf(resolveLayout(widgets, level, layout || {})));
const READS = 3;

// The stored layout, from the freshest read refresh() can give. A read that a newer one overtook
// (`fresh` false, e.g. the Work widget's poll) may be older than what the page now holds, so read
// again, a few times at most. A read that fails falls back to what the page has (stored()).
async function storedLayout({refresh, stored}) {
  try {
    let r = await refresh();
    for (let n = 1; r.fresh === false && n < READS; n++) r = await refresh();
    return (r.data || {}).layout || {};
  } catch { return stored() || {}; }
}

// A save that finds the layout neither as the failed attempt built on it (`base`) nor as the attempt
// wrote it (`next`) has met an edit from elsewhere, and does not guess which of the two to keep.
export const CONFLICT = 'The layout changed on another device or tab. Your edit was not applied; make it again.';

// Saves one layout edit: LITERAL as it is, or CHANGE applied to the stored layout. Resolves with the
// override written. ATTEMPT ({base, next}, from a failed save) makes this a retry: the layout is read
// first, and if it already is `next` the failed write had committed and nothing is sent; if it still is
// `base` the change is applied again; otherwise the save fails with a conflict. A failure carries
// `attempt`, so Retry can tell a committed write from one that wasn't.
export async function saveLayout({change, literal, attempt, widgets, level, refresh, stored, write}) {
  let base;
  let next = literal;
  try {
    if (!next || attempt) {
      base = await storedLayout({refresh, stored});
      if (attempt && settled(base, widgets, level) === settled(attempt.next, widgets, level)) return attempt.next;
      if (attempt && settled(base, widgets, level) !== settled(attempt.base, widgets, level)) throw Object.assign(new Error(CONFLICT), {conflict: true});
      if (!literal) next = overrideOf(change(resolveLayout(widgets, level, base)));
    }
    await write(next);
    return next;
  } catch (e) {
    const error = e instanceof Error ? e : new Error(String(e));
    if (!error.conflict && !error.attempt) error.attempt = {base: attempt ? attempt.base : base, next};
    throw error;
  }
}

// The record the host keeps of a failed save, for Retry. A conflict has nothing to retry.
export function failedSave(error, {change, literal}) {
  const text = error.conflict ? error.message : 'Could not save the layout: ' + ((error && error.message) || error);
  return {text, change, literal, attempt: error.attempt, retryable: !error.conflict};
}

// The arguments that make saveLayout run FAILED again.
export const retryOf = ({change, literal, attempt}) => ({change, literal, attempt});
