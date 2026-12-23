import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const G = await ui('session/graph-model.js');

// A work manager, a PM and three workers; work items in two repos and a Jira key whose PRs span both.
const S = (name, extra = {}) => ({name, state: 'working', prs: [], ...extra});
const sessions = [
  S('wm', {title: 'All efforts'}),
  S('pm-ui', {parent: 'wm', title: 'Widget epic'}),
  S('ui-369', {parent: 'pm-ui', state: 'waiting', key: 'acme/web#369', wi: {kind: 'github', ref: '#369'},
    prs: [{repo: 'acme/web', n: 412, state: 'draft', checks: 'pending'}]}),
  S('api-214', {parent: 'pm-ui', key: 'JIRA-214', wi: {kind: 'jira', ref: 'JIRA-214'},
    prs: [{repo: 'acme/api', n: 415, state: 'open', checks: 'fail'}, {repo: 'acme/web', n: 417, state: 'draft'}]}),
  S('docs-1', {parent: 'pm-ui', prs: [{repo: 'acme/docs', n: 61, state: 'open'}]}),
];
const ids = (g, kind) => g.nodes.filter((n) => n.kind === kind).map((n) => n.id).sort();
const edge = (g, from, to) => g.edges.find((e) => e.from === from && e.to === to);

test('sessions, work items, PRs and repos become nodes, with parent and works-on edges', () => {
  const g = G.build(sessions);
  assert.deepEqual(ids(g, 'session'), ['s:api-214', 's:docs-1', 's:pm-ui', 's:ui-369', 's:wm']);
  assert.deepEqual(ids(g, 'wi'), ['w:github:acme/web#369', 'w:jira:jira-214']);
  assert.deepEqual(ids(g, 'pr'), ['p:acme/api#415', 'p:acme/docs#61', 'p:acme/web#412', 'p:acme/web#417']);
  assert.deepEqual(ids(g, 'repo'), ['r:acme/api', 'r:acme/docs', 'r:acme/web']);
  assert.equal(edge(g, 's:wm', 's:pm-ui').kind, 'parent');
  assert.equal(edge(g, 's:pm-ui', 's:api-214').kind, 'parent');
  assert.equal(edge(g, 's:api-214', 'w:jira:jira-214').kind, 'link');
  assert.equal(edge(g, 'w:jira:jira-214', 'p:acme/web#417').kind, 'link', 'a Jira key fans out to PRs in each repo');
  assert.equal(edge(g, 's:docs-1', 'p:acme/docs#61').kind, 'link', 'a session without a work item links its PRs itself');
  assert.equal(g.nodes.find((n) => n.id === 'p:acme/web#417').repo, 'r:acme/web');
  assert.equal(g.nodes.find((n) => n.id === 'w:github:acme/web#369').label, 'web#369');
});

test('two sessions on one work item share its node; GitHub refs match case-insensitively', () => {
  const g = G.build([S('a', {key: 'Acme/Web#9', wi: {kind: 'github', ref: '#9'}}), S('b', {key: 'acme/web#9', wi: {kind: 'github', ref: '#9'}})]);
  assert.deepEqual(ids(g, 'wi'), ['w:github:acme/web#9']);
  assert.ok(edge(g, 's:a', 'w:github:acme/web#9') && edge(g, 's:b', 'w:github:acme/web#9'));
});

test('a GitHub key without a repo stays with its own session, since #9 in two repos are two issues', () => {
  const g = G.build([S('a', {key: '#9', wi: {kind: 'github', ref: '#9'}}), S('b', {key: '#9', wi: {kind: 'github', ref: '#9'}})]);
  assert.deepEqual(ids(g, 'wi'), ['w:github:#9@a', 'w:github:#9@b']);
});

test('a parent that is not shown, or whose link names a reused name, makes a root', () => {
  const g = G.build([S('child', {parent: 'gone'}), S('p'), S('reused', {parent: 'p', parentGone: true})]);
  assert.equal(g.edges.filter((e) => e.kind === 'parent').length, 0);
  assert.deepEqual(G.tree([S('child', {parent: 'gone'}), S('p'), S('reused', {parent: 'p', parentGone: true})]).map((r) => [r.session.name, r.depth]),
    [['child', 0], ['p', 0], ['reused', 0]]);
});

test('root scopes the graph to one session and everything below it', () => {
  const g = G.build(sessions, {root: 'pm-ui'});
  assert.deepEqual(ids(g, 'session'), ['s:api-214', 's:docs-1', 's:pm-ui', 's:ui-369']);
  assert.deepEqual(G.build(sessions, {root: 'nobody'}).nodes, []);
});

test('tree lists sessions depth first with their depth, for the phone', () => {
  assert.deepEqual(G.tree(sessions).map((r) => [r.session.name, r.depth]), [['wm', 0], ['pm-ui', 1], ['api-214', 2], ['docs-1', 2], ['ui-369', 2]]);
});

test('hiding a node type drops it; hidden work items link sessions to their PRs directly', () => {
  const noWi = G.build(sessions, {kinds: {session: true, wi: false, pr: true, repo: true}});
  assert.deepEqual(ids(noWi, 'wi'), []);
  assert.equal(edge(noWi, 's:api-214', 'p:acme/api#415').kind, 'link');
  const noPr = G.build(sessions, {kinds: {session: true, wi: true, pr: false, repo: true}});
  assert.deepEqual([ids(noPr, 'pr'), ids(noPr, 'repo')], [[], []]);
  const noRepo = G.build(sessions, {kinds: {session: true, wi: true, pr: true, repo: false}});
  assert.deepEqual(ids(noRepo, 'repo'), []);
  assert.equal(noRepo.nodes.find((n) => n.kind === 'pr').repo, undefined);
});

test('links between work items are drawn only when both ends are on the graph', () => {
  const linked = [...sessions.slice(0, 3), {...sessions[3], links: [{type: 'blocks', key: 'acme/web#369'}, {type: 'relates', key: 'JIRA-999'}]}];
  const g = G.build(linked);
  const relates = g.edges.filter((e) => e.kind === 'relates');
  assert.deepEqual(relates.map((e) => [e.from, e.to, e.label]), [['w:jira:jira-214', 'w:github:acme/web#369', 'blocks']]);
});

test('needs me lights waiting sessions, sessions with open needs and failing PRs only', () => {
  const g = G.build([...sessions, S('n', {needsOwn: 2})]);
  const lit = g.nodes.filter((n) => G.needsMe(n)).map((n) => n.id).sort();
  assert.deepEqual(lit, ['p:acme/api#415', 's:n', 's:ui-369']);
});

test('a graph over the cap keeps sessions first and says how much it left out', () => {
  const many = Array.from({length: 30}, (_, i) => S('s' + i, {prs: [{repo: 'acme/web', n: i + 1, state: 'open'}]}));
  const g = G.build(many, {max: 40});
  assert.equal(g.total, 61);
  assert.equal(g.nodes.length, 40);
  assert.equal(ids(g, 'session').length, 30);
  assert.ok(g.edges.every((e) => g.nodes.some((n) => n.id === e.from) && g.nodes.some((n) => n.id === e.to)));
});

test('layout places every node, puts PRs inside their repo box and ranks left to right', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const L = G.layout(G.build(sessions), dagre);
  const at = (id) => L.nodes.find((n) => n.id === id);
  for (const n of L.nodes) assert.ok(Number.isFinite(n.x) && Number.isFinite(n.y) && n.w > 0 && n.h > 0, n.id);
  assert.ok(at('s:wm').x < at('s:pm-ui').x && at('s:pm-ui').x < at('s:api-214').x);
  const repo = at('r:acme/web@wm'), pr = at('p:acme/web#417');
  assert.ok(pr.x >= repo.x && pr.y >= repo.y && pr.x + pr.w <= repo.x + repo.w && pr.y + pr.h <= repo.y + repo.h);
  assert.ok(L.width >= Math.max(...L.nodes.map((n) => n.x + n.w)) && L.height > 0);
  for (const e of L.edges) assert.match(e.d, /^M[\d.-]+ [\d.-]+ /, e.from + '>' + e.to);
  const mid = (n) => Math.round(n.x + n.w / 2);
  assert.deepEqual(L.nodes.filter((n) => n.kind !== 'repo').map((n) => n.id), L.nodes.filter((n) => n.kind !== 'repo').map((n) => n.id).sort((a, b) => {
    const A = at(a), B = at(b);
    return mid(A) - mid(B) || A.y - B.y;
  }), 'nodes come in reading order, so Tab moves column by column');
});

test('the structure key changes with the shape of the graph, not with live state', () => {
  const k = G.structureKey(G.build(sessions));
  const moved = sessions.map((s) => (s.name === 'ui-369' ? {...s, state: 'working', needsOwn: 3} : s));
  assert.equal(G.structureKey(G.build(moved)), k);
  assert.notEqual(G.structureKey(G.build(sessions.slice(0, 4))), k);
});

test('place keeps an earlier layout and takes the live state of each node', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const before = G.layout(G.build(sessions), dagre);
  const now = G.build(sessions.map((s) => (s.name === 'api-214' ? {...s, state: 'waiting'} : s)));
  const placed = G.place(now, before);
  const node = placed.nodes.find((n) => n.id === 's:api-214');
  assert.equal(node.session.state, 'waiting');
  assert.deepEqual([node.x, node.y], [before.nodes.find((n) => n.id === 's:api-214').x, before.nodes.find((n) => n.id === 's:api-214').y]);
  assert.deepEqual(placed.nodes.map((n) => n.id), before.nodes.map((n) => n.id));
});

test('max: Infinity keeps every node, so counts taken that way see the types the cap left out', () => {
  const many = Array.from({length: 30}, (_, i) => S('s' + i, {prs: [{repo: 'acme/web', n: i + 1, state: 'open'}]}));
  assert.equal(G.build(many, {max: 30}).nodes.filter((n) => n.kind === 'pr').length, 0);
  assert.equal(G.build(many, {max: Infinity}).nodes.filter((n) => n.kind === 'pr').length, 30);
});

test('a link both ends report is one edge: blocked_by reads as blocks from the other end, relates is drawn once', () => {
  const a = S('a', {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}, links: [{type: 'blocks', key: 'JIRA-2'}, {type: 'relates', key: 'acme/web#5'}]});
  const b = S('b', {key: 'JIRA-2', wi: {kind: 'jira', ref: 'JIRA-2'}, links: [{type: 'blocked_by', key: 'JIRA-1'}]});
  const c = S('c', {key: 'acme/web#5', wi: {kind: 'github', ref: '#5'}, links: [{type: 'relates', key: 'JIRA-1'}]});
  const relates = G.build([a, b, c]).edges.filter((e) => e.kind === 'relates').map((e) => [e.from, e.to, e.label]);
  assert.deepEqual(relates, [['w:jira:jira-1', 'w:jira:jira-2', 'blocks'], ['w:jira:jira-1', 'w:github:acme/web#5', 'relates to']]);
  assert.deepEqual(G.build([b, S('x', {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}})]).edges.filter((e) => e.kind === 'relates').map((e) => [e.from, e.to]),
    [['w:jira:jira-1', 'w:jira:jira-2']], 'only the blocked end reporting still draws blocker to blocked');
});

test('a session started again under a reused name is a new node, so a selection of the old one does not follow it', () => {
  const before = G.build([S('pm', {uid: 'u1'}), S('w', {uid: 'u2', parent: 'pm', key: '#9', wi: {kind: 'github', ref: '#9'}})]);
  const after = G.build([S('pm', {uid: 'u1'}), S('w', {uid: 'u3', parent: 'pm', key: '#9', wi: {kind: 'github', ref: '#9'}})]);
  const ids = (g) => g.nodes.map((n) => n.id).sort();
  assert.ok(ids(before).includes('s:w#u2') && !ids(after).includes('s:w#u2') && ids(after).includes('s:w#u3'));
  assert.ok(after.edges.some((e) => e.from === 's:pm#u1' && e.to === 's:w#u3' && e.kind === 'parent'), 'the parent link still goes by name');
  assert.ok(ids(after).includes('w:github:#9@w#u3'), 'a repo-less work item stays with that run of the session');
});

test('a blocking link between two items wins over a relates link for the same pair, in either order', () => {
  const pairs = (links) => {
    const a = S('a', {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}, links});
    const b = S('b', {key: 'JIRA-2', wi: {kind: 'jira', ref: 'JIRA-2'}});
    return G.build([a, b]).edges.filter((e) => e.kind === 'relates').map((e) => [e.from, e.to, e.label]);
  };
  const blocks = [['w:jira:jira-1', 'w:jira:jira-2', 'blocks']];
  assert.deepEqual(pairs([{type: 'relates', key: 'JIRA-2'}, {type: 'blocks', key: 'JIRA-2'}]), blocks);
  assert.deepEqual(pairs([{type: 'blocks', key: 'JIRA-2'}, {type: 'relates', key: 'JIRA-2'}]), blocks);
  assert.deepEqual(pairs([{type: 'relates', key: 'JIRA-2'}, {type: 'blocked_by', key: 'JIRA-2'}]), [['w:jira:jira-2', 'w:jira:jira-1', 'blocks']]);
});

test('place takes each edge\'s live label and keeps its cached path', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const link = (type) => [S('a', {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}, links: [{type, key: 'JIRA-2'}]}), S('b', {key: 'JIRA-2', wi: {kind: 'jira', ref: 'JIRA-2'}})];
  const before = G.layout(G.build(link('blocks')), dagre);
  const now = G.build(link('relates'));
  assert.equal(G.structureKey(now), G.structureKey(G.build(link('blocks'))), 'the same structure, so the layout is reused');
  const edge = G.place(now, before).edges.find((e) => e.kind === 'relates');
  assert.equal(edge.label, 'relates to');
  assert.equal(edge.d, before.edges.find((e) => e.kind === 'relates').d);
});

// Two PMs, each with workers whose PRs are in the same repo.
const twoPms = [
  S('pm-a'), S('a-1', {parent: 'pm-a', prs: [{repo: 'acme/web', n: 1, state: 'open'}]}), S('a-2', {parent: 'pm-a', prs: [{repo: 'acme/web', n: 2, state: 'open'}, {repo: 'acme/api', n: 3, state: 'open'}]}),
  S('pm-b'), S('b-1', {parent: 'pm-b', prs: [{repo: 'acme/web', n: 4, state: 'open'}]}), S('b-2', {parent: 'pm-b', prs: [{repo: 'acme/web', n: 5, state: 'open'}]}),
];
const meets = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

test('PM trees get lanes of their own: no boxes meet, and a repo box stays in its lane', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const L = G.layout(G.build(twoPms), dagre);
  assert.deepEqual(L.lanes.map((l) => l.root), ['pm-a', 'pm-b']);
  for (const [i, a] of L.nodes.entries()) for (const b of L.nodes.slice(i + 1)) {
    const nested = (a.kind === 'repo' && b.repo === a.id) || (b.kind === 'repo' && a.repo === b.id);
    if (!nested) assert.ok(!meets(a, b), `${a.id} meets ${b.id}`);
  }
  const repos = L.nodes.filter((n) => n.id.startsWith('r:acme/web'));
  assert.equal(repos.length, 2, 'one box per lane');
  for (const r of repos) {
    const lane = L.lanes.find((l) => r.id.endsWith('@' + l.root));
    assert.ok(r.y >= lane.y && r.y + r.h <= lane.y + lane.h, r.id);
  }
});

test('a work item or PR two lanes share is in the first lane, and the other lane links to it', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const shared = {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}};
  const L = G.layout(G.build([S('pm-a'), S('a-1', {parent: 'pm-a', ...shared}), S('pm-b'), S('b-1', {parent: 'pm-b', ...shared})]), dagre);
  const wi = L.nodes.find((n) => n.id === 'w:jira:jira-1');
  const [a, b] = L.lanes;
  assert.ok(wi.y >= a.y && wi.y + wi.h <= a.y + a.h);
  const cross = L.edges.find((e) => e.from === 's:b-1' && e.to === wi.id);
  assert.ok(cross && cross.d.startsWith('M') && cross.d.includes('C'), 'an arc');
  assert.ok(L.nodes.find((n) => n.id === 's:b-1').y >= b.y);
});

test('place keeps the lanes of an earlier layout', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const before = G.layout(G.build(twoPms), dagre);
  assert.deepEqual(G.place(G.build(twoPms), before).lanes, before.lanes);
});
