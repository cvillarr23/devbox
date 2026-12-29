// The Agent todo list: the model shared by the sidebar widget and its catalog fixtures. Pure
// functions over the `todo` widget's items (text, state: pending | in_progress | done | blocked,
// note: why a step is blocked), so node tests cover them without a DOM; ui/widgets/todo/todo.js renders them.

export const STATES = ['pending', 'in_progress', 'done', 'blocked'];
const ORDER = {in_progress: 0, blocked: 1, pending: 2, done: 3};
const stateOf = (i) => (STATES.includes(i.state) ? i.state : 'pending');

// The steps with the one in progress first, then blockers, pending and done, each group in list order.
export function ordered(items) {
  return (items || [])
    .map((item, at) => ({item, at}))
    .sort((a, b) => ORDER[stateOf(a.item)] - ORDER[stateOf(b.item)] || a.at - b.at)
    .map((x) => x.item);
}

export function summary(items) {
  const list = items || [];
  const count = (s) => list.filter((i) => stateOf(i) === s).length;
  return {
    done: count('done'),
    total: list.length,
    blocked: count('blocked'),
    active: list.find((i) => stateOf(i) === 'in_progress') || null,
  };
}

// The header badge: done of total, or nothing for an empty plan. A blocker turns it red.
export function badge(items) {
  const s = summary(items);
  return s.total
    ? {text: s.done + '/' + s.total, tone: s.blocked ? 'bad' : s.done === s.total ? 'done' : undefined}
    : null;
}

// A tick sends only the new state, so it never conflicts with an agent's edit of the same step.
export const tickOps = (item, checked) => [{op: 'update', id: item.id, fields: {state: checked ? 'done' : 'pending'}}];
// A remove names the version shown, so a step the agent edited meanwhile conflicts (409, reload) instead of vanishing.
export const removeOps = (item) => [{op: 'remove', id: item.id, base_v: item.v}];
export const addOps = (text) => [{op: 'add', fields: {text}}];
