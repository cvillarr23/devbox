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
