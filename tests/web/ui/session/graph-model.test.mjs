import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const G = await ui('session/graph-model.js');

// A work manager, a PM and three workers; work items in two repos and a Jira key whose PRs span both.
const S = (name, extra = {}) => ({name, state: 'working', prs: [], ...extra});
const sessions = [
  S('wm', {title: 'All efforts'}),
  S('pm-ui', {parent: 'wm', title: 'Widget epic'}),
  S('ui-369', {
    parent: 'pm-ui',
    state: 'waiting',
    key: 'acme/web#369',
    wi: {kind: 'github', ref: '#369'},
    prs: [{repo: 'acme/web', n: 412, state: 'draft', checks: 'pending'}],
  }),
  S('api-214', {
    parent: 'pm-ui',
    key: 'JIRA-214',
    wi: {kind: 'jira', ref: 'JIRA-214'},
    prs: [
      {repo: 'acme/api', n: 415, state: 'open', checks: 'fail'},
      {repo: 'acme/web', n: 417, state: 'draft'},
    ],
  }),
  S('docs-1', {parent: 'pm-ui', prs: [{repo: 'acme/docs', n: 61, state: 'open'}]}),
];
const ids = (g, kind) =>
  g.nodes
    .filter((n) => n.kind === kind)
    .map((n) => n.id)
    .sort();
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
  assert.equal(
    edge(g, 's:docs-1', 'p:acme/docs#61').kind,
    'link',
    'a session without a work item links its PRs itself',
  );
  assert.equal(g.nodes.find((n) => n.id === 'p:acme/web#417').repo, 'r:acme/web');
  assert.equal(g.nodes.find((n) => n.id === 'w:github:acme/web#369').label, 'web#369');
});

test('two sessions on one work item share its node; GitHub refs match case-insensitively', () => {
  const g = G.build([
    S('a', {key: 'Acme/Web#9', wi: {kind: 'github', ref: '#9'}}),
    S('b', {key: 'acme/web#9', wi: {kind: 'github', ref: '#9'}}),
  ]);
  assert.deepEqual(ids(g, 'wi'), ['w:github:acme/web#9']);
  assert.ok(edge(g, 's:a', 'w:github:acme/web#9') && edge(g, 's:b', 'w:github:acme/web#9'));
});

test('a GitHub key without a repo stays with its own session, since #9 in two repos are two issues', () => {
  const g = G.build([
    S('a', {key: '#9', wi: {kind: 'github', ref: '#9'}}),
    S('b', {key: '#9', wi: {kind: 'github', ref: '#9'}}),
  ]);
  assert.deepEqual(ids(g, 'wi'), ['w:github:#9@a', 'w:github:#9@b']);
});

test('a parent that is not shown, or whose link names a reused name, makes a root', () => {
  const g = G.build([S('child', {parent: 'gone'}), S('p'), S('reused', {parent: 'p', parentGone: true})]);
  assert.equal(g.edges.filter((e) => e.kind === 'parent').length, 0);
  assert.deepEqual(
    G.tree([S('child', {parent: 'gone'}), S('p'), S('reused', {parent: 'p', parentGone: true})]).map((r) => [
      r.session.name,
      r.depth,
    ]),
    [
      ['child', 0],
      ['p', 0],
      ['reused', 0],
    ],
  );
});

test('root scopes the graph to one session and everything below it', () => {
  const g = G.build(sessions, {root: 'pm-ui'});
  assert.deepEqual(ids(g, 'session'), ['s:api-214', 's:docs-1', 's:pm-ui', 's:ui-369']);
  assert.deepEqual(G.build(sessions, {root: 'nobody'}).nodes, []);
});

test('tree lists sessions depth first with their depth, for the phone', () => {
  assert.deepEqual(
    G.tree(sessions).map((r) => [r.session.name, r.depth]),
    [
      ['wm', 0],
      ['pm-ui', 1],
      ['api-214', 2],
      ['docs-1', 2],
      ['ui-369', 2],
    ],
  );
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
  const linked = [
    ...sessions.slice(0, 3),
    {
      ...sessions[3],
      links: [
        {type: 'blocks', key: 'acme/web#369'},
        {type: 'relates', key: 'JIRA-999'},
      ],
    },
  ];
  const g = G.build(linked);
  const relates = g.edges.filter((e) => e.kind === 'relates');
  assert.deepEqual(
    relates.map((e) => [e.from, e.to, e.label]),
    [['w:jira:jira-214', 'w:github:acme/web#369', 'blocks']],
  );
});

test('needs me lights waiting sessions, sessions with open needs and failing PRs only', () => {
  const g = G.build([...sessions, S('n', {needsOwn: 2})]);
  const lit = g.nodes
    .filter((n) => G.needsMe(n))
    .map((n) => n.id)
    .sort();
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
  const repo = at('r:acme/web@wm'),
    pr = at('p:acme/web#417');
  assert.ok(pr.x >= repo.x && pr.y >= repo.y && pr.x + pr.w <= repo.x + repo.w && pr.y + pr.h <= repo.y + repo.h);
  assert.ok(L.width >= Math.max(...L.nodes.map((n) => n.x + n.w)) && L.height > 0);
  for (const e of L.edges) assert.match(e.d, /^M[\d.-]+ [\d.-]+ /, e.from + '>' + e.to);
  const mid = (n) => Math.round(n.x + n.w / 2);
  assert.deepEqual(
    L.nodes.filter((n) => n.kind !== 'repo').map((n) => n.id),
    L.nodes
      .filter((n) => n.kind !== 'repo')
      .map((n) => n.id)
      .sort((a, b) => {
        const A = at(a),
          B = at(b);
        return mid(A) - mid(B) || A.y - B.y;
      }),
    'nodes come in reading order, so Tab moves column by column',
  );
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
  assert.deepEqual(
    [node.x, node.y],
    [before.nodes.find((n) => n.id === 's:api-214').x, before.nodes.find((n) => n.id === 's:api-214').y],
  );
  assert.deepEqual(
    placed.nodes.map((n) => n.id),
    before.nodes.map((n) => n.id),
  );
});

test('max: Infinity keeps every node, so counts taken that way see the types the cap left out', () => {
  const many = Array.from({length: 30}, (_, i) => S('s' + i, {prs: [{repo: 'acme/web', n: i + 1, state: 'open'}]}));
  assert.equal(G.build(many, {max: 30}).nodes.filter((n) => n.kind === 'pr').length, 0);
  assert.equal(G.build(many, {max: Infinity}).nodes.filter((n) => n.kind === 'pr').length, 30);
});

test('a link both ends report is one edge: blocked_by reads as blocks from the other end, relates is drawn once', () => {
  const a = S('a', {
    key: 'JIRA-1',
    wi: {kind: 'jira', ref: 'JIRA-1'},
    links: [
      {type: 'blocks', key: 'JIRA-2'},
      {type: 'relates', key: 'acme/web#5'},
    ],
  });
  const b = S('b', {key: 'JIRA-2', wi: {kind: 'jira', ref: 'JIRA-2'}, links: [{type: 'blocked_by', key: 'JIRA-1'}]});
  const c = S('c', {key: 'acme/web#5', wi: {kind: 'github', ref: '#5'}, links: [{type: 'relates', key: 'JIRA-1'}]});
  const relates = G.build([a, b, c])
    .edges.filter((e) => e.kind === 'relates')
    .map((e) => [e.from, e.to, e.label]);
  assert.deepEqual(relates, [
    ['w:jira:jira-1', 'w:jira:jira-2', 'blocks'],
    ['w:jira:jira-1', 'w:github:acme/web#5', 'relates to'],
  ]);
  assert.deepEqual(
    G.build([b, S('x', {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}})])
      .edges.filter((e) => e.kind === 'relates')
      .map((e) => [e.from, e.to]),
    [['w:jira:jira-1', 'w:jira:jira-2']],
    'only the blocked end reporting still draws blocker to blocked',
  );
});

test('a session started again under a reused name is a new node, so a selection of the old one does not follow it', () => {
  const before = G.build([
    S('pm', {uid: 'u1'}),
    S('w', {uid: 'u2', parent: 'pm', key: '#9', wi: {kind: 'github', ref: '#9'}}),
  ]);
  const after = G.build([
    S('pm', {uid: 'u1'}),
    S('w', {uid: 'u3', parent: 'pm', key: '#9', wi: {kind: 'github', ref: '#9'}}),
  ]);
  const ids = (g) => g.nodes.map((n) => n.id).sort();
  assert.ok(ids(before).includes('s:w#u2') && !ids(after).includes('s:w#u2') && ids(after).includes('s:w#u3'));
  assert.ok(
    after.edges.some((e) => e.from === 's:pm#u1' && e.to === 's:w#u3' && e.kind === 'parent'),
    'the parent link still goes by name',
  );
  assert.ok(ids(after).includes('w:github:#9@w#u3'), 'a repo-less work item stays with that run of the session');
});

test('a blocking link between two items wins over a relates link for the same pair, in either order', () => {
  const pairs = (links) => {
    const a = S('a', {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}, links});
    const b = S('b', {key: 'JIRA-2', wi: {kind: 'jira', ref: 'JIRA-2'}});
    return G.build([a, b])
      .edges.filter((e) => e.kind === 'relates')
      .map((e) => [e.from, e.to, e.label]);
  };
  const blocks = [['w:jira:jira-1', 'w:jira:jira-2', 'blocks']];
  assert.deepEqual(
    pairs([
      {type: 'relates', key: 'JIRA-2'},
      {type: 'blocks', key: 'JIRA-2'},
    ]),
    blocks,
  );
  assert.deepEqual(
    pairs([
      {type: 'blocks', key: 'JIRA-2'},
      {type: 'relates', key: 'JIRA-2'},
    ]),
    blocks,
  );
  assert.deepEqual(
    pairs([
      {type: 'relates', key: 'JIRA-2'},
      {type: 'blocked_by', key: 'JIRA-2'},
    ]),
    [['w:jira:jira-2', 'w:jira:jira-1', 'blocks']],
  );
});

test("place takes each edge's live label and keeps its cached path", async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const link = (type) => [
    S('a', {key: 'JIRA-1', wi: {kind: 'jira', ref: 'JIRA-1'}, links: [{type, key: 'JIRA-2'}]}),
    S('b', {key: 'JIRA-2', wi: {kind: 'jira', ref: 'JIRA-2'}}),
  ];
  const before = G.layout(G.build(link('blocks')), dagre);
  const now = G.build(link('relates'));
  assert.equal(
    G.structureKey(now),
    G.structureKey(G.build(link('blocks'))),
    'the same structure, so the layout is reused',
  );
  const edge = G.place(now, before).edges.find((e) => e.kind === 'relates');
  assert.equal(edge.label, 'relates to');
  assert.equal(edge.d, before.edges.find((e) => e.kind === 'relates').d);
});

// Two PMs, each with workers whose PRs are in the same repo.
const twoPms = [
  S('pm-a'),
  S('a-1', {parent: 'pm-a', prs: [{repo: 'acme/web', n: 1, state: 'open'}]}),
  S('a-2', {
    parent: 'pm-a',
    prs: [
      {repo: 'acme/web', n: 2, state: 'open'},
      {repo: 'acme/api', n: 3, state: 'open'},
    ],
  }),
  S('pm-b'),
  S('b-1', {parent: 'pm-b', prs: [{repo: 'acme/web', n: 4, state: 'open'}]}),
  S('b-2', {parent: 'pm-b', prs: [{repo: 'acme/web', n: 5, state: 'open'}]}),
];
const meets = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

test('PM trees get lanes of their own: no boxes meet, and a repo box stays in its lane', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const L = G.layout(G.build(twoPms), dagre);
  assert.deepEqual(
    L.lanes.map((l) => l.root),
    ['pm-a', 'pm-b'],
  );
  for (const [i, a] of L.nodes.entries())
    for (const b of L.nodes.slice(i + 1)) {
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
  const L = G.layout(
    G.build([S('pm-a'), S('a-1', {parent: 'pm-a', ...shared}), S('pm-b'), S('b-1', {parent: 'pm-b', ...shared})]),
    dagre,
  );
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

// --- attention, epics, blocked-by, subagents and folded lanes ---------------------------------

const att = (level, reason) => ({attention: {level, reason, steps: []}});

test("a session's level is the gateway's attention, read from its state until the first tick sends one", () => {
  assert.equal(G.level(S('a', att('check', 'stalled'))), 'check');
  assert.equal(G.level(S('a', {state: 'waiting'})), 'needs');
  assert.equal(G.level(S('a', {state: 'idle'})), 'idle');
  assert.equal(G.level(S('a')), 'ontrack');
  const g = G.build([
    S('pr-ready', {state: 'working', ...att('needs', 'pr_ready')}),
    S('done', {state: 'waiting', ...att('check', 'done')}),
  ]);
  assert.deepEqual(
    g.nodes.filter(G.needsMe).map((n) => n.id),
    ['s:pr-ready'],
    'needs me follows the level, not the agent state',
  );
});

test('the reason says why with how long, and the bar falls back to workflow steps without a todo', () => {
  const now = 1767614400 * 1000;
  assert.equal(
    G.reasonText({attention: {reason: 'pr_ready', since: 1767614400 - 12 * 60}}, now),
    'PR ready for review · 12m',
  );
  assert.equal(G.reasonText({}, now), '');
  const steps = [
    {id: 'plan', state: 'done'},
    {id: 'pr', state: 'done'},
    {id: 'ci', state: 'you'},
    {id: 'review', state: 'todo'},
  ];
  assert.deepEqual(G.progress({attention: {steps}}), [2, 4]);
  assert.deepEqual(G.progress({todo: [1, 3], attention: {steps}}), [1, 3]);
  assert.equal(G.progress({}), null);
  assert.equal(G.rollupText({needs: 3, check: 0, unreaped: 1}), '3 need you · 1 unreaped');
});

const EPIC = {provider: 'github', key: 'acme/web#120', title: 'Epic'};
const epicTeam = [
  S('pm', {key: 'acme/web#120', wi: {kind: 'github', ref: '#120'}}),
  S('w1', {
    parent: 'pm',
    key: 'acme/web#1',
    wi: {kind: 'github', ref: '#1'},
    epic: EPIC,
    ...att('needs', 'pr_ready'),
    prs: [{repo: 'acme/web', n: 11, state: 'merged'}],
  }),
  S('w2', {
    parent: 'pm',
    key: 'acme/web#2',
    wi: {kind: 'github', ref: '#2'},
    epic: EPIC,
    prs: [{repo: 'acme/web', n: 12, state: 'open'}],
  }),
];

test('work items on an epic link to one epic node, and a PM working the epic is linked to that same node', () => {
  const g = G.build(epicTeam);
  const epic = g.nodes.find((n) => n.id === 'w:github:acme/web#120');
  assert.equal(epic.kind, 'epic', "the PM's own work item is the epic");
  assert.equal(ids(g, 'epic').length, 1);
  assert.equal(edge(g, 'w:github:acme/web#1', epic.id).kind, 'epic');
  assert.equal(edge(g, 'w:github:acme/web#2', epic.id).kind, 'epic');
  assert.equal(edge(g, 's:pm', epic.id).kind, 'link');
  assert.deepEqual(epic.rollup, {needs: 1, merged: 1, total: 2});
  const off = G.build(epicTeam, {kinds: {epic: false}});
  assert.deepEqual(ids(off, 'epic'), []);
  assert.equal(
    off.nodes.find((n) => n.id === 'w:github:acme/web#120').kind,
    'wi',
    "with epics off the PM's item is a plain work item",
  );
});

test('an epic no PM works is still drawn, once, from its items; a GitHub epic key without a repo names none', () => {
  const g = G.build(epicTeam.slice(1));
  assert.deepEqual(ids(g, 'epic'), ['w:github:acme/web#120']);
  assert.deepEqual(
    ids(
      G.build([S('x', {key: 'acme/web#1', wi: {kind: 'github', ref: '#1'}, epic: {provider: 'github', key: '#120'}})]),
      'epic',
    ),
    [],
  );
});

test('board deps are blocked-by edges between the sessions holding those uids, and a reused name does not inherit one', () => {
  const pms = [S('pm-a', {uid: 'ua'}), S('pm-b', {uid: 'ub'})];
  const g = G.build(pms, {
    deps: [
      {from: 'ua', to: 'ub'},
      {from: 'ua', to: 'gone'},
    ],
  });
  assert.deepEqual(
    g.edges.filter((e) => e.kind === 'dep').map((e) => [e.from, e.to, e.label]),
    [['s:pm-a#ua', 's:pm-b#ub', 'blocks']],
  );
  assert.deepEqual(
    G.build([S('pm-a', {uid: 'ua'}), S('pm-b', {uid: 'new'})], {deps: [{from: 'ua', to: 'ub'}]}).edges.filter(
      (e) => e.kind === 'dep',
    ),
    [],
  );
  assert.deepEqual(
    G.build(pms, {deps: [{from: 'ua', to: 'ub'}], kinds: {links: false}}).edges.filter((e) => e.kind === 'dep'),
    [],
    'the Blocked-by chip hides them',
  );
});

test('blockersOf names what blocks each session, from blocking issue links and board deps', () => {
  const a = S('a', {
    uid: 'ua',
    key: 'JIRA-1',
    wi: {kind: 'jira', ref: 'JIRA-1'},
    links: [{type: 'blocks', key: 'JIRA-2'}],
  });
  const b = S('b', {uid: 'ub', key: 'JIRA-2', wi: {kind: 'jira', ref: 'JIRA-2'}});
  const c = S('c', {uid: 'uc'});
  const blockers = G.blockersOf(G.build([a, b, c], {deps: [{from: 'ua', to: 'uc'}]}));
  assert.deepEqual(blockers.get('s:b#ub'), ['JIRA-1']);
  assert.deepEqual(blockers.get('s:c#uc'), ['a']);
  assert.equal(blockers.get('s:a#ua'), undefined);
});

test("a board dep between two lanes is an arc and does not pull one PM into the other's lane", async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const L = G.layout(
    G.build([S('pm-a', {uid: 'ua'}), S('pm-b', {uid: 'ub'})], {deps: [{from: 'ua', to: 'ub'}]}),
    dagre,
  );
  assert.deepEqual(
    L.lanes.map((l) => l.root),
    ['pm-a', 'pm-b'],
  );
  assert.ok(L.edges.find((e) => e.kind === 'dep').d.includes('C'));
});

test('subagents are a layer of their own, off by default', () => {
  const s = [S('w', {subagents: [{id: 'a1', type: 'Explore'}]})];
  assert.deepEqual(ids(G.build(s), 'subagent'), []);
  const g = G.build(s, {kinds: {subagent: true}});
  assert.deepEqual(ids(g, 'subagent'), ['a:w:a1']);
  assert.equal(edge(g, 's:w', 'a:w:a1').kind, 'sub');
});

test('a lane over the limit starts folded: only its PM shows, with the count it folds', () => {
  const big = [
    S('pm-big'),
    ...Array.from({length: 70}, (_, i) => S('w' + i, {parent: 'pm-big'})),
    S('pm-small'),
    S('s1', {parent: 'pm-small'}),
  ];
  const lanes = G.bigLanes(big);
  assert.deepEqual([...lanes], ['pm-big']);
  const g = G.build(big, {collapsed: lanes});
  assert.deepEqual(ids(g, 'session'), ['s:pm-big', 's:pm-small', 's:s1']);
  assert.equal(g.nodes.find((n) => n.id === 's:pm-big').folded, 70);
  assert.equal(G.build(big).nodes.filter((n) => n.kind === 'session').length, 73, 'unfolded, every session is back');
});

test('attention changes alone keep the structure, so the layout stays put', () => {
  const k = G.structureKey(G.build(epicTeam));
  const moved = epicTeam.map((s) => (s.name === 'w2' ? {...s, ...att('needs', 'ci_red')} : s));
  assert.equal(G.structureKey(G.build(moved)), k);
});

// --- history ---------------------------------------------------------------------------------

const H = await ui('session/history-model.js');
const HEPIC = {provider: 'github', key: 'acme/web#120', title: 'Epic'};
const hist = (name, extra) => ({
  archive: name + '-1',
  uid: 'h-' + name,
  name,
  kind: 'worker',
  parent_uid: '',
  started_at: 1,
  ended_at: 2,
  work_item: {},
  prs: [],
  epic: null,
  ...extra,
});
const histResponse = (...entries) => ({epics: [{epic: HEPIC, pms: [{pm: null, sessions: entries}]}]});
const livePm = S('pm-web', {uid: 'live', key: 'acme/web#120', wi: {kind: 'github', ref: '#120'}});
const liveKid = S('ui-chips', {
  uid: 'k1',
  parent: 'pm-web',
  key: 'acme/web#214',
  wi: {kind: 'github', ref: '#214'},
  epic: HEPIC,
});

test('history adds ended sessions greyed under their epic and lane, after everything live', () => {
  const ended = hist('ui-nav', {
    parent_uid: 'live',
    work_item: {provider: 'github', key: 'acme/web#210', parent: HEPIC},
    prs: [{ref: 'acme/web#224', state: 'merged'}],
  });
  const g = G.build(H.withHistory([livePm, liveKid], histResponse(ended)));
  const node = g.nodes.find((n) => n.id === 's:ui-nav#h-ui-nav');
  assert.ok(node.hist);
  assert.equal(edge(g, 's:pm-web#live', node.id).kind, 'parent', 'under its live PM by uid');
  assert.ok(g.nodes.find((n) => n.id === 'p:acme/web#224').hist, 'its merged PR is history too');
  assert.ok(!g.nodes.find((n) => n.id === 'w:github:acme/web#120').hist, 'the epic a live session reaches stays live');
  assert.ok(edge(g, 'w:github:acme/web#210', 'w:github:acme/web#120').hist);
  const firstHist = g.nodes.findIndex((n) => n.hist);
  assert.ok(
    g.nodes.slice(firstHist).every((n) => n.hist),
    'history comes last, so the cap drops it first',
  );
});

test('an ended session whose name a live one reuses hangs by uid, never under the live namesake', () => {
  const live = [S('pm-devbox', {uid: 'new'}), S('w', {uid: 'w1', parent: 'pm-devbox'})];
  const ended = hist('pm-devbox', {kind: 'pm', uid: 'old'});
  const kid = hist('old-kid', {parent_uid: 'old'});
  const g = G.build(H.withHistory(live, {epics: [{epic: null, pms: [{pm: ended, sessions: [kid]}]}]}));
  assert.equal(edge(g, 's:pm-devbox#old', 's:old-kid#h-old-kid').kind, 'parent');
  assert.equal(edge(g, 's:pm-devbox#new', 's:old-kid#h-old-kid'), undefined);
  assert.equal(
    edge(g, 's:pm-devbox#new', 's:w#w1').kind,
    'parent',
    'live children still go by name, to the live session',
  );
});

test("an earlier PM sits at the head of its successor's lane with a preceded-by edge; with no live successor its chain keeps a lane", async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const earlier = hist('pm-web-1', {kind: 'pm', work_item: {provider: 'github', key: 'acme/web#120'}, epic: HEPIC});
  const L = G.layout(G.build(H.withHistory([livePm, liveKid], histResponse(earlier))), dagre);
  const pre = L.edges.find((e) => e.kind === 'preceded');
  assert.deepEqual([pre.from, pre.to], ['s:pm-web-1#h-pm-web-1', 's:pm-web#live']);
  assert.deepEqual(
    L.lanes.map((l) => l.root),
    ['pm-web'],
    "one lane, the live PM's",
  );
  const at = (id) => L.nodes.find((n) => n.id === id);
  assert.ok(at('s:pm-web-1#h-pm-web-1').x < at('s:pm-web#live').x, 'the earlier PM is at the head of the lane');
  const alone = G.layout(G.build(H.withHistory([S('z-live')], histResponse(earlier))), dagre);
  assert.deepEqual(
    alone.lanes.map((l) => l.root),
    ['z-live', 'pm-web-1 (ended)'],
    'a history-only lane comes after the live ones',
  );
});

test('epic scope keeps the sessions on that epic and their paths to their roots, live and history alike', () => {
  const other = S('ui-x', {
    uid: 'k2',
    parent: 'pm-web',
    key: 'acme/web#9',
    wi: {kind: 'github', ref: '#9'},
    epic: {provider: 'github', key: 'acme/web#7'},
  });
  const ended = hist('ui-nav', {
    parent_uid: 'live',
    work_item: {provider: 'github', key: 'acme/web#210', parent: HEPIC},
  });
  const all = H.withHistory([S('wm', {uid: 'wm'}), {...livePm, parent: 'wm'}, liveKid, other], histResponse(ended));
  const names = G.build(all, {epic: 'acme/web#120'})
    .nodes.filter((n) => n.kind === 'session')
    .map((n) => n.session.name)
    .sort();
  assert.deepEqual(names, ['pm-web', 'ui-chips', 'ui-nav', 'wm']);
  assert.deepEqual(
    G.scopedTree(all, {epic: 'acme/web#7'}).map((r) => r.session.name),
    ['wm', 'pm-web', 'ui-x'],
  );
});

test('turning history on changes the structure, so the layout runs again', () => {
  const live = [livePm, liveKid];
  const on = H.withHistory(live, histResponse(hist('ui-nav', {parent_uid: 'live'})));
  assert.notEqual(G.structureKey(G.build(on)), G.structureKey(G.build(live)));
});

const talkers = [S('pm-a', {uid: 'ua'}), S('a-1', {uid: 'u1', parent: 'pm-a'}), S('pm-b', {uid: 'ub'})];
const MESSAGES = [
  {from_uid: 'ua', to_uid: 'u1', count: 3, last_at: 10},
  {from_uid: 'u1', to_uid: 'ua', count: 2, last_at: 11},
  {from_uid: 'ua', to_uid: 'ub', count: 1, last_at: 12},
];
const withMessages = (opts = {}) =>
  G.build(talkers, {messages: MESSAGES, kinds: {...G.KINDS, messages: true}, ...opts});
const messageEdges = (g) => g.edges.filter((e) => e.kind === 'msg');

test('the Messages layer is off by default', () => {
  assert.equal(G.KINDS.messages, false);
  assert.deepEqual(messageEdges(G.build(talkers, {messages: MESSAGES})), []);
});

test('each pair of sessions that talked gets one message edge with both directions counted', () => {
  assert.deepEqual(
    messageEdges(withMessages()).map((e) => [e.id, e.count, e.forth, e.back, e.label]),
    [
      ['msg:s:a-1#u1>s:pm-a#ua', 5, 2, 3, 'a-1 → pm-a: 2, pm-a → a-1: 3'],
      ['msg:s:pm-a#ua>s:pm-b#ub', 1, 1, 0, 'pm-a → pm-b: 1'],
    ],
  );
  assert.ok(edge(withMessages(), 's:pm-a#ua', 's:a-1#u1').kind === 'parent', 'the parent edge stays');
});

test('a message edge needs both uids on the graph, so a reused name inherits none', () => {
  const reused = [S('pm-a', {uid: 'ua'}), S('pm-b', {uid: 'new'})];
  assert.deepEqual(messageEdges(G.build(reused, {messages: MESSAGES, kinds: {...G.KINDS, messages: true}})), []);
  assert.deepEqual(messageEdges(withMessages({kinds: {...G.KINDS, messages: true, session: false}})), []);
});

test('message edges move no node and change no lane', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const off = G.layout(G.build(talkers), dagre);
  const on = G.layout(withMessages(), dagre);
  const spots = (L) => L.nodes.map((n) => [n.id, n.x, n.y]);
  assert.deepEqual(spots(on), spots(off));
  assert.deepEqual(on.lanes, off.lanes);
});

test('a message arc joins facing sides across columns and bows out on the right within one, with a spot for its count', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const L = G.layout(withMessages(), dagre);
  const at = (id) => L.nodes.find((n) => n.id === id);
  const [across, within] = messageEdges(L);
  const child = at('s:a-1#u1'),
    pm = at('s:pm-a#ua'),
    other = at('s:pm-b#ub');
  assert.ok(across.d.startsWith(`M${child.x} `), "from the child's left side");
  assert.ok(across.at[0] > pm.x + pm.w && across.at[0] < child.x, 'the count sits between the columns');
  assert.ok(within.d.startsWith(`M${pm.x + pm.w} `));
  assert.ok(within.at[0] > Math.max(pm.x + pm.w, other.x + other.w) && within.at[0] < L.width);
});

test('a new count redraws in place without a new layout', async () => {
  const {default: dagre} = await import('../../../../app/web/vendor/dagre/dagre.module.js');
  const before = withMessages();
  const more = withMessages({
    messages: [{from_uid: 'ua', to_uid: 'ub', count: 9, last_at: 20}, ...MESSAGES.slice(0, 2)],
  });
  assert.equal(G.structureKey(more), G.structureKey(before));
  const placed = G.layout(before, dagre);
  const [, drawn] = messageEdges(G.place(more, placed));
  assert.equal(drawn.count, 9);
  assert.deepEqual(drawn.at, messageEdges(placed)[1].at);
});
