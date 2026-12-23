// The graph view's model: sessions as a layered graph of the session tree, each session's work item,
// its PRs grouped by repo, and links between work items. Pure, so node tests cover it; the layout
// takes dagre as an argument (app/web/vendor/dagre) instead of importing it.
//
// A session here is the session-card's props plus what the graph needs:
// {name, title?, state, parent?, parentGone?, kind?, key? (the full work-item key), wi?, prs?, needs?,
//  needsOwn? (its own open needs, without its descendants'), todo?, blocked?,
//  links?: [{type: blocks|blocked_by|relates, key}] (the work item's links to other issues)}.

export const KINDS = {session: true, wi: true, pr: true, repo: true};
export const MAX_NODES = 200;
const SESSION_BOX = [184, 58];
const PILL_H = 30;
const CHAR_W = 8.2;   // a JetBrains Mono character at --fs-xs (12.5px compact, 13.5px comfortable)
const JIRA_KEY = /^[A-Z][A-Z0-9]+-\d+$/i;

const byName = (a, b) => String(a.name).localeCompare(String(b.name), undefined, {numeric: true, sensitivity: 'base'});
const pill = (label, extra) => Math.round(Math.min(240, Math.max(96, 44 + label.length * CHAR_W + extra)));
const shortRepo = (repo) => String(repo || '').split('/').pop();

// The link to a parent counts only when the parent is shown and the link is not to a reused name.
const parentShown = (s, names) => !!s.parent && !s.parentGone && names.has(s.parent);

function roots(list, names) {
  return list.filter((s) => !parentShown(s, names)).sort(byName);
}

function childrenOf(list) {
  const kids = new Map();
  for (const s of list) {
    if (!s.parent || s.parentGone) continue;
    if (!kids.has(s.parent)) kids.set(s.parent, []);
    kids.get(s.parent).push(s);
  }
  for (const k of kids.values()) k.sort(byName);
  return kids;
}

/** The sessions to show, depth first from each root, with their depth: the phone's tree of rows.
 * `root` limits it to that session and everything below it. Scratch shells are left out. */
export function tree(sessions, {root} = {}) {
  const list = (sessions || []).filter((s) => s && s.name && s.kind !== 'shell');
  const names = new Set(list.map((s) => s.name));
  const kids = childrenOf(list);
  const start = root ? list.filter((s) => s.name === root) : roots(list, names);
  const out = [], seen = new Set();
  const walk = (s, depth) => {
    if (seen.has(s.name)) return;
    seen.add(s.name);
    out.push({session: s, depth});
    for (const c of kids.get(s.name) || []) walk(c, depth + 1);
  };
  start.forEach((s) => walk(s, 0));
  return out;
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
  return {id: sessionId(s), kind: 'session', label: s.title || s.name, session: s, w: SESSION_BOX[0], h: SESSION_BOX[1]};
}

function workItemNode(s, id) {
  const provider = workItemProvider(s);
  const key = s.key || (s.wi && s.wi.ref);
  const label = workItemLabel(provider, key);
  return {id, kind: 'wi', label, wi: {...s.wi, kind: provider, ref: label}, key, w: pill(label, 0), h: PILL_H};
}

function prNode(pr, kinds) {
  const label = `${shortRepo(pr.repo)}#${pr.n}`;
  return {id: prId(pr), kind: 'pr', label, pr, repo: kinds.repo ? repoId(pr.repo) : undefined, w: pill(label, pr.checks ? 20 : 0), h: PILL_H};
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

// Every node and edge before the cap, in priority order: sessions (tree order), work items, PRs, repos.
function collect(order, kinds) {
  const nodes = new Map(), edges = new Map();
  const add = (n) => { if (!nodes.has(n.id)) nodes.set(n.id, n); return nodes.get(n.id); };
  const join = (from, to, kind, label) => { const id = `${from}>${to}`; if (!edges.has(id)) edges.set(id, {id, from, to, kind, label}); };
  const names = new Set(order.map((r) => r.session.name));
  const ids = new Map(order.map((r) => [r.session.name, sessionId(r.session)]));
  const wiOf = new Map();
  if (kinds.session) {
    for (const {session: s} of order) {
      add(sessionNode(s));
      if (parentShown(s, names)) join(ids.get(s.parent), sessionId(s), 'parent');
    }
  }
  for (const {session: s} of order) {
    if (!kinds.wi || !(s.key || (s.wi && s.wi.ref))) continue;
    const id = workItemId(workItemProvider(s), s.key || s.wi.ref, sessionId(s).slice(2));
    add(workItemNode(s, id));
    wiOf.set(s.name, id);
    if (kinds.session) join(sessionId(s), id, 'link');
  }
  for (const {session: s} of order) {
    if (!kinds.pr) break;
    const from = wiOf.get(s.name) || (kinds.session ? sessionId(s) : null);
    for (const pr of s.prs || []) {
      if (!pr || !pr.repo || pr.n == null) continue;
      add(prNode(pr, kinds));
      if (kinds.repo) add({id: repoId(pr.repo), kind: 'repo', label: pr.repo, w: 0, h: 0});
      if (from) join(from, prId(pr), 'link');
    }
  }
  for (const {session: s} of order) {
    const from = wiOf.get(s.name);
    for (const link of (from && s.links) || []) {
      const to = linkTarget(link && link.key);
      if (to && to !== from && nodes.has(to)) joinLink(join, edges, from, to, link.type);
    }
  }
  return {nodes: [...nodes.values()], edges: [...edges.values()]};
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
  return {nodes: all.nodes.filter((n) => kept.has(n.id)), edges: all.edges.filter((e) => kept.has(e.from) && kept.has(e.to))};
}

/** The nodes, each session with the number of its children shown (a PM shows as one). */
function withChildren({nodes, edges}) {
  const count = new Map();
  for (const e of edges) if (e.kind === 'parent') count.set(e.from, (count.get(e.from) || 0) + 1);
  return nodes.map((n) => (n.kind === 'session' ? {...n, children: count.get(n.id) || 0} : n));
}

/** {nodes, edges, total} for SESSIONS. Options: root (one subtree), kinds (node types shown) and max. */
export function build(sessions, {root, kinds = KINDS, max = MAX_NODES} = {}) {
  const all = collect(tree(sessions, {root}), {...KINDS, ...kinds});
  const shown = cap(all, max);
  return {...shown, nodes: withChildren(shown), total: all.nodes.length};
}

/** The links between issues as {from, to, label} with their work-item nodes, for the phone's list. */
export function issueLinks(graph) {
  const by = new Map(graph.nodes.map((n) => [n.id, n]));
  return graph.edges.filter((e) => e.kind === 'relates').map((e) => ({from: by.get(e.from), to: by.get(e.to), label: e.label}));
}

/** Whether node N waits on the user: a waiting session, one with open needs, or a PR whose checks fail. */
export function needsMe(n) {
  if (n.kind === 'session') return n.session.state === 'waiting' || (n.session.needsOwn || 0) > 0;
  if (n.kind === 'pr') return n.pr.checks === 'fail';
  return false;
}

/** What the layout depends on: node ids and sizes and the edges. Live state (a session going from
 * working to waiting, a check turning green) leaves it alone, so nodes stay where they are. */
export function structureKey(graph) {
  return graph.nodes.map((n) => `${n.id}:${n.w}:${n.repo || ''}`).join('|') + '#' + graph.edges.map((e) => e.id).join('|');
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
  const x1 = a.x + a.w, y1 = a.y + a.h / 2, x2 = b.x + b.w, y2 = b.y + b.h / 2;
  const out = Math.max(x1, x2) + ARC;
  return `M${x1} ${y1} C${out} ${y1}, ${out} ${y2}, ${x2} ${y2}`;
}

const center = (n) => [Math.round(n.x + n.w / 2), n.y];

const LANE_GAP = 16;
const LANE_HEAD = 24;   // room at the top of a lane for its PM's name
const NO_LANE = '';

/** Each node's lane, the name of its root session. A session belongs to its root; a work item or PR
 * to the first lane (by name) whose sessions reach it, so one shared by two lanes is drawn in the first
 * and linked from the other. Nodes no session reaches go to the unnamed lane. */
function laneOf(graph) {
  const parent = new Map(graph.edges.filter((e) => e.kind === 'parent').map((e) => [e.to, e.from]));
  const rootOf = (id) => { let at = id; for (let i = 0; parent.has(at) && i < graph.nodes.length; i++) at = parent.get(at); return at; };
  const lane = new Map();
  const sessions = graph.nodes.filter((n) => n.kind === 'session');
  for (const n of sessions) lane.set(n.id, graph.nodes.find((r) => r.id === rootOf(n.id)).session.name);
  const names = [...new Set(lane.values())].sort((a, b) => byName({name: a}, {name: b}));
  const out = new Map();
  for (const e of graph.edges) if (e.kind !== 'relates') { if (!out.has(e.from)) out.set(e.from, []); out.get(e.from).push(e.to); }
  for (const name of names) {
    const todo = sessions.filter((n) => lane.get(n.id) === name).map((n) => n.id);
    while (todo.length) for (const to of out.get(todo.pop()) || []) if (!lane.has(to)) { lane.set(to, name); todo.push(to); }
  }
  for (const n of graph.nodes) if (n.kind !== 'repo' && !lane.has(n.id)) lane.set(n.id, NO_LANE);
  return {lane, names: [...lane.values()].includes(NO_LANE) ? [...names, NO_LANE] : names};
}

/** One lane's nodes and edges, with a repo box of its own for the PRs in it: the same repo in two lanes is two boxes. */
function laneGraph(graph, lane, name) {
  const repos = new Map(graph.nodes.filter((n) => n.kind === 'repo').map((n) => [n.id, n]));
  const scoped = (id) => `${id}@${name}`;
  const nodes = [], boxes = new Map();
  for (const n of graph.nodes) {
    if (lane.get(n.id) !== name) continue;
    if (n.repo && repos.has(n.repo)) {
      if (!boxes.has(n.repo)) boxes.set(n.repo, {...repos.get(n.repo), id: scoped(n.repo)});
      nodes.push({...n, repo: scoped(n.repo)});
    } else nodes.push(n);
  }
  const mine = new Set(nodes.map((n) => n.id));
  return {nodes: [...boxes.values(), ...nodes], edges: graph.edges.filter((e) => e.kind !== 'relates' && mine.has(e.from) && mine.has(e.to))};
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
    const w = n.kind === 'repo' ? at.width : n.w, h = n.kind === 'repo' ? at.height : n.h;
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
  const placed = [], paths = new Map(), lanes = [];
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
  const edges = graph.edges.filter((e) => by.has(e.from) && by.has(e.to)).map((e) => ({...e, d: paths.has(e.id) ? basis(paths.get(e.id)) : arc(by.get(e.from), by.get(e.to))}));
  const arcs = edges.some((e) => !paths.has(e.id));
  const width = Math.ceil(Math.max(0, ...placed.map((n) => n.x + n.w)) + (arcs ? ARC + 8 : 8));
  const height = lanes.length ? lanes[lanes.length - 1].y + lanes[lanes.length - 1].h : 0;
  const order = (a, b) => center(a)[0] - center(b)[0] || a.y - b.y;
  return {nodes: [...placed.filter((n) => n.kind === 'repo'), ...placed.filter((n) => n.kind !== 'repo').sort(order)], edges, width, height, lanes};
}

/** GRAPH's live nodes and edges at the positions and paths of PLACED, an earlier layout of the same
 * structure (structureKey), so a poll that only changes state, or a link going from blocks to relates
 * to, redraws in place without running dagre again. */
export function place(graph, placed) {
  const live = new Map(graph.nodes.map((n) => [n.id, n]));
  const liveEdges = new Map(graph.edges.map((e) => [e.id, e]));
  const nodes = placed.nodes.map((p) => ({...(live.get(p.id) || p), x: p.x, y: p.y, w: p.w, h: p.h, repo: p.repo}));
  const edges = placed.edges.map((p) => ({...(liveEdges.get(p.id) || p), d: p.d}));
  return {...placed, nodes, edges};
}
