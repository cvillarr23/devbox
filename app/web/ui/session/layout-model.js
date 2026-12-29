// The sidebar's widget layout: the built-in defaults for a session's level, the user's own default
// (the gateway's `widgets.layout`, shared across devices) and the session's own override (meta
// `layout`: {order, hidden, closed}), each over the one before. Pure, so the host and its menu share one rule.

// Needs me comes first at every level; Activity stays open, Agent todo, Notes, Files and Git start folded
// (Git so that no git command runs until someone asks).
const DEFAULTS = {
  worker: {
    order: ['needs', 'activity', 'todo', 'notes', 'ports', 'files', 'work', 'git', 'agents', 'settings', 'usage'],
    closed: ['todo', 'notes', 'files', 'git'],
  },
  pm: {
    order: ['needs', 'activity', 'todo', 'notes', 'ports', 'files', 'work', 'git', 'agents', 'settings', 'usage'],
    closed: ['todo', 'notes', 'files', 'git'],
  },
};

export const levelOf = (hasChildren) => (hasChildren ? 'pm' : 'worker');

// WIDGETS in display order with their fold state: [{widget, hidden, closed}].
// MINE is the user's default for LEVEL, in the same shape as the override.
// A widget the override doesn't name goes after the named ones, by its registered order, so a
// widget added later still shows. Ids the override names that no longer exist are ignored.
export function resolveLayout(widgets, level, override, mine) {
  const base = DEFAULTS[level] || DEFAULTS.worker;
  const own = override || {};
  const user = mine || {};
  const ranking = [own.order, user.order].find((order) => order && order.length) || base.order;
  const rank = (w) => {
    const i = ranking.indexOf(w.id);
    return i < 0 ? ranking.length + (typeof w.order === 'number' ? w.order : 100) : i;
  };
  const hidden = new Set(own.hidden || user.hidden || []);
  // A widget that registers defaultOpen: false starts folded wherever the level's defaults are silent.
  const folded = [...base.closed, ...widgets.filter((w) => w.defaultOpen === false).map((w) => w.id)];
  const closed = {...Object.fromEntries(folded.map((id) => [id, true])), ...(user.closed || {}), ...(own.closed || {})};
  return [...widgets]
    .sort((a, b) => rank(a) - rank(b))
    .map((widget) => ({widget, hidden: hidden.has(widget.id), closed: !!closed[widget.id]}));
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

// An override with every field present and ids in a fixed order, so two overrides that mean the same
// compare equal. Ids of widgets that failed to load are kept; {} (no override) differs from the defaults written out.
const canon = (o) =>
  JSON.stringify({
    order: (o && o.order) || null,
    hidden: [...((o && o.hidden) || [])].sort(),
    closed: Object.entries((o && o.closed) || {}).sort(([a], [b]) => (a < b ? -1 : 1)),
  });
const READS = 3;

// The stored layout, from the freshest read refresh() can give. A read that a newer one overtook
// (`fresh` false, e.g. the Work widget's poll) may be older than what the page holds, so read again,
// a few times at most; if none is the freshest the save stops rather than write from a stale one.
// A read that fails stops it too, unless OPTIONAL: then the page's copy (stored()) stands in.
async function storedLayout({refresh, stored, optional}) {
  try {
    for (let n = 0; n < READS; n++) {
      const r = await refresh();
      if (r.fresh !== false) return (r.data || {}).layout || {};
    }
  } catch (e) {
    if (!optional) throw e;
    return stored() || {};
  }
  if (optional) return stored() || {};
  throw new Error('the layout kept changing while it was read');
}

// A retry that finds the layout neither as the failed attempt built on it (`base`) nor as the attempt
// wrote it (`next`) has met an edit from elsewhere, and does not guess which of the two to keep.
export const CONFLICT =
  'The layout changed on another device or tab. Check how it looks now: your edit may already be applied.';

// Saves one layout edit: LITERAL as it is, or CHANGE applied to the stored layout. Resolves with the
// override written. ATTEMPT ({base, next}, from a failed save) makes this a retry: the stored layout
// must be read first, and if it already is `next` the failed write had committed and nothing is sent;
// if it still is `base` the save goes ahead; otherwise it fails with a conflict. A failure carries
// `attempt`, so Retry can tell a committed write from one that wasn't.
export async function saveLayout({change, literal, attempt, widgets, level, mine, refresh, stored, write}) {
  let base;
  let next = literal;
  try {
    base = await storedLayout({refresh, stored, optional: !attempt && !!literal});
    if (attempt && canon(base) === canon(attempt.next)) return attempt.next;
    if (attempt && canon(base) !== canon(attempt.base)) throw Object.assign(new Error(CONFLICT), {conflict: true});
    if (!literal) next = overrideOf(change(resolveLayout(widgets, level, base, mine)));
    await write(next);
    return next;
  } catch (e) {
    const error = e instanceof Error ? e : new Error(String(e));
    if (!error.conflict && !error.attempt && next) error.attempt = {base: attempt ? attempt.base : base, next};
    else if (!error.conflict && !error.attempt && attempt) error.attempt = attempt;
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
