// The graph page's live data: the gateway-wide event stream (GET /api/events, docs/design/pm-workspace.md)
// folded into one map of tree nodes, and each node's live fields laid over its /api/sessions entry.
// Pure, so node tests cover it.

/** STATE ({rev, nodes: {name: node}}, or null before the first snapshot) after one stream event. A
 * snapshot replaces everything; a patch at or below the rev already held is stale and changes nothing;
 * a patch's null node is a session that ended. */
export function reduce(state, kind, data) {
  if (!data || typeof data !== 'object') return state;
  if (kind === 'snapshot') return {rev: Number(data.rev) || 0, nodes: {...(data.nodes || {})}};
  if (kind !== 'patch' || !state || !(Number(data.rev) > state.rev)) return state;
  const nodes = {...state.nodes};
  for (const [name, node] of Object.entries(data.nodes || {})) {
    if (node === null) delete nodes[name];
    else nodes[name] = node;
  }
  return {rev: Number(data.rev), nodes};
}

/** The sessions NODES holds, as one string: when it changes, a session started or ended and the
 * /api/sessions list (ports, metadata) must be read again. */
export function roster(nodes) {
  return Object.values(nodes || {})
    .map((n) => `${n.name}#${n.uid || ''}`)
    .sort()
    .join('|');
}

/** ENTRY (an /api/sessions entry) with the live fields of NODE, its tree node, in the entry's own field
 * names. A node for another session of the same name (a different uid) is not laid over it. */
export function overlay(entry, node) {
  if (!node || (node.uid && entry.uid && node.uid !== entry.uid)) return entry;
  return {
    ...entry,
    status: node.state || entry.status,
    title: node.title || entry.title,
    needs_open: node.needs_open || 0,
    todo: node.todo,
    blockers: node.blockers || 0,
    pr_list: node.prs || [],
    work_item_shown: node.work_item || entry.work_item_shown,
    attention: node.attention || entry.attention,
    rollup: node.rollup === undefined ? entry.rollup : node.rollup,
    ci_wait: node.ci_wait,
    last_activity_at: node.last_activity_at || entry.last_activity_at,
    stuck: node.stuck || undefined,
    widget_revs: node.widget_revs || {},
    agents: node.agents || [],
    model: node.model,
  };
}

/** Every active subagent of an entry's agents, as [{id, type}]. */
export function subagents(entry) {
  return (entry.agents || []).flatMap((a) =>
    ((a && a.signals && a.signals.subagents && a.signals.subagents.active) || [])
      .filter((x) => x && x.id)
      .map((x) => ({id: String(x.id), type: x.type || 'subagent'})),
  );
}

/** The board's dependencies as the graph takes them: [{from, to}] session uids, effort TO waiting on FROM. */
export function boardDeps(doc) {
  return ((doc && doc.items) || [])
    .filter((i) => i && i.kind === 'dep' && i.uid && i.on_uid)
    .map((i) => ({from: i.on_uid, to: i.uid}));
}

/** The sessions whose board the graph reads: those with a board widget, keyed by name, with its rev. */
export function boards(entries) {
  return new Map(
    entries.filter((e) => ((e.widget_revs || {}).board || 0) > 0).map((e) => [e.name, e.widget_revs.board]),
  );
}
