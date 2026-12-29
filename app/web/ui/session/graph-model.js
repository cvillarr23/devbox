// The graph view's model: sessions as a layered graph of the session tree, each session's work item,
// its PRs grouped by repo, the epics the work items belong to, links between work items and the
// board's dependencies between efforts, and who messaged whom. Pure, so node tests cover it; the layout takes dagre as an
// argument (app/web/vendor/dagre) instead of importing it.
//
// A session here is the session-card's props plus what the graph needs:
// {name, title?, state, parent?, parentGone?, kind?, key? (the full work-item key), wi?, prs?, needs?,
//  needsOwn? (its own open needs, without its descendants'), todo?, blocked?,
//  links?: [{type: blocks|blocked_by|relates, key}] (the work item's links to other issues),
//  attention?, rollup? (docs/design/attention.md), epic?: {provider, key, title?, url?} (the work item's parent),
//  subagents?: [{id, type}] (the agents' active subagents)}.
// A session that has ended (from /api/history, ui/session/history-model.js) also has ended: true, endedAt,
// parentUid (its parent by uid, since names are reused) and preceded (its parentUid is the PM that took
// over from it, not its parent).

// The layers: node types, plus epics, links (blocked-by and relates-to), and subagents and messages, which are
// off by default.
export const KINDS = {
  session: true,
  wi: true,
  pr: true,
  repo: true,
  epic: true,
  links: true,
  subagent: false,
  messages: false,
};
export const MAX_NODES = 200;
// A lane with more nodes than this starts folded to its PM.
export const LANE_LIMIT = 60;
const SESSION_BOX = [184, 58];
const PILL_H = 30;
const CHAR_W = 8.2; // a JetBrains Mono character at --fs-xs (12.5px compact, 13.5px comfortable)
const JIRA_KEY = /^[A-Z][A-Z0-9]+-\d+$/i;

const byName = (a, b) => String(a.name).localeCompare(String(b.name), undefined, {numeric: true, sensitivity: 'base'});
const pill = (label, extra) => Math.round(Math.min(240, Math.max(96, 44 + label.length * CHAR_W + extra)));
const shortRepo = (repo) =>
  String(repo || '')
    .split('/')
    .pop();

/** S's parent among the shown sessions, or null. An ended session names its parent by uid; a live one
 * by name, which counts only when the link is not to a reused name and only a live session holds it. */
function parentOf(s, byUid, byLiveName) {
  if (s.parentUid) return byUid.get(s.parentUid) || null;
  return s.parent && !s.parentGone ? byLiveName.get(s.parent) || null : null;
}

/** A lane's name: its root's, marked when only ended sessions keep it. */
export const laneName = (s) => (s.ended ? `${s.name} (ended)` : s.name);

/** The sessions to show, depth first from each root, each with its depth, its parent row's session (up)
 * and its lane's name (root): the phone's tree of rows. `root` limits it to the live session of that
 * name and everything below it. Scratch shells are left out. */
export function tree(sessions, {root} = {}) {
  const list = (sessions || []).filter((s) => s && s.name && s.kind !== 'shell');
  const byUid = new Map(list.filter((s) => s.uid).map((s) => [s.uid, s]));
  const byLiveName = new Map();
  for (const s of list) if (!s.ended && !byLiveName.has(s.name)) byLiveName.set(s.name, s);
  const kids = new Map(),
    tops = [];
  for (const s of list) {
    const up = parentOf(s, byUid, byLiveName);
    if (!up || up === s) {
      tops.push(s);
      continue;
    }
    if (!kids.has(up)) kids.set(up, []);
    kids.get(up).push(s);
  }
  for (const k of kids.values()) k.sort(byName);
  const start = root ? list.filter((s) => s.name === root && !s.ended) : tops.sort(byName);
  const out = [],
    seen = new Set();
  const walk = (s, depth, up, lane) => {
    if (seen.has(s)) return;
    seen.add(s);
    out.push({session: s, depth, up, root: lane});
    for (const c of kids.get(s) || []) walk(c, depth + 1, s, lane);
  };
  start.forEach((s) => walk(s, 0, null, laneName(s)));
  // A loop of parents (two ended PMs each naming the other) has no root; show it from its first session.
  if (!root) for (const s of list) if (!seen.has(s)) walk(s, 0, null, laneName(s));
  return out;
}

/** The tree of rows (tree) kept to epic EPIC when there is one: the phone's rows for what the graph shows. */
export const scopedTree = (sessions, {root, epic} = {}) => onEpic(tree(sessions, {root}), epic);

/** ROWS kept to those on epic KEY (by their work item's epic, or by working the epic itself) and the
 * rows above them, so each keeps its path to its lane's root. No KEY keeps every row. */
function onEpic(rows, key) {
  const id = key && linkTarget(key);
  if (!key) return rows;
  const keep = new Set();
  for (const r of rows) {
    const s = r.session;
    const own = s.key && workItemId(workItemProvider(s), s.key, '');
    if (epicOf(s) !== id && own !== id) continue;
    for (let at = r; at && !keep.has(at.session); at = rows.find((x) => x.session === at.up)) keep.add(at.session);
  }
  return rows.filter((r) => keep.has(r.session));
}

/** A session's attention level: the gateway's, or one read from its state before the first tick sends it. */
export function level(s) {
  if (s && s.ended) return 'idle';
  const given = s && s.attention && s.attention.level;
  if (given) return given;
  return s && s.state === 'waiting' ? 'needs' : s && s.state === 'idle' ? 'idle' : 'ontrack';
}

const REASONS = {
  prompt: 'prompt waiting',
  question: 'question asked',
  plan: 'plan to approve',
  stuck: 'stuck',
  ci_red: 'CI red',
  pr_ready: 'PR ready for review',
  blocked: 'blocked',
  needs_item: 'needs you',
  step: 'step needs you',
  stalled: 'no progress',
  unreaped: 'done · unreaped',
  done: 'done',
  changes_requested: 'changes requested',
  ci_wait: 'waiting on CI',
  waiting_on: 'waiting on a PR or session',
  working: 'working',
  idle: 'idle',
};

/** Why a session has its level, with how long the cause has held: "PR ready for review · 12m". Empty
 * without attention. */
export function reasonText(s, nowMs = Date.now()) {
  const a = s && s.attention;
  if (!a || !a.reason) return '';
  const text = REASONS[a.reason] || String(a.reason).replace(/_/g, ' ');
  return a.since ? `${text} · ${since(a.since, nowMs)}` : text;
}

/** An ended session's line: "ended · 3d", with the PM that took over from it when there is one. */
export function endedText(s, nowMs = Date.now()) {
  return ['ended', s.endedAt && since(s.endedAt, nowMs), s.preceded && s.successor && `preceded ${s.successor}`]
    .filter(Boolean)
    .join(' · ');
}

function since(stamp, nowMs) {
  const m = Math.max(0, Math.floor((nowMs - stamp * 1000) / 60000));
  return m < 1 ? 'now' : m < 60 ? m + 'm' : m < 1440 ? Math.floor(m / 60) + 'h' : Math.floor(m / 1440) + 'd';
}

/** [done, total] for a session node's bar: its todo, or else how many of its workflow steps are done. */
export function progress(s) {
  if (s.todo) return s.todo;
  const steps = (s.attention && s.attention.steps) || [];
  return steps.length ? [steps.filter((x) => x.state === 'done').length, steps.length] : null;
}

/** A PM's roll-up as one line: "3 need you · 1 unreaped". Empty when nothing below it needs you. */
export function rollupText(r) {
  if (!r) return '';
  return [r.needs && `${r.needs} need you`, r.check && `${r.check} to check`, r.unreaped && `${r.unreaped} unreaped`]
    .filter(Boolean)
    .join(' · ');
}

function workItemProvider(s) {
  return s.wi && s.wi.kind === 'jira' ? 'jira' : 'github';
}

/** The work item's node id. A GitHub key without a repo ("#9", from a branch name) stays with its
 * own session, since #9 in two repos are two different issues. */
function workItemId(provider, key, sessionKey) {
  const k = String(key).toLowerCase();
  if (provider === 'github' && k.startsWith('#')) return `w:github:${k}@${sessionKey}`;
  return `w:${provider}:${k}`;
}

function workItemLabel(provider, key) {
  if (provider === 'jira') return String(key);
  const [repo, n] = String(key).split('#');
  return repo ? `${shortRepo(repo)}#${n}` : `#${n}`;
}

const prId = (pr) => `p:${String(pr.repo).toLowerCase()}#${pr.n}`;
const repoId = (repo) => `r:${String(repo).toLowerCase()}`;

/** The id a link's key points at, or null for a GitHub key without a repo, which names no one issue. */
function linkTarget(key) {
  const text = String(key || '');
  if (JIRA_KEY.test(text)) return workItemId('jira', text);
  return /^[^#\s]+\/[^#\s]+#\d+$/.test(text) ? workItemId('github', text) : null;
}

/** A session's node id. Names are reused after a session ends, so the uid is part of it when the API has
 * one: a session killed and started again under its name is a new node, and a selection of the old one
 * does not carry over to it. */
export const sessionId = (s) => 's:' + (s.uid ? `${s.name}#${s.uid}` : s.name);

function sessionNode(s) {
  return {
    id: sessionId(s),
    kind: 'session',
    label: s.title || s.name,
    session: s,
    w: SESSION_BOX[0],
    h: SESSION_BOX[1],
    hist: !!s.ended,
  };
}

/** The id of the epic S's work item belongs to, or null (no parent, or a GitHub key without a repo). */
const epicOf = (s) => (s.epic && s.epic.key ? linkTarget(s.epic.key) : null);

// The epic pill has room for its roll-up after the label: a needs count and merged/total PRs.
function epicNode(id, epic) {
  const provider = epic.provider === 'jira' || JIRA_KEY.test(String(epic.key)) ? 'jira' : 'github';
  const label = workItemLabel(provider, epic.key);
  return {
    id,
    kind: 'epic',
    label,
    epic: {...epic, kind: provider, ref: label},
    key: epic.key,
    w: pill(label, 72),
    h: PILL_H,
  };
}

/** One epic's roll-up over the sessions on it, its own PM included: needs count, merged and total PRs. */
function epicRollup(list, id, wiOf) {
  const on = list.filter((s) => epicOf(s) === id || wiOf.get(sessionId(s)) === id);
  const prs = on.flatMap((s) => s.prs || []);
  return {
    needs: on.filter((s) => level(s) === 'needs').length,
    merged: prs.filter((p) => p.state === 'merged').length,
    total: prs.length,
  };
}

const subagentId = (s, a) => `a:${sessionId(s).slice(2)}:${a.id}`;

function workItemNode(s, id) {
  const provider = workItemProvider(s);
  const key = s.key || (s.wi && s.wi.ref);
  const label = workItemLabel(provider, key);
  return {id, kind: 'wi', label, wi: {...s.wi, kind: provider, ref: label}, key, w: pill(label, 0), h: PILL_H};
}

function prNode(pr, kinds) {
  const label = `${shortRepo(pr.repo)}#${pr.n}`;
  return {
    id: prId(pr),
    kind: 'pr',
    label,
    pr,
    repo: kinds.repo ? repoId(pr.repo) : undefined,
    w: pill(label, pr.checks ? 20 : 0),
    h: PILL_H,
  };
}

/** One link between two work items, drawn once per pair whichever end reports it and in whatever order.
 * "blocked_by" is the same edge as "blocks" from the other end, and a blocking link wins over a
 * "relates" one for the same pair, so a dependency is never hidden by a looser link. */
function joinLink(join, edges, from, to, type) {
  const pair = [`${from}>${to}`, `${to}>${from}`];
  if (type !== 'blocks' && type !== 'blocked_by') {
    if (!pair.some((id) => edges.has(id))) join(from, to, 'relates', 'relates to');
    return;
  }
  for (const id of pair) if (edges.has(id) && edges.get(id).label !== 'blocks') edges.delete(id);
  if (type === 'blocks') join(from, to, 'relates', 'blocks');
  else join(to, from, 'relates', 'blocks');
}

// Every node and edge before the cap, in priority order: sessions (tree order), work items, epics, PRs,
// repos, subagents. DEPS are the board's [{from, to}] session uids: effort TO waits on effort FROM. MESSAGES
// are [{from_uid, to_uid, count}], who messaged whom.
function collect(order, kinds, deps = [], messages = []) {
  const nodes = new Map(),
    edges = new Map();
  const add = (n) => {
    if (!nodes.has(n.id)) nodes.set(n.id, n);
    return nodes.get(n.id);
  };
  const join = (from, to, kind, label) => {
    const id = `${from}>${to}`;
    if (!edges.has(id)) edges.set(id, {id, from, to, kind, label});
  };
  const wiOf = new Map(); // session id -> its work item's node id
  const epics = new Map();
  for (const {session: s} of order)
    if (kinds.epic && kinds.wi && epicOf(s) && !epics.has(epicOf(s))) epics.set(epicOf(s), s.epic);
  if (kinds.session) {
    for (const {session: s, up} of order) {
      add(sessionNode(s));
      if (up && s.preceded) join(sessionId(s), sessionId(up), 'preceded', 'preceded by');
      else if (up) join(sessionId(up), sessionId(s), 'parent');
    }
  }
  for (const {session: s} of order) {
    if (!kinds.wi || !(s.key || (s.wi && s.wi.ref))) continue;
    const id = workItemId(workItemProvider(s), s.key || s.wi.ref, sessionId(s).slice(2));
    add(epics.has(id) ? epicNode(id, {...epics.get(id), ...s.wi, key: epics.get(id).key}) : workItemNode(s, id));
    wiOf.set(sessionId(s), id);
    if (kinds.session) join(sessionId(s), id, 'link');
  }
  for (const {session: s} of order) {
    const to = epicOf(s),
      from = wiOf.get(sessionId(s));
    if (!to || !epics.has(to) || !from) continue;
    add(epicNode(to, epics.get(to)));
    if (from !== to) join(from, to, 'epic', 'part of');
  }
  for (const id of epics.keys())
    if (nodes.has(id))
      nodes.get(id).rollup = epicRollup(
        order.map((r) => r.session),
        id,
        wiOf,
      );
  for (const {session: s} of order) {
    if (!kinds.pr) break;
    const from = wiOf.get(sessionId(s)) || (kinds.session ? sessionId(s) : null);
    for (const pr of s.prs || []) {
      if (!pr || !pr.repo || pr.n == null) continue;
      add(prNode(pr, kinds));
      if (kinds.repo) add({id: repoId(pr.repo), kind: 'repo', label: pr.repo, w: 0, h: 0});
      if (from) join(from, prId(pr), 'link');
    }
  }
  for (const {session: s} of order) {
    const from = wiOf.get(sessionId(s));
    for (const link of (from && s.links) || []) {
      const to = linkTarget(link && link.key);
      if (kinds.links && to && to !== from && nodes.has(to)) joinLink(join, edges, from, to, link.type);
    }
  }
  const byUid = new Map(order.filter((r) => r.session.uid).map((r) => [r.session.uid, sessionId(r.session)]));
  for (const d of (kinds.links && kinds.session && deps) || []) {
    const from = byUid.get(d.from),
      to = byUid.get(d.to);
    if (from && to && from !== to) join(from, to, 'dep', 'blocks');
  }
  if (kinds.messages && kinds.session) for (const e of messageEdges(order, messages)) edges.set(e.id, e);
  for (const {session: s} of order) {
    if (!kinds.subagent || !kinds.session) break;
    for (const a of s.subagents || []) {
      if (!a || !a.id) continue;
      const label = String(a.type || 'subagent');
      add({id: subagentId(s, a), kind: 'subagent', label, subagent: a, w: pill(label, 0), h: PILL_H});
      join(sessionId(s), subagentId(s, a), 'sub');
    }
  }
  return markHistory(order, nodes, [...edges.values()]);
}

/** One edge per pair of shown sessions that messaged each other: forth counts from `from` to `to`, back the
 * other way. The ends are in id order, so a reply never flips the edge. Its id is prefixed, since the pair
 * may hold a parent edge too. */
function messageEdges(order, messages) {
  const byUid = new Map(order.filter((r) => r.session.uid).map((r) => [r.session.uid, r.session]));
  const pairs = new Map();
  for (const m of messages || []) {
    const sender = byUid.get(m.from_uid),
      recipient = byUid.get(m.to_uid);
    if (!sender || !recipient || sender === recipient) continue;
    const forth = sessionId(sender) < sessionId(recipient);
    const [a, b] = forth ? [sender, recipient] : [recipient, sender];
    const id = `msg:${sessionId(a)}>${sessionId(b)}`;
    if (!pairs.has(id)) pairs.set(id, {id, a, b, forth: 0, back: 0});
    pairs.get(id)[forth ? 'forth' : 'back'] += m.count;
  }
  return [...pairs.values()].map(messageEdge).sort((a, b) => (a.id < b.id ? -1 : 1));
}

function messageEdge({id, a, b, forth, back}) {
  const label = [forth && `${a.name} → ${b.name}: ${forth}`, back && `${b.name} → ${a.name}: ${back}`]
    .filter(Boolean)
    .join(', ');
  return {id, from: sessionId(a), to: sessionId(b), kind: 'msg', forth, back, count: forth + back, label};
}

/** NODES and EDGES with what only ended sessions reach marked hist, drawn greyed and dashed, and history
 * moved after everything live so the cap drops it first. */
function markHistory(order, nodes, edges) {
  const live = order.filter((r) => !r.session.ended).map((r) => sessionId(r.session));
  const out = new Map();
  for (const e of edges)
    if (!['parent', 'preceded', 'msg'].includes(e.kind)) {
      if (!out.has(e.from)) out.set(e.from, []);
      out.get(e.from).push(e.to);
    }
  const reached = new Set(live);
  for (const todo = [...live]; todo.length;)
    for (const to of out.get(todo.pop()) || [])
      if (!reached.has(to)) {
        reached.add(to);
        todo.push(to);
      }
  const all = [...nodes.values()].map((n) => (n.kind === 'repo' || reached.has(n.id) ? n : {...n, hist: true}));
  const hist = new Set(all.filter((n) => n.hist).map((n) => n.id));
  return {
    nodes: [...all.filter((n) => !n.hist), ...all.filter((n) => n.hist)],
    edges: edges.map((e) => (hist.has(e.from) || hist.has(e.to) ? {...e, hist: true} : e)),
  };
}

/** Keep at most MAX nodes, sessions first; a PR brings its repo box along. */
function cap(all, max) {
  if (all.nodes.length <= max) return all;
  const kept = new Set();
  for (const n of all.nodes.filter((x) => x.kind !== 'repo')) {
    const extra = n.repo && !kept.has(n.repo) ? 1 : 0;
    if (kept.size + 1 + extra > max) break;
    kept.add(n.id);
    if (extra) kept.add(n.repo);
  }
  return {
    nodes: all.nodes.filter((n) => kept.has(n.id)),
    edges: all.edges.filter((e) => kept.has(e.from) && kept.has(e.to)),
  };
}

/** The nodes, each session with the number of its children shown (a PM shows as one) and, for the
 * root of a folded lane, how many sessions it folds. */
function withChildren({nodes, edges}, folded) {
  const count = new Map();
  for (const e of edges) if (e.kind === 'parent') count.set(e.from, (count.get(e.from) || 0) + 1);
  return nodes.map((n) =>
    n.kind === 'session' ? {...n, children: count.get(n.id) || 0, folded: folded.get(laneName(n.session)) || 0} : n,
  );
}

/** The rows of ORDER with the lanes in COLLAPSED folded to their root, and how many sessions each fold hides. */
function fold(order, collapsed) {
  const hidden = new Map();
  const kept = order.filter((r) => {
    if (r.depth === 0 || !collapsed || !collapsed.has(r.root)) return true;
    hidden.set(r.root, (hidden.get(r.root) || 0) + 1);
    return false;
  });
  return {kept, hidden};
}

/** {nodes, edges, total} for SESSIONS. Options: root (one subtree), kinds (the layers shown), max,
 * deps (the board's [{from, to}] session uids), messages (the gateway's [{from_uid, to_uid, count}], drawn
 * with kinds.messages), collapsed (lane names that show their PM only) and epic (an epic key: only the
 * sessions on it, with their paths to their roots). */
export function build(sessions, {root, kinds = KINDS, max = MAX_NODES, deps, messages, collapsed, epic} = {}) {
  const {kept, hidden} = fold(onEpic(tree(sessions, {root}), epic), collapsed);
  const all = collect(kept, {...KINDS, ...kinds}, deps, messages);
  const shown = cap(all, max);
  return {...shown, nodes: withChildren(shown, hidden), total: all.nodes.length};
}

/** The roots whose lane has more than LIMIT nodes with every layer of KINDS shown: the lanes that start folded. */
export function bigLanes(sessions, {root, kinds = KINDS, deps, epic, limit = LANE_LIMIT} = {}) {
  const all = collect(onEpic(tree(sessions, {root}), epic), {...KINDS, ...kinds}, deps);
  const {lane} = laneOf({...all, nodes: withChildren(all, new Map())});
  const size = new Map();
  for (const [id, name] of lane)
    if (name !== NO_LANE && !id.startsWith('r:')) size.set(name, (size.get(name) || 0) + 1);
  return new Set([...size].filter(([, n]) => n > limit).map(([name]) => name));
}

/** What blocks each session, as the labels of the blockers: the work items blocking its own, and the
 * efforts the board says it waits on. For the phone's rows, which have no edges to draw. */
export function blockersOf(graph) {
  const by = new Map(graph.nodes.map((n) => [n.id, n]));
  const out = new Map();
  const note = (id, label) => {
    if (!out.has(id)) out.set(id, []);
    out.get(id).push(label);
  };
  for (const e of graph.edges) {
    if (e.kind === 'dep') note(e.to, by.get(e.from).session.name);
    if (e.kind !== 'relates' || e.label !== 'blocks') continue;
    for (const w of graph.edges)
      if (w.kind === 'link' && w.to === e.to && by.get(w.from).kind === 'session') note(w.from, by.get(e.from).label);
  }
  return out;
}

/** The links between issues as {from, to, label} with their work-item nodes, for the phone's list. */
export function issueLinks(graph) {
  const by = new Map(graph.nodes.map((n) => [n.id, n]));
  return graph.edges
    .filter((e) => e.kind === 'relates')
    .map((e) => ({from: by.get(e.from), to: by.get(e.to), label: e.label}));
}

/** Whether node N waits on the user: a session at the needs level or with open needs, or a PR whose checks fail. */
export function needsMe(n) {
  if (n.kind === 'session') return level(n.session) === 'needs' || (n.session.needsOwn || 0) > 0;
  if (n.kind === 'pr') return n.pr.checks === 'fail';
  return false;
}

/** What the layout depends on: node ids and sizes and the edges. Live state (a session going from
 * working to waiting, a check turning green) leaves it alone, so nodes stay where they are. */
export function structureKey(graph) {
  return (
    graph.nodes.map((n) => `${n.id}:${n.w}:${n.repo || ''}${n.hist ? ':h' : ''}`).join('|') +
    '#' +
    graph.edges.map((e) => e.id).join('|')
  );
}

// A uniform cubic B-spline through dagre's bend points (d3's curveBasis): it starts and ends on the
// first and last point and bends smoothly between.
function basis(points) {
  const r = (v) => Math.round(v * 10) / 10;
  const p = points.map((q) => [q.x, q.y]);
  const last = p[p.length - 1];
  if (p.length < 3) return `M${r(p[0][0])} ${r(p[0][1])} L${r(last[0])} ${r(last[1])}`;
  let d = `M${r(p[0][0])} ${r(p[0][1])} L${r((5 * p[0][0] + p[1][0]) / 6)} ${r((5 * p[0][1] + p[1][1]) / 6)}`;
  for (let i = 2; i <= p.length; i++) {
    const [a, b, c] = [p[i - 2], p[i - 1], p[i] || last];
    d += ` C${r((2 * a[0] + b[0]) / 3)} ${r((2 * a[1] + b[1]) / 3)}, ${r((a[0] + 2 * b[0]) / 3)} ${r((a[1] + 2 * b[1]) / 3)}, ${r((a[0] + 4 * b[0] + c[0]) / 6)} ${r((a[1] + 4 * b[1] + c[1]) / 6)}`;
  }
  return d + ` L${r(last[0])} ${r(last[1])}`;
}

const ARC = 28;

/** A link between two work items: an arc out to the right of both, so it never crosses the columns. */
function arc(a, b) {
  const x1 = a.x + a.w,
    y1 = a.y + a.h / 2,
    x2 = b.x + b.w,
    y2 = b.y + b.h / 2;
  const out = Math.max(x1, x2) + ARC;
  return `M${x1} ${y1} C${out} ${y1}, ${out} ${y2}, ${x2} ${y2}`;
}

/** A message edge: between two columns, a shallow bow from one facing side to the other; within a column, an
 * arc out to the right. Both run low on the nodes, so they stay apart from parent edges and board deps.
 * `at` is the middle of the curve, where the count goes. */
function messageArc(a, b) {
  const y1 = a.y + a.h * 0.75,
    y2 = b.y + b.h * 0.75;
  if (Math.abs(a.x - b.x) < a.w) {
    const x1 = a.x + a.w,
      x2 = b.x + b.w,
      out = Math.max(x1, x2) + ARC;
    return {d: `M${x1} ${y1} C${out} ${y1}, ${out} ${y2}, ${x2} ${y2}`, at: [(x1 + 6 * out + x2) / 8, (y1 + y2) / 2]};
  }
  const rightward = a.x < b.x;
  const x1 = rightward ? a.x + a.w : a.x,
    x2 = rightward ? b.x : b.x + b.w,
    mid = (x1 + x2) / 2;
  return {
    d: `M${x1} ${y1} C${mid} ${y1 + ARC}, ${mid} ${y2 + ARC}, ${x2} ${y2}`,
    at: [mid, (y1 + y2) / 2 + ARC * 0.75],
  };
}

/** Edge E with its path: dagre's when it laid E out, else an arc. */
function drawn(e, paths, by) {
  if (paths.has(e.id)) return {...e, d: basis(paths.get(e.id))};
  const a = by.get(e.from),
    b = by.get(e.to);
  return e.kind === 'msg' ? {...e, ...messageArc(a, b)} : {...e, d: arc(a, b)};
}

const center = (n) => [Math.round(n.x + n.w / 2), n.y];

const LANE_GAP = 16;
const LANE_HEAD = 24; // room at the top of a lane for its PM's name
const NO_LANE = '';
// Edges that may join any two nodes, so they neither decide a node's lane nor take part in a lane's
// layout: they are arcs drawn once the lanes are placed.
const LOOSE = new Set(['relates', 'dep', 'msg']);

/** Each node's lane, named for its root session (laneName). A session belongs to its root, and an
 * earlier PM to the lane of the PM that took over from it; a work item or PR to the first lane (by name)
 * whose sessions reach it, so one shared by two lanes is drawn in the first and linked from the other.
 * Nodes no session reaches go to the unnamed lane. */
function laneOf(graph) {
  const parent = new Map([
    ...graph.edges.filter((e) => e.kind === 'parent').map((e) => [e.to, e.from]),
    ...graph.edges.filter((e) => e.kind === 'preceded').map((e) => [e.from, e.to]),
  ]);
  const rootOf = (id) => {
    let at = id;
    for (let i = 0; parent.has(at) && i < graph.nodes.length; i++) at = parent.get(at);
    return at;
  };
  const lane = new Map();
  const sessions = graph.nodes.filter((n) => n.kind === 'session');
  for (const n of sessions) lane.set(n.id, laneName(graph.nodes.find((r) => r.id === rootOf(n.id)).session));
  // Live lanes by name, then the lanes only ended sessions keep.
  const ended = new Set(sessions.filter((n) => n.session.ended).map((n) => laneName(n.session)));
  const names = [...new Set(lane.values())].sort((a, b) => ended.has(a) - ended.has(b) || byName({name: a}, {name: b}));
  const out = new Map();
  for (const e of graph.edges)
    if (!LOOSE.has(e.kind)) {
      if (!out.has(e.from)) out.set(e.from, []);
      out.get(e.from).push(e.to);
    }
  for (const name of names) {
    const todo = sessions.filter((n) => lane.get(n.id) === name).map((n) => n.id);
    while (todo.length)
      for (const to of out.get(todo.pop()) || [])
        if (!lane.has(to)) {
          lane.set(to, name);
          todo.push(to);
        }
  }
  for (const n of graph.nodes) if (n.kind !== 'repo' && !lane.has(n.id)) lane.set(n.id, NO_LANE);
  return {lane, names: [...lane.values()].includes(NO_LANE) ? [...names, NO_LANE] : names};
}

/** One lane's nodes and edges, with a repo box of its own for the PRs in it: the same repo in two lanes is two boxes. */
function laneGraph(graph, lane, name) {
  const repos = new Map(graph.nodes.filter((n) => n.kind === 'repo').map((n) => [n.id, n]));
  const scoped = (id) => `${id}@${name}`;
  const nodes = [],
    boxes = new Map();
  for (const n of graph.nodes) {
    if (lane.get(n.id) !== name) continue;
    if (n.repo && repos.has(n.repo)) {
      if (!boxes.has(n.repo)) boxes.set(n.repo, {...repos.get(n.repo), id: scoped(n.repo)});
      nodes.push({...n, repo: scoped(n.repo)});
    } else nodes.push(n);
  }
  const mine = new Set(nodes.map((n) => n.id));
  return {
    nodes: [...boxes.values(), ...nodes],
    edges: graph.edges.filter((e) => !LOOSE.has(e.kind) && mine.has(e.from) && mine.has(e.to)),
  };
}

/** One lane laid out by DAGRE, moved down by DY: {nodes, paths (edge id -> bend points), width, height}. */
function layoutLane(sub, dagre, dy) {
  const g = new dagre.graphlib.Graph({compound: true, multigraph: false});
  g.setGraph({rankdir: 'LR', nodesep: 14, ranksep: 56, marginx: 8, marginy: 8});
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of sub.nodes) g.setNode(n.id, n.kind === 'repo' ? {} : {width: n.w, height: n.h});
  for (const n of sub.nodes) if (n.repo && g.hasNode(n.repo)) g.setParent(n.id, n.repo);
  for (const e of sub.edges) g.setEdge(e.from, e.to);
  dagre.layout(g);
  const nodes = sub.nodes.map((n) => {
    const at = g.node(n.id);
    const w = n.kind === 'repo' ? at.width : n.w,
      h = n.kind === 'repo' ? at.height : n.h;
    return {...n, w, h, x: Math.round(at.x - w / 2), y: Math.round(at.y - h / 2) + dy};
  });
  const paths = new Map(sub.edges.map((e) => [e.id, g.edge(e.from, e.to).points.map((q) => ({x: q.x, y: q.y + dy}))]));
  const height = Math.ceil(Math.max(0, ...nodes.map((n) => n.y + n.h - dy)) + 8);
  return {nodes, paths, width: Math.max(0, ...nodes.map((n) => n.x + n.w)), height};
}

/** The graph laid out left to right with DAGRE, one lane per root session stacked top to bottom:
 * {nodes (x, y top-left, w, h), edges (d), width, height, lanes: [{root, y, h}]}. Repo boxes come first so
 * they draw behind; the rest come in reading order, column by column. Links between lanes are arcs drawn
 * once the lanes are placed. */
export function layout(graph, dagre) {
  const {lane, names} = laneOf(graph);
  const placed = [],
    paths = new Map(),
    lanes = [];
  let y = 0;
  for (const name of names) {
    const head = name === NO_LANE ? 0 : LANE_HEAD;
    const one = layoutLane(laneGraph(graph, lane, name), dagre, y + head);
    placed.push(...one.nodes);
    one.paths.forEach((p, id) => paths.set(id, p));
    lanes.push({root: name, y, h: head + one.height});
    y += head + one.height + LANE_GAP;
  }
  const by = new Map(placed.map((n) => [n.id, n]));
  const edges = graph.edges.filter((e) => by.has(e.from) && by.has(e.to)).map((e) => drawn(e, paths, by));
  const arcs = edges.some((e) => !paths.has(e.id));
  const width = Math.ceil(Math.max(0, ...placed.map((n) => n.x + n.w)) + (arcs ? ARC + 8 : 8));
  const height = lanes.length ? lanes[lanes.length - 1].y + lanes[lanes.length - 1].h : 0;
  const order = (a, b) => center(a)[0] - center(b)[0] || a.y - b.y;
  return {
    nodes: [...placed.filter((n) => n.kind === 'repo'), ...placed.filter((n) => n.kind !== 'repo').sort(order)],
    edges,
    width,
    height,
    lanes,
  };
}

/** GRAPH's live nodes and edges at the positions and paths of PLACED, an earlier layout of the same
 * structure (structureKey), so a poll that only changes state, or a link going from blocks to relates
 * to, redraws in place without running dagre again. */
export function place(graph, placed) {
  const live = new Map(graph.nodes.map((n) => [n.id, n]));
  const liveEdges = new Map(graph.edges.map((e) => [e.id, e]));
  const nodes = placed.nodes.map((p) => ({...(live.get(p.id) || p), x: p.x, y: p.y, w: p.w, h: p.h, repo: p.repo}));
  const edges = placed.edges.map((p) => ({...(liveEdges.get(p.id) || p), d: p.d, ...(p.at && {at: p.at})}));
  return {...placed, nodes, edges};
}
