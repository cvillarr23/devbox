// How the dashboard sorts, groups and summarises sessions: the home page's cards, the graph and a PM's
// children. Pure, so node tests cover it.
const text = (a, b) => String(a).localeCompare(String(b), undefined, {numeric: true, sensitivity: 'base'});
function value(s, key) {
  if (key === 'agent') return (s.agent_names || []).join(', ') || 'No active agent';
  if (key === 'folder') return (s.folders || []).join(', ') || 'Unknown folder';
  if (key === 'repo') return (s.repositories || []).map((r) => r.path).join(', ') || 'No repository detected';
  if (key === 'status') return s.status || 'idle';
  if (key === 'name') return s.name;
  return s[key];
}
// A session's link is "parent" or "parent:pane".
const parentOf = (s) => String(s.parent || '').split(':')[0];
const ORDER = ['waiting', 'working', 'done', 'idle'];
function aggregate(items) {
  const counts = {};
  for (const s of items) counts[s.status || 'idle'] = (counts[s.status || 'idle'] || 0) + 1;
  return Object.keys(counts)
    .sort((a, b) => (ORDER.indexOf(a) + 1 || 9) - (ORDER.indexOf(b) + 1 || 9))
    .map((k) => counts[k] + ' ' + k)
    .join(', ');
}
// A PM's children and their descendants, with the aggregate state of all of them and their open Needs-me items.
function summary(sessions, name) {
  const found = [],
    seen = new Set([name]);
  let level = [name];
  while (level.length) {
    // A link whose parent ended (parent_gone) names a later session that reused the name: not a child.
    const next = sessions.filter(
      (s) => level.includes(parentOf(s)) && !seen.has(s.name) && s.kind !== 'shell' && !s.parent_gone,
    );
    next.forEach((s) => seen.add(s.name));
    found.push(...next);
    level = next.map((s) => s.name);
  }
  const direct = found.filter((s) => parentOf(s) === name).length;
  const needs = found.reduce((n, s) => n + (s.needs_open || 0), 0);
  return {children: direct, total: found.length, aggregate: aggregate(found), needs};
}
// The link names a parent that is no longer a session. Scratch shells never are "parent ended".
function parentEnded(sessions, s) {
  const parent = parentOf(s);
  return !!parent && s.kind !== 'shell' && (!!s.parent_gone || !sessions.some((o) => o.name === parent));
}
function arrange(sessions, sort, direction, group) {
  const names = new Set(sessions.map((s) => s.name));
  const sorted = [...sessions].sort((a, b) => {
    const av = value(a, sort),
      bv = value(b, sort);
    // Unknown timestamps always sort last, in either direction.
    if (av == null || bv == null) return av == null && bv == null ? text(a.name, b.name) : av == null ? 1 : -1;
    const cmp = typeof av === 'number' ? av - bv : text(av, bv);
    return cmp * (direction === 'asc' ? 1 : -1) || text(a.name, b.name);
  });
  const groups = new Map();
  for (const session of sorted) {
    const key =
      group === 'none'
        ? ''
        : group === 'parent'
          ? names.has(parentOf(session))
            ? parentOf(session)
            : ''
          : value(session, group);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(session);
  }
  return [...groups].sort((a, b) => text(a[0], b[0]));
}

export {arrange, parentOf, summary, parentEnded, aggregate};
